#!/bin/bash
# sandbox.sh <directory> <command>...: the interface of the sandbox of a consumer, for run.sh. It has another user, an empty
# environment and a copy of the directory, and no more isolation than that.
set -euo pipefail
base="$(mktemp -d)"
cp -r "$1" "$base/src"
shift
mkdir "$base/home" "$base/tmp"
chown -R 64000:64000 "$base"
cd "$base/src"
exec env -i HOME="$base/home" TMPDIR="$base/tmp" LANG=C.UTF-8 PATH=/usr/local/bin:/usr/bin:/bin \
  setpriv --reuid=64000 --regid=64000 --clear-groups --no-new-privs "$@" 2>&1
