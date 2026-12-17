#!/usr/bin/env bash
# Behavioural tests for install.sh, run against a throwaway HOME.
#
# Why this exists: install.sh used to `cp` claude/CLAUDE.md over ~/.claude/CLAUDE.md wholesale,
# which deleted everything a user had written outside the microbiome-kit block -- the very thing
# the markers and the kit file's "edit outside this block" comment promise to preserve. CI only
# ran `bash -n` on the installer, so nothing noticed. These tests assert the preservation
# contract, not just that the script parses.
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TMPROOT="$(mktemp -d)"
trap 'rm -rf "$TMPROOT"' EXIT

fails=0
pass() { echo "PASS $*"; }
fail() { echo "FAIL $*"; fails=$((fails + 1)); }

fresh_home() { # $1 = case name -> echoes the new HOME
  local h="$TMPROOT/$1"
  mkdir -p "$h/.claude"
  echo "$h"
}

LOCAL_MARKER='# Lab-local notes (my cluster rules)'
LOCAL_RULE='- never --exclude=moneta'

# ---------------------------------------------------------------------------
# 1. An existing CLAUDE.md with a kit block: the block updates, local notes survive.
# ---------------------------------------------------------------------------
H="$(fresh_home marked)"
{
  echo "<!-- microbiome-kit:start (old) -->"
  echo "# Lab-wide rules (all projects)"
  echo "- STALE RULE THAT MUST BE REPLACED"
  echo "<!-- microbiome-kit:end -->"
  echo
  echo "$LOCAL_MARKER"
  echo "$LOCAL_RULE"
} > "$H/.claude/CLAUDE.md"

HOME="$H" bash "$SRC/install.sh" > "$TMPROOT/marked.log" 2>&1 || {
  cat "$TMPROOT/marked.log"; fail "install.sh exited non-zero on a marked CLAUDE.md"; }

if grep -qF -- "$LOCAL_RULE" "$H/.claude/CLAUDE.md"; then
  pass "local notes outside the kit block survive an install"
else
  fail "local notes were DELETED by install.sh (the regression this test exists for)"
fi

if grep -qF "STALE RULE THAT MUST BE REPLACED" "$H/.claude/CLAUDE.md"; then
  fail "the old kit block was not replaced"
else
  pass "the old kit block was replaced"
fi

# The spliced result must still be spliceable next time: exactly one marker pair.
for m in '<!-- microbiome-kit:start' '<!-- microbiome-kit:end -->'; do
  n="$(grep -cF "$m" "$H/.claude/CLAUDE.md")"
  [ "$n" = 1 ] && pass "exactly one '$m' marker after splice" \
                || fail "found $n of '$m' after splice (want 1)"
done

# A second install must be idempotent.
cp "$H/.claude/CLAUDE.md" "$TMPROOT/once.md"
HOME="$H" bash "$SRC/install.sh" > /dev/null 2>&1
if diff -q "$TMPROOT/once.md" "$H/.claude/CLAUDE.md" > /dev/null; then
  pass "a second install leaves CLAUDE.md byte-identical"
else
  fail "install.sh is not idempotent on CLAUDE.md"
fi

# ---------------------------------------------------------------------------
# 2. An existing CLAUDE.md with NO kit block: contents must not be lost.
# ---------------------------------------------------------------------------
H="$(fresh_home unmarked)"
printf '%s\n%s\n' "$LOCAL_MARKER" "$LOCAL_RULE" > "$H/.claude/CLAUDE.md"
HOME="$H" bash "$SRC/install.sh" > "$TMPROOT/unmarked.log" 2>&1 || {
  cat "$TMPROOT/unmarked.log"; fail "install.sh exited non-zero on an unmarked CLAUDE.md"; }

if grep -qF -- "$LOCAL_RULE" "$H/.claude/CLAUDE.md"; then
  pass "an unmarked CLAUDE.md keeps its previous contents"
else
  fail "an unmarked CLAUDE.md was overwritten and its contents lost"
fi
grep -qiF "no kit block" "$TMPROOT/unmarked.log" \
  && pass "the unmarked case warns the user to merge" \
  || fail "the unmarked case did not warn"

# ---------------------------------------------------------------------------
# 3. No CLAUDE.md at all: install it verbatim.
# ---------------------------------------------------------------------------
H="$(fresh_home absent)"
HOME="$H" bash "$SRC/install.sh" > /dev/null 2>&1
if diff -q "$SRC/claude/CLAUDE.md" "$H/.claude/CLAUDE.md" > /dev/null; then
  pass "a fresh install writes CLAUDE.md verbatim"
else
  fail "a fresh install did not write CLAUDE.md verbatim"
fi

# ---------------------------------------------------------------------------
# 4. --dry-run must not touch an existing CLAUDE.md.
# ---------------------------------------------------------------------------
H="$(fresh_home dryrun)"
printf '%s\n%s\n' "$LOCAL_MARKER" "$LOCAL_RULE" > "$H/.claude/CLAUDE.md"
before="$(md5sum < "$H/.claude/CLAUDE.md")"
HOME="$H" bash "$SRC/install.sh" --dry-run > /dev/null 2>&1
after="$(md5sum < "$H/.claude/CLAUDE.md")"
[ "$before" = "$after" ] && pass "--dry-run leaves CLAUDE.md untouched" \
                         || fail "--dry-run modified CLAUDE.md"

echo
if [ "$fails" = 0 ]; then
  echo "install.sh: all checks passed"
else
  echo "install.sh: $fails check(s) failed"
  exit 1
fi
