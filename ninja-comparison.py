import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import time
from pathlib import Path

WORK = Path('/work')
ROOT = Path('/bench')
OUT = WORK / os.environ.get('S10_EVIDENCE', 'ninja-evidence')
VARIANTS = tuple(os.environ.get('S10_VARIANTS', 'baseline-tree refined-tree zhizhi-tree shared-tree').split())
EDIT = json.loads((WORK / 'increment.json').read_text())['incremental']
JOBS = os.environ.get('S10_JOBS', '4')
GENERATOR = os.environ.get('S10_GENERATOR', 'Ninja')
TOPICS = os.environ.get('S10_TOPICS', 'OFF')
COMMON_ENV = dict(os.environ, CMAKE_BUILD_PARALLEL_LEVEL=JOBS, MAKEFLAGS=f'-j{JOBS}')
PILOT = os.environ.get('S10_SCREEN', '1') == '1'


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def capture(*args):
    return subprocess.check_output(args, text=True, env=COMMON_ENV).strip()


def build(variant, label, command, cwd, env, record):
    log = OUT / f"{record['round']}-{variant}-{label}.log"
    with log.open('wb') as stream:
        started = time.perf_counter_ns()
        process = subprocess.run(command, stdout=stream, stderr=subprocess.STDOUT, cwd=cwd, env=env)
        seconds = (time.perf_counter_ns() - started) / 1e9
    print(f"{record['round']} {variant} {label} {seconds:.6f} s (exit {process.returncode})", flush=True)
    if process.returncode:
        print(log.read_text(errors='replace')[-8000:], flush=True)
        process.check_returncode()
    row = dict(variant=variant, stage=label, seconds=seconds, command=command,
               cwd=str(cwd), log=log.name, log_sha256=digest(log))
    record['samples'].append(row)
    return row


def clean(variant, ws, env, record, stage='clean'):
    flags = [
        '-G', GENERATOR, '-DBUILD_PLATFORM=arm', '-DCMAKE_BUILD_TYPE=Release',
        '-DCMAKE_C_COMPILER_LAUNCHER=ccache', '-DCMAKE_CXX_COMPILER_LAUNCHER=ccache',
        '-DDRDDS_S10_C_PROFILE=ON', f'-DDRDDS_S10_RUNTIME_TOPICS_ONLY={TOPICS}', '-DS10_FAST_INTERFACE_SET=ON',
        '-DS10_FAST_DEPLOY_MODE=ON', '-DS10_USE_FAST_LINKER=OFF',
    ]
    command = [
        'colcon', '--log-base', str(ws / 'log'), 'build', '--base-paths', 'src/drdds', 'src/S10_sdk_deploy',
        '--packages-up-to', 's10_sdk_deploy', '--executor', 'sequential',
        '--event-handlers', 'console_direct+', '--cmake-args', *flags,
    ]
    result = build(variant, stage, command, ws, env, record)
    for package in ('drdds', 's10_sdk_deploy'):
        prefix = ws / 'build' / package
        ninja_log = prefix / '.ninja_log'
        if ninja_log.is_file():
            suffix = '' if stage == 'clean' else f'-{stage}'
            shutil.copyfile(ninja_log, OUT / f"{record['round']}-{variant}-{package}{suffix}.ninja.log")
        stamp = prefix / '_drdds_batch_codegen.stamp'
        if stamp.is_file():
            result['batch'] = stamp.read_text().strip()
    sdk = ws / 'build/s10_sdk_deploy'
    if GENERATOR == 'Ninja':
        commands = capture('ninja', '-C', str(sdk), '-t', 'commands', 'rl_deploy')
        flags = re.findall(r'(?:^|\s)(-O(?:[0123gsz]|fast))(?=\s|$)', commands)
        result['sdk_optimization_flags'] = sorted(set(flags))
    return result


def gain_path(variant):
    if variant.startswith('elf'):
        return 'src/S10_sdk_deploy/run_policy/s10_policy_gains.s'
    return EDIT['baseline' if variant == 'baseline-tree' else 'candidate']['file']


def edit_gains(variant, ws, original, index):
    path = gain_path(variant)
    kp = 80 + index
    kd = (20 + index) / 10
    if variant == 'baseline-tree':
        values = ('Vec4f(80, 80, 80, 0.)', f'Vec4f({kp}, {kp}, {kp}, 0.)',
                  'Vec4f(2, 2, 2, 0.8)', f'Vec4f({kd:.1f}, {kd:.1f}, {kd:.1f}, 0.8)')
    elif variant == 'qbr-tree':
        values = ('const float kp_ = 80.0f', f'const float kp_ = {kp:.1f}f',
                  'const float kd_ = 2.0f', f'const float kd_ = {kd:.1f}f')
    elif variant.startswith('elf'):
        values = ('80.0, 80.0, 80.0, 0.0', f'{kp:.1f}, {kp:.1f}, {kp:.1f}, 0.0',
                  ' 2.0,  2.0,  2.0, 0.8', f' {kd:.1f},  {kd:.1f},  {kd:.1f}, 0.8')
    else:
        values = ('80.0f, 80.0f, 80.0f, 0.0f', f'{kp:.1f}f, {kp:.1f}f, {kp:.1f}f, 0.0f',
                  '2.0f, 2.0f, 2.0f, 0.8f', f'{kd:.1f}f, {kd:.1f}f, {kd:.1f}f, 0.8f')
    kp_before, kp_after, kd_before, kd_after = values
    assert original.count(kp_before) == original.count(kd_before) == 1, path
    (ws / path).write_text(original.replace(kp_before, kp_after).replace(kd_before, kd_after))
    return [kp, kd]


def incremental(variant, ws, env, record, target='rl_deploy', stage='incremental'):
    sdk = ws / 'build/s10_sdk_deploy'
    if GENERATOR == 'Ninja':
        result = build(variant, stage, ['ninja', '-C', str(sdk), '-j', JOBS, target], ws, env, record)
    elif target == 'rl_deploy':
        result = clean(variant, ws, env, record, stage=stage)
    else:
        command = ['cmake', '--build', str(sdk), '--target', target, '--parallel', JOBS]
        result = build(variant, stage, command, ws, env, record)
    log = (OUT / result['log']).read_text(errors='replace')
    assert 'Building CXX object' in log or 'Building ASM object' in log, log
    assert 'Linking CXX' in log, log
    assert 'Batch generating ROS interfaces' not in log, log
    paths = re.findall(r'Building (?:CXX|ASM) object (.+)', log)
    expected = 'main.cpp.o' if variant == 'baseline-tree' else 'run_policy/s10_policy_gains.cpp.o'
    if variant.startswith('elf'):
        expected = 'run_policy/s10_policy_gains.s.o'
    assert len(paths) == 1 and paths[0].endswith(expected), log
    result['compiled_object'] = paths[0]
    return result


def load_installed_gains(path):
    code = '''
import ctypes, json, sys
library = ctypes.CDLL(sys.argv[1])
payload = ctypes.c_float * 8
try:
    gains = list(payload.in_dll(library, 's10_policy_gains_values'))
except ValueError:
    get = library._Z17GetS10PolicyGainsv
    get.restype = ctypes.POINTER(payload)
    gains = list(get().contents)
print(json.dumps(gains))
'''
    return json.loads(capture('python3', '-c', code, str(path)))


def prepare_environment(workspace):
    return {**COMMON_ENV, 'CCACHE_DIR': str(workspace / 'cold-ccache'),
            'CCACHE_DISABLE': os.environ.get('S10_DISABLE_CACHE', '0')}


def main():
    OUT.mkdir(exist_ok=True)
    result = {'system': platform.platform(), 'parallel_jobs': int(JOBS), 'generator': GENERATOR,
              'cpu_limit': Path('/sys/fs/cgroup/cpu.max').read_text().strip(),
              'compiler': capture('g++', '-dumpfullversion'), 'cmake': capture('cmake', '--version').splitlines()[0],
              'ninja': capture('ninja', '--version'), 'cache': capture('ccache', '--version').splitlines()[0], 'runs': []}
    for round_number in range(1, (1 if PILOT else len(VARIANTS)) + 1):
        round_dir = ROOT / f'round-{round_number}'
        round_dir.mkdir(parents=True)
        rotated = VARIANTS[round_number-1:] + VARIANTS[:round_number-1]
        record = {'round': round_number, 'clean_order': rotated, 'samples': []}
        result['runs'].append(record)
        trees = {}
        originals = {}
        for variant in rotated:
            ws = round_dir / variant
            shutil.copytree(WORK / variant / 'src', ws / 'src', symlinks=True)
            trees[variant] = ws
            originals[variant] = (ws / gain_path(variant)).read_text()
        for variant in rotated:
            clean(variant, trees[variant], prepare_environment(trees[variant]), record)
        for index in range(1, int(os.environ.get('S10_INCREMENTS', '3' if PILOT else '2')) + 1):
            for variant in rotated:
                ws = trees[variant]
                target = edit_gains(variant, ws, originals[variant], index)
                row = incremental(variant, ws, prepare_environment(ws), record, stage=f'incremental-{index}')
                row['edited'] = target
                if variant == 'shared-tree' or variant.startswith('elf'):
                    installed = ws / 'install/s10_sdk_deploy/lib/s10_sdk_deploy'
                    executable = installed / 'rl_deploy'
                    library = installed / 'libs10_policy_gains.so'
                    original_binary = digest(executable)
                    original_library = digest(library)
                    target = edit_gains(variant, ws, originals[variant], 10 + index)
                    row = incremental(variant, ws, prepare_environment(ws), record,
                                      target='update_s10_policy_gains', stage=f'install-gains-{index}')
                    actual = load_installed_gains(library)
                    expected_gains = [target[0]] * 3 + [0.0] + [target[1]] * 3 + [0.8]
                    assert all(abs(a - b) < 1e-6 for a, b in zip(actual, expected_gains)), (actual, expected_gains)
                    assert original_binary == digest(executable) and original_library != digest(library)
                    row.update(edited=target, installed_values=actual, installed_executable_sha256=original_binary)
        (OUT / 'results.json').write_text(json.dumps(result, indent=2) + '\n')
        shutil.rmtree(round_dir)


if __name__ == '__main__':
    main()

