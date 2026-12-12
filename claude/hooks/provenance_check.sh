#!/usr/bin/env bash
# Stop hook: runs when Claude is about to finish its turn.
# exit 2 => Claude is told (via stderr) to keep working and fix the listed issues.
input=$(cat)
# Prevent infinite loops: if we already blocked once this turn, let it stop.
if [ "$(printf '%s' "$input" | jq -r '.stop_hook_active // false')" = "true" ]; then exit 0; fi
cd "${CLAUDE_PROJECT_DIR:-.}" || exit 0
# Only enforce in analysis projects created from the kit template.
[ -f config/config.yaml ] && [ -d workflow ] || exit 0

issues=""

# 1) Results newer than the provenance record
if [ -d results ]; then
  if [ -f results/PROVENANCE.json ]; then
    newer=$(find results -type f -newer results/PROVENANCE.json ! -name 'PROVENANCE.json' ! -path '*/.snakemake/*' 2>/dev/null | head -n 5)
  else
    newer=$(find results -type f ! -name '.gitkeep' 2>/dev/null | head -n 5)
  fi
  [ -n "$newer" ] && issues+="- results/ has files newer than results/PROVENANCE.json (e.g. $(echo $newer | cut -c1-200)). Run: python scripts/write_provenance.py\n"
fi

# 2) Conda envs (lab rule 2): processes use EXISTING envs registered in workflow/lib/Env.groovy; none built.
if grep -qs 'ENVS' workflow/lib/Env.groovy && [ -f scripts/project_envs.py ]; then
  enverr=$(python3 scripts/project_envs.py check 2>&1 | grep '^ERROR' | grep -v 'is not set' | head -n 5)
  [ -n "$enverr" ] && issues+="- conda env registry problems (python3 scripts/project_envs.py check):\n$enverr\n"
fi
# Env spec files created or edited this session (any project, including legacy ones that still build envs).
if git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  specs=$(git status --porcelain -- 'workflow/envs/*.yml' 'workflow/envs/*.yaml' 'workflow/**/environment.yml' 2>/dev/null | awk '{print $2}' | head -n 5)
  [ -n "$specs" ] && issues+="- env spec file(s) created/changed: $(echo $specs). Processes should use existing envs (lab rule 2). Unless the user asked for this, revert it and propose an existing env; any env update or new env needs the user's agreement first.\n"
fi

# 2b) A report written from results that no stats review has seen yet (review workflow, CLAUDE.md)
if [ -f results/PROVENANCE.json ] && [ -d reports ]; then
  newrep=$(find reports -type f \( -name '*.qmd' -o -name '*.Rmd' -o -name '*.ipynb' \) -newer results/PROVENANCE.json 2>/dev/null | head -n 3)
  commit=$(python3 -c "import json;print((json.load(open('results/PROVENANCE.json')).get('git') or {}).get('commit') or '')" 2>/dev/null)
  if [ -n "$newrep" ] && [ -n "$commit" ] && ! grep -lsq "^Commit: ${commit:0:10}" reviews/*-stats-reviewer.md 2>/dev/null; then
    issues+="- reports were written from results at ${commit:0:10} ($(echo $newrep)) but there is no stats-reviewer review for that commit. Run the stats-reviewer agent (blinded: give it only the project path, commit and report) before presenting these results as findings.\n"
  fi
fi

# 3) Unpinned databases
if [ -f config/databases.yaml ] && grep -q 'FILL_ME' config/databases.yaml; then
  if [ -d results ] && [ -n "$(find results -type f ! -name '.gitkeep' 2>/dev/null | head -n1)" ]; then
    issues+="- config/databases.yaml still has FILL_ME entries but results exist. Ask the user for the exact versions/checksums.\n"
  fi
fi

# 4) Scripts/config changed but uncommitted while results were regenerated
if git rev-parse --is-inside-work-tree >/dev/null 2>&1 && [ -f results/PROVENANCE.json ]; then
  if grep -q '"dirty": true' results/PROVENANCE.json 2>/dev/null; then
    issues+="- results/PROVENANCE.json was written from a dirty working tree. Tell the user which files to commit so results map to a commit (do not commit for them unless asked).\n"
  fi
fi

if [ -n "$issues" ]; then
  printf "Reproducibility check (~/.claude/hooks/provenance_check.sh) found:\n%b\nFix these, or tell the user explicitly why they don't apply.\n" "$issues" >&2
  exit 2
fi
exit 0
