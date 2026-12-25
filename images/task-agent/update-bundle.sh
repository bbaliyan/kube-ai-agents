#!/bin/sh
# The Git hook reference-transaction of the workspace. It keeps .task/bundle equal to the files of the branch task. The
# publisher fetches this file and uses only the final files, so the bundle holds one commit with these files on top of
# the base commit. The commits of the agent stay here: a merge or an old large file in them cannot spoil the bundle.
#
# This hook and not post-commit, because an amend, a rebase and a reset change the branch too. It runs after each change
# of a ref and does not read the refs that Git gives on stdin, because they do not show each change of the branch.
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

# Fixed names and dates: the same files always give the same commit, so the ID tells whether the bundle is current.
export GIT_AUTHOR_NAME=task GIT_AUTHOR_EMAIL=task GIT_AUTHOR_DATE="@0 +0000"
export GIT_COMMITTER_NAME=task GIT_COMMITTER_EMAIL=task GIT_COMMITTER_DATE="@0 +0000"
base="$(git config task.base)" || base=""

# Again after each new bundle, because the branch can move while this makes one.
for _ in 1 2 3 4 5; do
  tree="$(git rev-parse --quiet --verify "refs/heads/task^{tree}")" || tree=""
  tip="$(git commit-tree "$tree" -p "$base" -m task 2>/dev/null)" || tip=""
  if [ -n "$tip" ] && [ "$(git bundle list-heads "$bundle" 2>/dev/null)" = "$tip refs/heads/task" ]; then exit 0; fi
  rm -f "$bundle"
  # There is no branch, or it changes no file.
  if [ -z "$tree" ] || [ "$tree" = "$(git rev-parse "$base^{tree}")" ]; then exit 0; fi
  [ -n "$tip" ] || { echo "task-agent: no commit for the bundle" >&2; exit 1; }
  mkdir -p "$directory"
  # "git bundle create" takes the name of the ref from the repo, and there it names the commits of the agent. So this
  # writes the header, see gitformat-bundle(5).
  {
    printf '# v2 git bundle\n-%s\n%s refs/heads/task\n\n' "$base" "$tip"
    printf '%s\n^%s\n' "$tip" "$base" | git pack-objects --quiet --revs --thin --stdout
  } >"$new"
  # A rename, so that a reader never sees half a file.
  mv "$new" "$bundle"
done
# The branch did not stand still. The hook of the last change makes the bundle.
rm -f "$bundle"
