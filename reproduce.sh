#!/usr/bin/env bash
set -euo pipefail

bundle="$(cd "$(dirname "$0")" && pwd)"
image=ros@sha256:a18afd4a42ad603579d03b9012385dfeaf2e848423f0a6c41699766e7849c86c
work="$(mktemp -d /tmp/s10-paired-repro.XXXXXXXX)"
mode="${1:-benchmark}"

case "$mode" in
  benchmark|verify) ;;
  *) echo "Usage: bash reproduce.sh [benchmark|verify]" >&2; exit 2 ;;
esac

echo "Evidence workspace: $work"
export_source() {
  local url="$1" ref="$2" tree="$3"
  local source="$work/git-$tree"
  git init -q "$source"
  git -C "$source" fetch --no-tags --depth=1 "$url" "$ref"
  mkdir -p "$work/$tree"
  git -C "$source" archive "$ref" src/drdds src/S10_sdk_deploy | tar -xf - -C "$work/$tree"
}

upstream=https://github.com/DeepRoboticsLab/sdk_deploy.git
export_source "$upstream" aebe93a7db39ecfec01af40ba269b8456b733d94 baseline-tree
export_source "$upstream" b566bc2b86de89cd932e765e49beff3617256005 elf-topics-tree
git -C "$work/elf-topics-tree" apply "$bundle/s10-c-profile.patch"
git -C "$work/elf-topics-tree" apply "$bundle/s10-c-build-and-gains.patch"

if [[ "$mode" == benchmark ]]; then
  export_source https://github.com/zhizhi200271/sdk_deploy.git b5b96e52d775f0976a956118e27127723b05c027 zhizhi-o3-tree
  git -C "$work/zhizhi-o3-tree" apply "$bundle/zhizhi-o3-control.patch"
  export_source https://github.com/Baorui-Qin/sdk_deploy.git 39e4e5f310e8f09e0ec5949734cdfc7f115688f6 qbr-tree
  tool=ninja-comparison.py
  evidence=topics-four
else
  cp -a "$work/elf-topics-tree" "$work/elf-topics-tree-full"
  tool=validate-candidate.py
  evidence=checks
fi

cp "$bundle/ninja-comparison.py" "$bundle/increment.json" "$bundle/validate-candidate.py" "$bundle/verify-policy.cpp" "$work/"
mkdir -p "$work/ubuntu-debs"
cp "$bundle/ubuntu-debs.sha256" "$work/ubuntu-debs/"
if ! docker image inspect "$image" >/dev/null 2>&1; then
  docker pull --platform linux/arm64 "$image"
fi
docker run --rm --pull never --platform linux/arm64 \
  --mount "type=bind,source=$work/ubuntu-debs,target=/packages" --entrypoint bash "$image" \
  -ec 'apt-get -q update; cd /packages; apt-get download ninja-build=1.10.1-1 ccache=4.5.1-1 libhiredis0.14=0.14.1-2; sha256sum -c ubuntu-debs.sha256'

docker run --rm --pull never --platform linux/arm64 --network none --cpus 4 \
  -e "S10_VARIANTS=baseline-tree elf-topics-tree zhizhi-o3-tree qbr-tree" \
  -e S10_TOPICS=ON -e S10_CANDIDATE=elf-topics-tree \
  -e S10_DISABLE_CACHE=1 -e S10_SCREEN=0 -e S10_INCREMENTS=1 -e "S10_EVIDENCE=$evidence" \
  --mount "type=bind,source=$work,target=/work" --entrypoint bash "$image" \
  -ec 'dpkg -i /work/ubuntu-debs/*.deb >/tmp/s10-apt.log 2>&1 || { cat /tmp/s10-apt.log; exit 1; }; source /opt/ros/humble/setup.bash; export TMPDIR=/tmp; exec python3 "/work/$1"' s10 "$tool"

echo "Evidence: $work/$evidence"

