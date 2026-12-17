#!/usr/bin/env bash
# T1 of docs/testing-the-kit.md: a smoke test of claude-new-project.
#
# kit/new-project.sh creates every project this kit produces and had no test of any kind. The test
# asserts on the GENERATED PROJECT rather than on the script, because that is the contract: whatever
# the script does internally, what comes out has to be a working project. That also makes it a
# template-rot check -- a file that config.yaml references but which is never copied shows up here
# and nowhere else.
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TMPROOT="$(mktemp -d)"
trap 'rm -rf "$TMPROOT"' EXIT

fails=0
pass() { echo "PASS $*"; }
fail() { echo "FAIL $*"; fails=$((fails + 1)); }

PROJ="$TMPROOT/my-study"
# Isolated git identity: the script commits, and a CI runner has no global user.name.
export GIT_AUTHOR_NAME="kit test" GIT_AUTHOR_EMAIL="kit@example.invalid"
export GIT_COMMITTER_NAME="kit test" GIT_COMMITTER_EMAIL="kit@example.invalid"
export HOME="$TMPROOT/home"; mkdir -p "$HOME"

if ! bash "$SRC/kit/new-project.sh" "$PROJ" > "$TMPROOT/create.log" 2>&1; then
  cat "$TMPROOT/create.log"
  echo "FAIL new-project.sh exited non-zero"
  exit 1
fi
pass "new-project.sh created a project"

# --- 1. Everything parses -------------------------------------------------------------------
while IFS= read -r f; do
  bash -n "$f" || fail "shell syntax: ${f#"$PROJ"/}"
done < <(find "$PROJ" -name '*.sh' -type f)
pass "every .sh in the generated project parses"

while IFS= read -r f; do
  python3 -m py_compile "$f" 2>/dev/null || fail "python syntax: ${f#"$PROJ"/}"
done < <(find "$PROJ" -name '*.py' -type f)
pass "every .py in the generated project compiles"

python3 -c "import sys, yaml; [yaml.safe_load(open(p)) for p in sys.argv[1:]]" \
  "$PROJ/config/config.yaml" "$PROJ/config/databases.yaml" \
  && pass "config/*.yaml parse" || fail "a config YAML does not parse"

python3 -c "import sys, yaml; sys.exit(yaml.safe_load(open(sys.argv[1])) != {'databases': {}})" \
  "$PROJ/config/databases.yaml" \
  && pass "databases.yaml starts empty (databases are pinned as the plan introduces them)" \
  || fail "databases.yaml ships placeholder entries"
(cd "$PROJ" && python3 scripts/db_pins.py > /dev/null) \
  && pass "db_pins passes on a fresh project" || fail "db_pins fails on a fresh project"

# --- 2. Placeholder substitution, and nothing left behind -------------------------------------
grep -q "<PROJECT NAME>" "$PROJ/CLAUDE.md" \
  && fail "CLAUDE.md still contains <PROJECT NAME>" \
  || pass "CLAUDE.md project name substituted"
grep -q '"<project-name>"' "$PROJ/config/config.yaml" \
  && fail "config.yaml still contains <project-name>" \
  || pass "config.yaml project name substituted"

# Any OTHER angle-bracket placeholder the template defines must be one a human is meant to fill
# (<confirm>, <ask ...>), never a token new-project.sh was supposed to substitute and missed.
stray="$(grep -rhoE '<[a-z]+-?[a-z]*-?name>|<PROJECT [A-Z]+>' "$PROJ" 2>/dev/null | sort -u || true)"
[ -z "$stray" ] && pass "no un-substituted name placeholders anywhere in the tree" \
                || fail "un-substituted placeholders remain: $stray"

# --- 3. Git state ------------------------------------------------------------------------------
if git -C "$PROJ" rev-parse --verify HEAD >/dev/null 2>&1; then
  pass "the project has an initial commit"
  [ -z "$(git -C "$PROJ" status --porcelain)" ] \
    && pass "the generated project's working tree is clean" \
    || fail "the generated project is dirty immediately after creation: $(git -C "$PROJ" status --porcelain | head -3)"
else
  fail "no initial commit was made"
fi

# --- 4. Every script a module invokes exists ---------------------------------------------------
# The kit's own characteristic rot: a process that calls a script the template never shipped. This
# is cheap here and impossible to see from a stub run, whose stub: block never runs the script.
# KNOWN_MISSING is pinned, not open-ended: a script already known to be absent does not fail the
# suite, but any NEW one does, and the known set shrinking is also reported. Pinning is what keeps
# this from becoming a permanent exemption nobody revisits.
KNOWN_MISSING="scripts/dada2_denoise.R"
absent=""
while IFS= read -r ref; do
  [ -f "$PROJ/$ref" ] || absent="$absent $ref"
done < <(grep -rhoE 'scripts/[A-Za-z0-9_]+\.(py|R)' "$PROJ/workflow" 2>/dev/null | sort -u)
absent="$(echo $absent)"
if [ "$absent" = "$KNOWN_MISSING" ]; then
  echo "KNOWN DEFECT: workflow/ references $KNOWN_MISSING, which the template does not ship."
  echo "  DADA2_DENOISE is wired into main.nf and 'amplicon' is in the template's default steps,"
  echo "  so a default fresh project fails on its first real amplicon task. Not failed here"
  echo "  because the fix is an owner decision: ship a DADA2 script, or drop amplicon from the"
  echo "  default steps. A stub run cannot see this -- the stub: block never runs the script."
  pass "no NEW missing script references (known set unchanged)"
elif [ -z "$absent" ]; then
  pass "every scripts/* referenced by workflow/ exists (known defect appears fixed: update"\
       "KNOWN_MISSING in this test)"
else
  fail "workflow/ references scripts that were not shipped: $absent (known: $KNOWN_MISSING)"
fi

# --- 5. The project's own checks run, and fail HONESTLY on a fresh project ---------------------
# A fresh project has no results and no approved plan, so these must FAIL -- but with a readable
# summary, not a traceback. A gate that crashes teaches a new user to ignore it.
out="$(cd "$PROJ" && python3 scripts/check_release.py 2>&1 || true)"
case "$out" in
  *Traceback*) fail "check_release.py tracebacks on a fresh project: $(echo "$out" | tail -3)";;
  "")          fail "check_release.py printed nothing on a fresh project";;
  *)           pass "check_release.py runs and reports on a fresh project";;
esac
printf '%s' "$out" | grep -q "RELEASE OK" \
  && fail "check_release.py says RELEASE OK on an empty project" \
  || pass "check_release.py does not pass an empty project"

out="$(cd "$PROJ" && python3 scripts/plan_hash.py --check 2>&1 || true)"
case "$out" in
  *Traceback*) fail "plan_hash.py --check tracebacks on the template plan";;
  "")          fail "plan_hash.py --check printed nothing";;
  *)           pass "plan_hash.py --check reports on the template plan";;
esac

# --- 6. Re-running is non-destructive ----------------------------------------------------------
# The script is documented to keep existing files. Prove it: edit a file, re-run, check it survived.
echo "# a local note the owner added" >> "$PROJ/CLAUDE.md"
sentinel="$(md5sum < "$PROJ/CLAUDE.md")"
bash "$SRC/kit/new-project.sh" "$PROJ" > "$TMPROOT/rerun.log" 2>&1 || fail "re-run exited non-zero"
[ "$(md5sum < "$PROJ/CLAUDE.md")" = "$sentinel" ] \
  && pass "re-running new-project.sh leaves an edited CLAUDE.md untouched" \
  || fail "re-running new-project.sh overwrote an edited CLAUDE.md"

echo
if [ "$fails" = 0 ]; then
  echo "new-project.sh: all checks passed"
else
  echo "new-project.sh: $fails check(s) failed"
  exit 1
fi
