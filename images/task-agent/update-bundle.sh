#!/bin/sh
# The Git hook reference-transaction of the workspace. It keeps .task/bundle equal to the branch task: one ref, with the
# base commit as its prerequisite. The publisher fetches this file.
#
# This hook and not post-commit, because an amend, a rebase and a reset change the branch too. It runs after each change
# of a ref and compares the branch with the bundle. The list of refs that Git gives on stdin is not enough: it does not
# show a rename as a change of the branch.
#
# An old bundle goes away first, so a hook that fails leaves no bundle and not an old one. The container also runs this
# at each start.
#
# The agent can break or remove this hook. The publisher trusts nothing in the file.
set -eu
[ "$1" = committed ] || exit 0

git_dir="$(git rev-parse --path-format=absolute --git-common-dir)"
directory="${git_dir%/.git}/.task"
bundle="$directory/bundle"
new="$directory/new.$$"
trap 'rm -f "$new"' EXIT

# Again after each new bundle, because the branch can move while this makes one.
while :; do
  head="$(git rev-parse --quiet --verify refs/heads/task)" || head=""
  [ "$(git bundle list-heads "$bundle" 2>/dev/null)" != "$head refs/heads/task" ] || exit 0
  rm -f "$bundle"
  base="$(git config task.base)"
  # Git makes no bundle without a commit. A branch that is not on top of the base commit has no valid bundle.
  if [ -z "$head" ] || [ "$head" = "$base" ] || ! git merge-base --is-ancestor "$base" "$head"; then exit 0; fi
  mkdir -p "$directory"
  git bundle create --quiet "$new" refs/heads/task "^$base"
  # A rename, so that a reader never sees half a file.
  mv "$new" "$bundle"
done
