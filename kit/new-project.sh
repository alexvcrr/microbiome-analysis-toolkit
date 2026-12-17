#!/usr/bin/env bash
# Create (or retrofit) an analysis project from the kit template.
#
#   claude-new-project <folder> [--name NAME] [--no-git]
#
# - New folder: copies the template, fills in the project name, runs git init + a first commit.
# - Existing folder: adds only the files that are missing (never overwrites), lists what it skipped,
#   and leaves git alone if the folder is already a repository.
set -euo pipefail

SELF="$(readlink -f "${BASH_SOURCE[0]}")"
TEMPLATE="$(dirname "$SELF")/project-template"
[ -d "$TEMPLATE" ] || { echo "template not found at $TEMPLATE" >&2; exit 1; }

DIR=""; NAME=""; GIT=1
while [ $# -gt 0 ]; do
  case $1 in
    --name) NAME="$2"; shift;;
    --no-git) GIT=0;;
    -h|--help) sed -n 2,9p "$SELF"; exit 0;;
    -*) echo "unknown option: $1" >&2; exit 1;;
    *) DIR="$1";;
  esac
  shift
done
[ -n "$DIR" ] || { sed -n 2,9p "$SELF"; exit 1; }

mkdir -p "$DIR"; DIR="$(cd "$DIR" && pwd)"
NAME="${NAME:-$(basename "$DIR")}"
existing=0; [ -n "$(ls -A "$DIR" 2>/dev/null)" ] && existing=1

# Copy file by file so nothing is ever overwritten.
# Generated paths are PRUNED. `find` does not know about .gitignore, so a maintainer who has ever
# run the template's own tests or a stub run in their checkout would otherwise ship .nextflow/,
# .nextflow.log, .pytest_cache/, __pycache__/, tests/output/ and stale logs/nextflow/ reports into
# every new project -- measured, not hypothetical: all eight were present and copyable. The prune
# list is explicit rather than derived from git, because the installed kit under
# ~/.local/share/ is not a git repository.
added=(); skipped=()
while IFS= read -r -d '' src; do
  rel="${src#"$TEMPLATE"/}"; dst="$DIR/$rel"
  if [ -e "$dst" ]; then skipped+=("$rel"); continue; fi
  mkdir -p "$(dirname "$dst")"; cp -p "$src" "$dst"; added+=("$rel")
done < <(find "$TEMPLATE" \
  \( -name .git -o -name .nextflow -o -name work -o -name __pycache__ \
     -o -name .pytest_cache -o -name output \) -prune -o \
  -type f ! -name '.nextflow.log*' ! -name '*.pyc' \
  ! -name 'trace_*.tsv' ! -name 'report_*.html' ! -name 'timeline_*.html' \
  -print0)

# Fill in the project name only in files we just created
for rel in "${added[@]}"; do
  case "$rel" in
    CLAUDE.md)          sed -i "s|<PROJECT NAME>|$NAME|" "$DIR/$rel";;
    config/config.yaml) sed -i "s|\"<project-name>\"|\"$NAME\"|" "$DIR/$rel";;
  esac
done
chmod +x "$DIR"/scripts/*.py "$DIR"/workflow/run_slurm.sh "$DIR"/tests/*.sh 2>/dev/null || true

# Existing CLAUDE.md kept? Drop the template next to it so the project sections can be merged in.
for s in "${skipped[@]}"; do
  if [ "$s" = "CLAUDE.md" ] && [ ! -e "$DIR/CLAUDE.kit-template.md" ]; then
    sed "s|<PROJECT NAME>|$NAME|" "$TEMPLATE/CLAUDE.md" > "$DIR/CLAUDE.kit-template.md"
    added+=("CLAUDE.kit-template.md (merge into your CLAUDE.md, then delete)")
  fi
done

echo "Project: $NAME  ($DIR)"
echo "  added ${#added[@]} file(s)"
if [ "${#skipped[@]}" -gt 0 ]; then
  echo "  kept ${#skipped[@]} existing file(s) unchanged:"; printf '    %s\n' "${skipped[@]}"
fi

if [ "$GIT" = 1 ]; then
  if git -C "$DIR" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    echo "  git: existing repository left as is. Review and commit the added files yourself."
  else
    git -C "$DIR" init -q
    git -C "$DIR" add -A
    if git -C "$DIR" -c core.hooksPath=/dev/null commit -qm "Project scaffold from claude-microbiome-kit" 2>/dev/null; then
      echo "  git: initialized with a first commit"
    else
      echo "  git: initialized and files staged (set git user.name/user.email, then commit)"
    fi
  fi
fi

cat <<EOF

Next steps:
  1. Edit CLAUDE.md (study, data, compute) and fill FILL_ME in workflow/conf/slurm.config and
     workflow/run_slurm.sh (account, partition, NXF_WORK scratch path). config/databases.yaml starts
     empty: pin each database when the analysis plan introduces it (entry + validation.required_databases;
     check with python3 scripts/db_pins.py)
  2. Put raw data in data/raw/ (symlinks to your storage are fine), then record checksums:
       (cd data/raw && find -L . -type f ! -name .gitkeep -exec sha256sum {} +) > data/meta/raw_manifest.sha256
  3. Pick the project's EXISTING conda env(s) with Claude: it surveys them
       (python3 scripts/project_envs.py survey --needs <pkgs> --r <R pkgs>)
     and proposes which env runs which analysis; you agree. They go in ENVS in workflow/lib/Env.groovy
     and the CLAUDE.md "Environments" table. Nothing is built per process; see workflow/envs/README.md.
  4. Write docs/analysis_plan.md, commit it, and ask Claude to run the plan-reviewer agent. Then:
       bash workflow/run_slurm.sh --check      (pre-flight: clean commit, approved plan, tests, stub run)
       sbatch workflow/run_slurm.sh
  5. cd "$DIR" && claude
EOF
[ "$existing" = 1 ] && echo "(Existing project: move files into the kit layout gradually; hooks enforce rules once config/config.yaml and workflow/ exist.)"
exit 0
