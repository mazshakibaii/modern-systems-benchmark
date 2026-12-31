#!/usr/bin/env bash
# Create a deterministic test repo with N linked worktrees.
#   ./gen_repo.sh [ROOT] [N] [FILES_PER_DIR]
set -euo pipefail
ROOT="${1:-${WBOLT_WORK:-/tmp/wbolt}/repo}"
N="${2:-20}"
FILES_PER_DIR="${3:-30}"

rm -rf "$ROOT"
mkdir -p "$ROOT"
cd "$ROOT"
git init -q -b main
git config user.email bench@example.com
git config user.name bench

for d in src lib docs tests; do
  mkdir -p "$d"
  for i in $(seq 1 "$FILES_PER_DIR"); do
    # ~1KB deterministic content
    for j in $(seq 1 12); do
      echo "file $d/$i line $j: the quick brown fox jumps over the lazy dog 0123456789"
    done > "$d/f$i.txt"
  done
done
git add .
git commit -qm "base"

for i in $(seq 1 "$N"); do
  branch="feature-$i"
  wt="$ROOT/../wt-$i"
  git worktree add -q -b "$branch" "$wt"
  # Some realistic dirt: one modified tracked file and one untracked file per worktree.
  echo "local change $i" >> "$wt/src/f1.txt"
  echo "scratch $i" > "$wt/scratch-$i.tmp"
done

echo "repo: $ROOT with $N linked worktrees"
