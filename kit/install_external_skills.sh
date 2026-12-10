#!/usr/bin/env bash
# Install a curated, commit-pinned subset of community skills (default: ~/.claude/skills/, all projects).
#   bioSkills (GPTomics, MIT, archived)             https://github.com/GPTomics/bioSkills
#   scientific-agent-skills (K-Dense-AI, MIT)       https://github.com/K-Dense-AI/scientific-agent-skills
#
# Usage:  bash install_external_skills.sh [--with-optional] [--dry-run] [--dest DIR]
#         --dest .claude/skills   installs into one project instead
# Writes <dest>/EXTERNAL_SKILLS.lock (repo, commit, skill, sha256 of SKILL.md).
# Re-running is idempotent. To update, change the pinned commits below deliberately and re-run.
#
# The lab SOP skills (amplicon-16s, shotgun-metagenomics, untargeted-metabolomics, micom-agora2)
# set thresholds; these external skills are API/how-to references (CLAUDE.md states precedence).
set -euo pipefail

BIOSKILLS_REPO="https://github.com/GPTomics/bioSkills.git"
BIOSKILLS_COMMIT="d91ed3d563019e649dc854c56ccd62551359488a"
KDENSE_REPO="https://github.com/K-Dense-AI/scientific-agent-skills.git"
KDENSE_COMMIT="06ce43d059369d7e1d7c3dad9f9df57c120f9368"

BIOSKILLS_CORE=(
  microbiome/amplicon-processing
  microbiome/diversity-analysis
  microbiome/differential-abundance
  metagenomics/contamination-controls
  metagenomics/metaphlan-profiling
  metagenomics/functional-profiling
  metagenomics/abundance-estimation
  metabolomics/normalization-qc
  metabolomics/metabolite-annotation
  metabolomics/statistical-analysis
  systems-biology/community-metabolic-modeling
  systems-biology/model-curation
  workflow-management/snakemake-workflows
  experimental-design/batch-design
  experimental-design/multiple-testing
  multi-omics-integration/mixomics-analysis
)
BIOSKILLS_OPTIONAL=(
  metabolomics/xcms-preprocessing      # if you use XCMS
  metabolomics/msdial-preprocessing    # if you use MS-DIAL
  workflow-management/nf-core-pipelines
  metagenomics/strain-tracking
  multi-omics-integration/integration-design
)
KDENSE_CORE=(
  skills/scikit-bio
  skills/cobrapy
  skills/matchms
  skills/scientific-critical-thinking
)
KDENSE_OPTIONAL=(
  skills/qiime2-amplicon               # if you run QIIME 2 rather than DADA2-in-R
  skills/datalad                       # data versioning / provenance with git-annex
  skills/peer-review                   # manuscript-level review drafts
)

WITH_OPTIONAL=0; DRY=0; DEST="$HOME/.claude/skills"
while [ $# -gt 0 ]; do
  case $1 in
    --with-optional) WITH_OPTIONAL=1;;
    --dry-run) DRY=1;;
    --dest) DEST="$2"; shift;;
    *) echo "unknown arg $1"; exit 1;;
  esac
  shift
done
mkdir -p "$DEST"; DEST="$(cd "$DEST" && pwd)"
LOCK="$DEST/EXTERNAL_SKILLS.lock"
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT

fetch() { # repo commit dir
  git init -q "$3"
  git -C "$3" remote add origin "$1"
  git -C "$3" fetch -q --depth 1 origin "$2"
  git -C "$3" checkout -q FETCH_HEAD
  [ "$(git -C "$3" rev-parse HEAD)" = "$2" ] || { echo "commit mismatch for $1" >&2; exit 1; }
}

install_set() { # repo_label repo_dir commit paths...
  local label=$1 dir=$2 commit=$3; shift 3
  for rel in "$@"; do
    local src="$dir/$rel"
    [ -f "$src/SKILL.md" ] || { echo "  ! missing $rel in $label@$commit, skipping" >&2; continue; }
    local name; name=$(grep -m1 '^name:' "$src/SKILL.md" | sed 's/^name:[[:space:]]*//; s/["'\'']//g')
    [ -n "$name" ] || name=$(basename "$rel")
    # Don't clobber lab SOP skills
    case "$name" in amplicon-16s|shotgun-metagenomics|untargeted-metabolomics|micom-agora2)
      echo "  ! $name collides with a lab SOP skill, skipping" >&2; continue;; esac
    echo "  + $label:$rel -> $DEST/$name"
    if [ "$DRY" -eq 0 ]; then
      rm -rf "${DEST:?}/$name"; mkdir -p "$DEST/$name"
      cp -R "$src/." "$DEST/$name/"
      rm -rf "$DEST/$name/examples" 2>/dev/null || true
      printf '%s\t%s\t%s\t%s\n' "$label" "$commit" "$name" "$(sha256sum "$DEST/$name/SKILL.md" | cut -d' ' -f1)" >> "$LOCK.tmp"
    fi
  done
}

echo "Fetching pinned commits..."
fetch "$BIOSKILLS_REPO" "$BIOSKILLS_COMMIT" "$TMP/bioskills"
fetch "$KDENSE_REPO" "$KDENSE_COMMIT" "$TMP/kdense"

B=("${BIOSKILLS_CORE[@]}"); K=("${KDENSE_CORE[@]}")
if [ "$WITH_OPTIONAL" -eq 1 ]; then B+=("${BIOSKILLS_OPTIONAL[@]}"); K+=("${KDENSE_OPTIONAL[@]}"); fi

mkdir -p "$DEST"; : > "$LOCK.tmp"
install_set bioSkills "$TMP/bioskills" "$BIOSKILLS_COMMIT" "${B[@]}"
install_set K-Dense  "$TMP/kdense"    "$KDENSE_COMMIT"    "${K[@]}"

if [ "$DRY" -eq 0 ]; then
  { printf '# source\tcommit\tskill\tsha256(SKILL.md)\n'; sort -u "$LOCK.tmp"; } > "$LOCK"
  rm -f "$LOCK.tmp"
  # Flag bundled scripts so you can read them before Claude runs them
  n=$(find "$DEST" -path '*/scripts/*' -type f \( -name '*.py' -o -name '*.sh' -o -name '*.R' \) | wc -l | tr -d ' ')
  echo "Installed into $DEST. Lock file: $DEST/EXTERNAL_SKILLS.lock"
  [ "$n" -gt 0 ] && echo "Note: $n bundled script(s) under $DEST/*/scripts/. Skim them before first use."
else
  rm -f "$LOCK.tmp"; echo "(dry run, nothing written)"
fi
