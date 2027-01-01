# microbiome-analysis-toolkit

[![ci](https://github.com/alexvcrr/microbiome-analysis-toolkit/actions/workflows/ci.yml/badge.svg)](https://github.com/alexvcrr/microbiome-analysis-toolkit/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

Guardrails, review architecture and a reproducible Nextflow project template for microbiome
(16S, shotgun), untargeted metabolomics and community metabolic modelling (MICOM/AGORA2)
analyses run with an AI coding assistant ([Claude Code](https://claude.com/claude-code)) on a
SLURM cluster.

The aim is to make the assistant's analyses **reproducible and statistically defensible by
construction**: rules state what good practice is, hooks enforce the parts a machine can check,
the pipeline makes QC executable, and independent reviewer agents check the science before
anything is shared.

## What it enforces

| Concern | Rule | How it is enforced |
|---|---|---|
| Raw data integrity | `data/raw/` is read-only; checksums verified every run | permissions + `guard_bash.sh` (deletes in `data/raw/` always blocked; other deletes need the user's approval); `VALIDATE_SAMPLES` checks `raw_manifest.sha256` |
| Environment sprawl | Processes run in existing conda envs, chosen up front with the user and registered with what each is used for; nothing is built per process; env updates or new envs need the user's approval | `ENVS` registry in `workflow/lib/Env.groovy`; `scripts/project_envs.py survey` (which existing env has what) and `check` (run by the launcher and lint hook); nf-core modules redirected via `conf/envs.config`; installs raise a permission prompt |
| Metadata errors & confounding | Sample IDs, subject IDs and the design are validated before any compute | `VALIDATE_SAMPLES`: unique/well-formed IDs, files ↔ rows, subject ID vs label cross-check, Cramér's V between variables of interest and nuisance factors → `design_report.md` |
| Forking paths | Analysis plan written and approved before results exist; changes logged as dated deviations | `docs/analysis_plan.md` hash checked by the launcher; `plan-reviewer` agent; lint hook flags plan and config changes |
| Silent sample filtering | Samples are dropped only by declared QC gates | `QC_GATES` (thresholds in config) → `gates.tsv`, `dropped_samples.tsv` |
| Methods that don't work | Stats scripts must recover a planted effect and stay quiet under the null | `tests/test_known_answer.py` + Dirichlet-multinomial simulator; mock/blank scoring (`MOCK_SCORE`) |
| Hand-rolled statistics | Use maintained implementations (vegan, skbio, ALDEx2, ANCOM-BC2, lme4, …) | rule 11 in `CLAUDE.md`; lint heuristics for DIY PCoA/permutation tests/FDR; `stats-reviewer` |
| Reproducibility | Every result maps to a clean commit, pinned envs and databases, and is deterministic | launcher refuses dirty trees; explicit export (`conda list --explicit` + `pip freeze`) of every registered env in `results/envs/`; `--determinism` re-run; `PROVENANCE.json` |
| Reporting | Numbers in prose come from code; effect sizes with CIs; citations retrieved with a DOI | lint checks on `.qmd`/`.Rmd`, config and plan; `stats-reviewer` |
| Release | Nothing is shared until reviews and checks pass | `scripts/check_release.py` reads review verdicts, provenance, determinism and QC |

## Review architecture

```
plan ──► plan-reviewer ──► pipeline run (SLURM) ──► stats-reviewer (blinded) ─┐
                                                    replicator ────────────────┼──► repro-auditor ──► determinism ──► check_release.py ──► share
                                                                               ┘
```

- **plan-reviewer**: design, unit of replication, confounding and method fit, before compute.
- **stats-reviewer**: an independent biostatistician. It is blinded: it reads plan → QC → config → code → results, and the report's prose last.
- **replicator**: re-derives the headline results with different implementations and alternative reasonable choices, and classifies each as robust, fragile or not replicated.
- **repro-auditor**: can someone else regenerate these results from raw data, config, recorded envs and pinned databases at this commit?

Each reviewer writes `reviews/YYYY-MM-DD-<agent>.md` with a `Verdict:` and `Commit:` line, which the release gate reads.

## Repository layout

```
claude/                    user-level assistant configuration (installed to ~/.claude)
  CLAUDE.md                lab-wide rules (18 numbered rules + review workflow)
docs/testing-the-kit.md    how the kit's own installer/template/hooks are tested, and what is not yet
  settings.json            permissions (deny edits to raw data/results, ask before sbatch/push) and hook wiring
  hooks/                   guard_bash.sh (blocks unsafe/out-of-workflow commands), lint.sh + lint_science.py,
                           provenance_check.sh (Stop hook), env_report.sh (session start)
  agents/                  plan-reviewer, stats-reviewer, replicator, repro-auditor
  skills/                  SOPs with QC thresholds: amplicon-16s, shotgun-metagenomics,
                           untargeted-metabolomics, micom-agora2
  lessons.md               template for the errors-found log
kit/
  new-project.sh           scaffolds an analysis project (installed as `claude-new-project`)
  install_external_skills.sh   commit-pinned community skills (reference only; SOPs take precedence)
  project-template/
    workflow/              Nextflow DSL2: main.nf, modules/local/*.nf, conf/{base,slurm,envs}.config,
                           lib/Env.groovy (registry of existing conda envs), run_slurm.sh (pre-flight + launch)
    scripts/               validate_samples.py, qc_gates.py, score_mock.py, check_release.py,
                           plan_hash.py, write_provenance.py, project_envs.py, compare_outputs.py, ...
    tests/                 unit tests, known-answer harness, pipeline stub test
    config/                config.yaml (every parameter, with justification), databases.yaml (each database pinned as the plan introduces it: version + sha256)
    docs/analysis_plan.md  pre-registration template
```

## Using it

```bash
./install.sh                      # copies claude/ to ~/.claude and kit/ to ~/.local/share (backs up anything it replaces)
                                  # CLAUDE.md is spliced, not replaced: only the microbiome-kit block
                                  # changes, so your own notes outside it survive the install
claude-new-project ~/projects/my-study
cd ~/projects/my-study
# fill FILL_ME (SLURM account/partition, scratch); write and commit docs/analysis_plan.md,
# pinning each database it introduces (config/databases.yaml + validation.required_databases)
# ask the assistant to run the plan-reviewer agent, then:
bash workflow/run_slurm.sh --check   # pre-flight: clean commit, approved plan, unit tests, stub run
sbatch workflow/run_slurm.sh
```

Requirements: Nextflow ≥ 24.10, conda with the envs your analyses need already created (envs are found under
`$CONDA_ENVS_ROOT`, else the `envs/` dir of `$CONDA_EXE`'s conda), SLURM, Python ≥ 3.8 with pandas, scipy,
pyyaml and pytest for the tests. The floor is 3.8 because MICOM pins the lab's MICOM env to it, and the
kit's scripts and tests must run in the env that runs them (`test_python38_floor` checks this).

## Testing

```bash
cd kit/project-template
python -m pytest tests/ -q          # unit tests for validation, QC gates, controls, plan hashing, provenance helpers
bash tests/run_stub_test.sh         # whole pipeline with stub processes on fake inputs
```

CI runs both on every push (`.github/workflows/ci.yml`).

`tests/test_process_outputs.py` and `tests/test_process_args.py` are static wiring checks that the launcher
also runs before every real launch: each declared output must have a writer in the real script (a stub
never executes the script, so a stub run cannot tell), and each `required=True` argument of a Python
script must be passed by the process that calls it. A declared output the scan cannot resolve (a file
name assembled in a loop, a library that fills a directory) is listed with a reason in the project's
`tests/process_output_exceptions.tsv`; the format is in the test's header.

`scripts/check_config_ids.py`, also in the launcher's pre-flight, checks that identifiers named in config
(MICOM reaction or metabolite ids, medium ids, taxon names) exist in the pinned database they refer to,
and prints how many members carry each. Rules go in `validation.config_ids`; the format is in the
script's header.

## Status

The template's validation, QC, release and provenance logic is unit-tested, and the pipeline passes
stub and local runs. The DADA2 and MICOM processes are example patterns: the DADA2 script itself is
project-specific and not included. Thresholds marked "kit default" in `config.yaml` (Cramér's V,
maximum drop fraction) are starting points, to be set per lab.

Developed with [Claude Code](https://claude.com/claude-code).
