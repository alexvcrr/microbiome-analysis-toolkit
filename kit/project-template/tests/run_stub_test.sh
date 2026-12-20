#!/usr/bin/env bash
# Plumbing test: run the whole pipeline with stub blocks on fake inputs, writing only to tests/output/stub.
# Checks that channels, includes, params and publishDirs wire up. It does not test the science; the
# pytest suites (tests/test_*.py) and known-answer tests do that. run_slurm.sh runs this before every launch.
set -euo pipefail
cd "$(dirname "$0")/.."
[ -f config/config.yaml ] && [ -f workflow/main.nf ] || { echo "run from a kit project" >&2; exit 1; }
if ! command -v nextflow >/dev/null 2>&1; then
  type module >/dev/null 2>&1 || source /etc/profile >/dev/null 2>&1 || true   # batch shells may lack the module function
  module load "${NXF_MODULE:-nextflow/24.10.6}"
fi

T=tests/output/stub
mkdir -p "$T/fixtures/reads"
printf 'sample_id\trun\tbatch\tgroup\nSTUB1\tR1\tb1\tA\nSTUB2\tR1\tb2\tB\n' > "$T/fixtures/samples.tsv"
for s in STUB1 STUB2; do for r in 1 2; do : > "$T/fixtures/reads/${s}_R${r}.fastq.gz"; done; done
for f in abundance.tsv manifest.csv taxa.tsv mock_expected.tsv; do : > "$T/fixtures/$f"; done

python3 scripts/make_params.py config/config.yaml "$T/params.yaml" \
  "outdir=$T/results" "logdir=$T/logs" "samples=$T/fixtures/samples.tsv" \
  "amplicon.reads_dir=$T/fixtures/reads" "micom.abundance=$T/fixtures/abundance.tsv" \
  "micom.agora2_manifest=$T/fixtures/manifest.csv" "controls.taxon_table=$T/fixtures/taxa.tsv" \
  "controls.expected_mock=$T/fixtures/mock_expected.tsv" 'steps=["amplicon","micom","controls"]'

# Keep the stub run out of .nextflow/history: the real launch's -resume takes the newest session there, and a stub
# session has no cached real tasks, so the next real run would recompute everything.
H=.nextflow/history; HB="$T/history.bak"
if [ -f "$H" ]; then cp -p "$H" "$HB"; trap 'cp -p "$HB" "$H"' EXIT; else trap 'rm -f "$H"' EXIT; fi

NXF_STUB_NO_ENV=1 NXF_ANSI_LOG=false nextflow -q run workflow/main.nf -params-file "$T/params.yaml" -profile test -stub-run \
  --outdir "$T/results" --logdir "$T/logs"

for f in qc/samples.validated.tsv qc/gates.tsv qc/passing_samples.tsv amplicon/read_tracking.tsv micom/coverage_report.tsv qc/controls_report.tsv; do
  [ -e "$T/results/$f" ] || { echo "STUB TEST FAILED: $T/results/$f not published" >&2; exit 1; }
done
echo "STUB TEST PASSED ($T/results)"
