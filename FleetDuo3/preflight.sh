#!/usr/bin/env bash
set -eu
cd "$(dirname "$0")"
for tool in python3 git bwrap; do command -v "$tool" || exit 1; done
python3 tests/test_studio.py
if ! bwrap --unshare-all --ro-bind /usr /usr --symlink usr/lib /lib --symlink usr/lib /lib64 --proc /proc --dev /dev /usr/bin/true; then
  echo 'Bubblewrap failed. Do not enable scheduling. Check user namespace support on your Arch host.' >&2
  exit 1
fi
python3 tests/test_all.py
python3 fleet.py doctor
