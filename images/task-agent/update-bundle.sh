#!/bin/sh
# The Git hook reference-transaction of the workspace. It keeps .task/bundle equal to the branch task: one ref, with the
# base commit as its prerequisite. The publisher fetches this file.
#
# This hook and not post-commit, because an amend, a rebase and a reset change the branch too. Git runs it for each
# change of a ref and gives "<old> <new> <ref>" on stdin.
#
# The agent can break or remove this hook. The publisher trusts nothing in the file.
set -eu
[ "$1" = committed ] || exit 0
grep ' refs/heads/task$' >/dev/null || exit 0

git_dir="$(git rev-parse --path-format=absolute --git-common-dir)"
directory="${git_dir%/.git}/.task"
base="$(git config task.base)"
mkdir -p "$directory"
if [ "$(git rev-list --count refs/heads/task "^$base")" = 0 ]; then
  # Git makes no bundle without a commit.
  rm -f "$directory/bundle"
  exit 0
fi
# A rename, so that a reader never sees half a file.
new="$(mktemp "$directory/new.XXXXXX")"
git bundle create --quiet "$new" refs/heads/task "^$base"
mv "$new" "$directory/bundle"
