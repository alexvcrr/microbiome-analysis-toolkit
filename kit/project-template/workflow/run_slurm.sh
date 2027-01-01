#!/usr/bin/env bash
# Launch the pipeline on SLURM, from the project root:
#   bash workflow/run_slurm.sh --check            pre-flight checks only, in the interactive shell (fast)
#   sbatch workflow/run_slurm.sh [nextflow args]  real run: pre-flight checks, pipeline, PROVENANCE.json
#   sbatch workflow/run_slurm.sh --determinism    re-run determinism.steps without -resume, compare with results/
#   --allow-dirty                                 launch from uncommitted code (results are marked dirty and
#                                                 cannot be released; for debugging only)
# This job is only the Nextflow head process; every task is its own SLURM job (conf/slurm.config).
# Fill in FILL_ME (ask; never guess). --time must outlast the pipeline and fit the partition's MaxTime.
#SBATCH --job-name=nf-head
#SBATCH --account=FILL_ME
#SBATCH --partition=FILL_ME
#SBATCH --time=3-00:00:00
#SBATCH --cpus-per-task=2
#SBATCH --mem=8G
#SBATCH --output=logs/nextflow/head_%j.log
set -euo pipefail

cd "${SLURM_SUBMIT_DIR:-$PWD}"
[ -f config/config.yaml ] && [ -f workflow/main.nf ] || { echo "Run from the project root (config/config.yaml + workflow/main.nf)." >&2; exit 1; }

MODE=run; ALLOW_DIRTY=0; NF_ARGS=()
for a in "$@"; do
  case "$a" in
    --check) MODE=check ;;
    --determinism) MODE=determinism ;;
    --allow-dirty) ALLOW_DIRTY=1 ;;
    *) NF_ARGS+=("$a") ;;
  esac
done

fail() { echo "PRE-FLIGHT FAILED: $*" >&2; exit 1; }
echo "== pre-flight checks ($MODE) =="

# 1. Results must map to a commit.
git rev-parse --is-inside-work-tree >/dev/null 2>&1 || fail "not a git repository (git init + commit first)"
dirty=$(git status --porcelain --untracked-files=no)
untracked=$(git ls-files --others --exclude-standard -- workflow scripts config docs tests | grep -v '^tests/output/' || true)
if [ -n "$dirty$untracked" ]; then
  if [ "$ALLOW_DIRTY" = 1 ]; then
    echo "WARNING: launching from uncommitted code (--allow-dirty); these results cannot be released."
  else
    fail "uncommitted or untracked code/config:
$dirty
$untracked
Commit first (or pass --allow-dirty for a debugging run)."
  fi
fi
LAUNCH_COMMIT=$(git rev-parse HEAD)   # provenance records this, not HEAD when the run ends (commits may follow)
echo "ok   git: ${LAUNCH_COMMIT:0:7}"

# 2. Pre-registered analysis plan, approved by the plan-reviewer agent.
python3 scripts/plan_hash.py --check || fail "docs/analysis_plan.md is not ready (see above)"
python3 scripts/plan_hash.py --require-approval || fail "run the plan-reviewer agent on docs/analysis_plan.md (and data/meta/samples.tsv)"
echo "ok   analysis plan approved"

# 3. Infrastructure placeholders.
if [ "$MODE" != check ] || [ -n "${SLURM_JOB_ID:-}" ]; then
  grep -q FILL_ME workflow/conf/slurm.config && fail "FILL_ME in workflow/conf/slurm.config (account/partition)"
fi
# Conda envs: every process in a registered EXISTING env (workflow/lib/Env.groovy ENVS); nothing gets built.
if python3 scripts/project_envs.py check; then
  echo "ok   conda envs (existing, registered)"
elif [ "$MODE" = check ] && [ -z "${SLURM_JOB_ID:-}" ]; then
  echo "WARN conda envs not ready (see above; needed for real runs)"
else
  fail "conda envs: fix the errors above. Use existing envs only; ask the user before choosing, updating or creating one"
fi
export NXF_WORK="${NXF_WORK:-FILL_ME}"
case "$NXF_WORK" in *FILL_ME*) [ "$MODE" = check ] && echo "WARN NXF_WORK not set (needed for real runs)" || fail "set NXF_WORK (scratch path) in workflow/run_slurm.sh or the environment";; esac

# 4. Code tests: script unit tests, then the whole pipeline on stub inputs.
NXF_MODULE="${NXF_MODULE:-nextflow/24.10.6}"   # keep in step with manifest.nextflowVersion
if ! command -v nextflow >/dev/null 2>&1; then
  type module >/dev/null 2>&1 || source /etc/profile >/dev/null 2>&1 || true   # batch shells may lack the module function
  module load "${NXF_MODULE:-nextflow/24.10.6}"
fi
# Rule 19: this used to fall through to a WARN when the imports failed, which silently skipped
# EVERY pre-flight unit test and launched anyway -- the gate disabling itself in the one condition
# it exists to catch, so a launch whose tests were skipped could not be told from one whose tests
# passed. python3 here is normally the conda base env, where all three are present; if they are
# not, this machine cannot validate a launch and the launch must stop.
python3 -c "import pandas, scipy, pytest" 2>/dev/null \
  || fail "python3 cannot import pandas, scipy and pytest, so the pre-flight unit tests cannot run.
         This is not a reason to launch unchecked (rule 19). Fix the interpreter, or run the suite
         by hand and say so in the run record."
python3 -m pytest -q -p no:cacheprovider tests/test_pipeline_scripts.py || fail "script unit tests failed"
# Static wiring checks, well under a second: every declared output has a writer in the real script (not only
# in its stub), and every required=True argument is passed by the process. A stub run cannot catch either,
# because a stub never executes the script; both defects otherwise surface only on the first real task.
python3 -m pytest -q -p no:cacheprovider tests/test_process_outputs.py tests/test_process_args.py \
  || fail "process wiring checks failed (declared outputs / required arguments): see above"
# Identifiers in config (validation.config_ids) must exist in the pinned database they name: an id found in no
# model makes every comparison on it return nothing, and only a real run would otherwise show it.
python3 scripts/check_config_ids.py --quiet || fail "a configured identifier is missing from its pinned database"
# Capture the newest trace from a REAL run before the stub test writes one of its own: a stub run
# emits token outputs, so its staging says nothing about whether a notebook's inputs are wired.
last_real_trace=$(ls -t logs/nextflow/trace_*.tsv 2>/dev/null | head -n 1)

bash tests/run_stub_test.sh || fail "stub test failed"

# Inputs a notebook asks for by name but that nothing stages to it: the pipeline would run until it
# reaches that notebook and then die there. A warning, not a gate -- an input wired since the last
# run is reported until that run happens (see scripts/check_staged_inputs.py).
if [ -f scripts/check_staged_inputs.py ] && [ -n "$last_real_trace" ]; then
  python3 scripts/check_staged_inputs.py --trace "$last_real_trace" --quiet || {
    echo "WARN notebook inputs above were not staged in the last real run ($last_real_trace)."
    echo "WARN If you wired them since, ignore this; otherwise the run will fail when it reaches them."
  }
fi
echo "== pre-flight passed =="
[ "$MODE" = check ] && exit 0

export NXF_ANSI_LOG=false
export NXF_OPTS="${NXF_OPTS:--Xms1g -Xmx6g}"   # head-job JVM must fit in --mem above
export PYTHONHASHSEED=0

# Nextflow activates the registered existing envs with conda; batch shells may not have run conda's shell setup
if ! command -v conda >/dev/null 2>&1; then
  for c in "${CONDA_EXE:+$(dirname "$(dirname "$CONDA_EXE")")}" "$HOME/miniforge3" "$HOME/miniconda3" "$HOME/anaconda3"; do
    [ -n "$c" ] && [ -f "$c/etc/profile.d/conda.sh" ] && { source "$c/etc/profile.d/conda.sh"; break; }
  done
fi
command -v conda >/dev/null 2>&1 || fail "conda not found on PATH (needed to activate process envs)"

if [ "$MODE" = determinism ]; then
  head=$(git rev-parse HEAD)
  prov=$(python3 -c "import json;print(json.load(open('results/PROVENANCE.json'))['git']['commit'])" 2>/dev/null || true)
  # results must come from HEAD's code: same commit, or later commits that change no code (docs, reviews, reports)
  [ -n "$prov" ] && python3 scripts/write_provenance.py --code-diff "$prov" "$head" >/dev/null \
    || fail "results/PROVENANCE.json ($prov) is not from HEAD's code; run the pipeline at this commit first"
  ts=$(date +%Y%m%d-%H%M%S); D="logs/determinism/$ts"; mkdir -p "$D"
  read -r steps outputs < <(python3 -c "import yaml,json;d=yaml.safe_load(open('config/config.yaml'))['determinism'];print(json.dumps(d['steps']).replace(' ',''), ' '.join(d['outputs']))")
  python3 scripts/make_params.py config/config.yaml "$D/params.yaml" "outdir=$D/results" "logdir=$D/logs" "steps=$steps"
  nextflow run workflow/main.nf -profile slurm -params-file "$D/params.yaml" "${NF_ARGS[@]}"   # no -resume: recompute
  # shellcheck disable=SC2086
  python3 scripts/compare_outputs.py results "$D/results" "reviews/determinism-$(date +%F)-${head:0:10}.tsv" $outputs
  exit $?
fi

# -resume picks the session of the newest run in .nextflow/history. tests/run_stub_test.sh keeps its stub run out of
# that history, so this is the last real run. NXF_RESUME_ID=<session id> resumes a given session instead (e.g. one
# whose newest history entry is a stub run from before that fix).
RESUME=(-resume); [ -n "${NXF_RESUME_ID:-}" ] && RESUME=(-resume "$NXF_RESUME_ID")
nextflow run workflow/main.nf \
  -profile slurm \
  -params-file config/config.yaml \
  "${RESUME[@]}" \
  "${NF_ARGS[@]}"

# Provenance for every successful run (CLAUDE.md rule 6).
python3 scripts/write_provenance.py --launch-commit "$LAUNCH_COMMIT"
