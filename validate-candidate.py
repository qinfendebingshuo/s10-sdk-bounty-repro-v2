import os
import shutil
import subprocess
from pathlib import Path

import importlib.util

path = Path('/work/ninja-comparison.py')
spec = importlib.util.spec_from_file_location('s10_bench', path)
bench = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bench)
OUT = bench.OUT
OUT.mkdir(exist_ok=True)
ROOT = Path('/accept')
ROOT.mkdir()
CANDIDATE = os.environ.get('S10_CANDIDATE', 'elf-parallel-tree')
BASE = 'baseline-tree'
RUNTIME_TOPICS = {
    'BatteryData', 'BatteryDataValue', 'ImuData', 'ImuDataValue', 'JointsData',
    'JointsDataValue', 'JointsDataCmd', 'JointsDataCmdValue', 'JointData',
    'JointDataCmd', 'MetaType', 'Steer', 'SteerValue',
}
LEAN = bench.TOPICS == 'ON'


def output(args, cwd):
    result = subprocess.run(args, cwd=cwd, check=True, text=True, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, env=bench.COMMON_ENV)
    return result.stdout


def manifest(path, suffixes=None):
    return {str(file.relative_to(path)): bench.digest(file)
            for file in sorted(path.rglob('*'))
            if file.is_file() and (suffixes is None or file.suffix in suffixes)}


def build(variant, profile):
    ws = ROOT / variant
    shutil.copytree(bench.WORK / variant / 'src', ws / 'src', symlinks=True)
    record = {'round': 'verify', 'samples': []}
    if profile:
        bench.clean(variant, ws, bench.prepare_environment(ws), record)
    else:
        bench.build(variant, 'full-profile', [
            'colcon', 'build', '--base-paths', 'src/drdds', 'src/S10_sdk_deploy',
            '--packages-up-to', 's10_sdk_deploy', '--executor', 'sequential',
            '--event-handlers', 'console_direct+', '--cmake-args', '-G', 'Ninja',
            '-DBUILD_PLATFORM=arm', '-DCMAKE_BUILD_TYPE=Release', '-DDRDDS_S10_C_PROFILE=OFF',
        ], ws, bench.prepare_environment(ws), record)
    return ws


def verify_interfaces(candidate, baseline):
    c_gen = 'build/drdds/rosidl_generator_c/drdds'
    c_files = manifest(candidate / c_gen)
    baseline_c = manifest(baseline / c_gen)
    if LEAN:
        assert len(c_files) == 66 and all(baseline_c.get(key) == value for key, value in c_files.items())
    else:
        assert len(c_files) == 106 and c_files == baseline_c
    prefix = 'install/drdds/share/drdds'
    existing_messages = candidate / prefix / 'msg'
    if LEAN:
        assert {name.stem for name in existing_messages.glob('*.msg')} == RUNTIME_TOPICS
        assert not list((candidate / prefix / 'srv').glob('*.srv'))
        baseline_messages = manifest(baseline / prefix / 'msg')
        assert all(baseline_messages.get(name) == sha for name, sha in manifest(existing_messages).items())
    else:
        for part in ('msg', 'srv'):
            assert manifest(candidate / prefix / part) == manifest(baseline / prefix / part)
    libraries = ('generator_c', 'typesupport_c', 'typesupport_fastrtps_c', 'typesupport_introspection_c')
    for library in libraries:
        relative = f'install/drdds/lib/libdrdds__rosidl_{library}.so'
        def drdds_symbols(ws):
            return set(line.split()[-1] for line in output(['nm', '-D', '--defined-only', str(ws / relative)], ws).splitlines()
                       if '__drdds__' in line or ' drdds__msg__' in line or ' drdds__srv__' in line)
        cand = drdds_symbols(candidate)
        src = drdds_symbols(baseline)
        if LEAN:
            expected = {name for name in src if any('__msg__' + msg in name for msg in RUNTIME_TOPICS)}
            assert cand and expected <= cand <= src
        else:
            assert cand and cand == src
    print(f'{len(c_files)} byte-equal generated C files and verified ROSIDL C export lists', flush=True)

    dds = candidate / 'build/drdds'
    restored = dds / 'rosidl_generator_c/drdds/msg/steer.h'
    before = bench.digest(restored)
    restored.unlink()
    output(['ninja', '-C', str(dds), '-j', '4'], candidate)
    assert restored.is_file() and bench.digest(restored) == before
    fixture = candidate / 'src/drdds/msg/Steer.msg'
    snapshot = fixture.read_bytes()
    try:
        fixture.write_bytes(snapshot + b'\nbool validation_probe\n')
        output(['ninja', '-C', str(dds), '-j', '4'], candidate)
        generated = dds / 'rosidl_generator_c/drdds/msg/detail/steer__struct.h'
        assert 'validation_probe' in generated.read_text()
    finally:
        fixture.write_bytes(snapshot)
    output(['ninja', '-C', str(dds), '-j', '4'], candidate)
    assert manifest(candidate / c_gen) == c_files
    print('Missing generated header rebuilt, interface edit propagated, restored outputs byte-equal', flush=True)


def verify_policy(candidate):
    sdk_source = candidate / 'src/S10_sdk_deploy'
    sdk_build = candidate / 'build/s10_sdk_deploy'
    installed_sdk = candidate / 'install/s10_sdk_deploy/lib/s10_sdk_deploy'
    onnx = sdk_source / 'third_party/onnxruntime/arm'
    executable = installed_sdk / 'rl_deploy'
    assembly = candidate / bench.gain_path(CANDIDATE)
    original = assembly.read_text()
    initial_binary = bench.digest(executable)
    deps = output(['bash', '-ec', 'source install/setup.bash; exec ldd "$1"', 'ldd', str(executable)], candidate)
    assert 'not found' not in deps and str(installed_sdk / 'libs10_policy_gains.so') in deps, deps
    print(deps, flush=True)
    test = sdk_build / 'offline_policy_check'
    output(['g++', '-O3', '-std=c++17', '-DS10_USE_ASSEMBLED_GAINS',
            f'-I{sdk_source}/run_policy', f'-I{sdk_source}/include/types', f'-I{sdk_source}/include/utils',
            f'-I{onnx}/include', str(bench.WORK / 'verify-policy.cpp'),
            str(sdk_source / 'run_policy/s10_policy_runner.cpp'),
            str(sdk_source / 'run_policy/s10_policy_gains.cpp'),
            f'-L{installed_sdk}', f'-Wl,-rpath,{installed_sdk}', '-ls10_policy_gains',
            f'-L{onnx}/lib', f'-Wl,-rpath,{onnx}/lib', '-lonnxruntime', '-o', str(test)], candidate)
    model = str(sdk_source / 'policy/policy.onnx')
    print(output([str(test), model, '80', '2.0'], candidate).strip(), flush=True)
    for index in (1, 2, 3):
        kp, kd = bench.edit_gains(CANDIDATE, candidate, original, index)
        print(output(['ninja', '-C', str(sdk_build), '-j', '4', 'update_s10_policy_gains'], candidate).strip(), flush=True)
        print(output([str(test), model, str(kp), str(kd)], candidate).strip(), flush=True)
        assert bench.digest(executable) == initial_binary
        assert 'no work to do' in output(['ninja', '-C', str(sdk_build), '-j', '4', 'rl_deploy'], candidate)
    kp, kd = bench.edit_gains(CANDIDATE, candidate, original, 4)
    output(['ninja', '-C', str(sdk_build), '-j', '4', 'install'], candidate)
    print(output([str(test), model, str(kp), str(kd)], candidate).strip(), flush=True)
    assert bench.digest(executable) == initial_binary
    assembly.write_text(original)
    output(['ninja', '-C', str(sdk_build), '-j', '4', 'install'], candidate)
    print(output([str(test), model, '80', '2.0'], candidate).strip(), flush=True)


baseline = build(BASE, True)
candidate = build(CANDIDATE, True)
standard_build_log = {'round': 'verify', 'samples': []}
for variant, workspace in ((BASE, baseline), (CANDIDATE, candidate)):
    edit = workspace / bench.gain_path(variant)
    original = edit.read_text()
    try:
        bench.edit_gains(variant, workspace, original, 1)
        sample = bench.clean(variant, workspace, bench.prepare_environment(workspace),
                             standard_build_log, stage='colcon-incremental')
        log = (OUT / sample['log']).read_text()
        target = 'main.cpp.o' if variant == BASE else 's10_policy_gains.s.o'
        compiled = bench.re.findall(r'Building (?:CXX|ASM) object (.+)', log)
        assert len(compiled) == 1 and compiled[0].endswith(target), compiled
    finally:
        edit.write_text(original)
    if variant == CANDIDATE:
        output(['ninja', '-C', str(workspace / 'build/s10_sdk_deploy'), '-j', '4', 'install'],
               workspace)

verify_interfaces(candidate, baseline)
verify_policy(candidate)

full = build(CANDIDATE + '-full', False)
for library in ('rosidl_generator_c', 'rosidl_generator_cpp'):
    relative = f'build/drdds/{library}/drdds'
    source_suffixes = ('.c', '.cpp', '.h', '.hpp', '.py')
    got = manifest(full / relative, source_suffixes)
    expected = manifest(baseline / relative, source_suffixes)
    assert got and got == expected, (library, sorted(set(got) ^ set(expected)),
                                     sorted(name for name in got.keys() & expected.keys()
                                            if got[name] != expected[name]))
    print(f'Default profile {library}: {len(got)} byte-equal generated source files', flush=True)

relative = 'build/drdds/rosidl_generator_py/drdds'
expected_python = {name: sha for name, sha in manifest(baseline / relative, ('.py',)).items()
                   if not name.endswith('__init__.py')}
candidate_python = {name: sha for name, sha in manifest(full / relative, ('.py',)).items()
                    if not name.endswith('__init__.py')}
assert len(expected_python) == 21 and expected_python == candidate_python
print('Default profile Python: 21 byte-equal generated implementation modules', flush=True)

python_check = '''
import drdds.msg as msg
import drdds.srv as srv
from rclpy.serialization import serialize_message, deserialize_message
names = sorted(x for x in dir(msg) if x[0].isupper())
assert len(names) == 20, names
types = [getattr(msg, name) for name in names] + [srv.StdSrvInt32.Request, srv.StdSrvInt32.Response]
for t in types:
    value = t()
    assert deserialize_message(serialize_message(value), t) == value
print('Python default bindings: 20 messages and one service round-trip')
'''
print(output(['bash', '-ec', 'source install/setup.bash; exec python3 -c "$1"', 'verify', python_check],
             full).strip(), flush=True)

