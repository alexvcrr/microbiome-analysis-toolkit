# Analysis plan: <project name>

<!-- Write this BEFORE the first real pipeline run, commit it, and have the plan-reviewer agent approve it.
     Everything above "## Deviations" is the pre-registered plan: its hash (scripts/plan_hash.py) is what
     the plan review approves and what run_slurm.sh checks. Do not edit it after results exist; record
     changes under Deviations instead. Replace every <placeholder>; the launcher refuses plans that still
     contain them. Write "none" or "n/a" where something does not apply. -->

## Question and hypotheses
- Primary question: <one sentence>
- H1 (primary): <directional hypothesis, e.g. "treatment increases the relative abundance of butyrate producers vs control">
- Secondary hypotheses: <list, or none>

## Design
- Unit of replication: <animal / cage / participant>; how treatment was assigned: <per cage / per individual / randomised?>
- Samples: <n per group, timepoints>; repeated measures: <subject column, or none>
- Known nuisance factors: <batch, run, cage, extraction plate, sex if not of interest> and how they are handled: <covariate / random effect / strata>
- Expected confounding (check against design_report.md): <e.g. "sequencing batch partly aligned with sex">

## Primary outcomes and analyses
| Outcome | Data / transform | Method (package::function) | Model terms / strata | Multiple testing |
|---|---|---|---|---|
| <alpha diversity: Shannon> | <rarefied, iterations from config> | <lme4::lmer> | <group + batch + (1 \| cage)> | <none: single test> |
| <beta diversity> | <Aitchison on CLR> | <vegan::adonis2 + betadisper> | <group + batch, strata = cage> | <n/a> |
| <differential abundance> | <genus, prevalence filter from config> | <ALDEx2 + ANCOM-BC2 consensus> | <group + batch> | <BH within method, q < 0.05> |

## Databases
Every reference database the analysis uses, added here as the plan introduces it. Each one is pinned in
`config/databases.yaml` (version, path, sha256) and declared in `validation.required_databases` in the
same change; `python3 scripts/db_pins.py` must report no FAIL.

| Key (databases.yaml) | Database and version | Used for (step / outcome) |
|---|---|---|
| <agora2_micom> | <AGORA2 MICOM DB, agora201_refseq216_species_1> | <MICOM build, H3 predicted SCFA> |

## Filtering and QC decided in advance
- Sample-level gates: those in config.yaml `qc.gates` (<list any project-specific additions>)
- Feature filtering: <prevalence / abundance thresholds from config>
- Outlier policy: <none removed unless a QC gate fails / pre-specified rule>

## Effect sizes and what counts as a finding
- Report for every test: <effect size + 95% CI, e.g. CLR difference, R², fold change>
- Smallest effect of interest: <if known; else "not specified">

## Sensitivity analyses (planned)
- <e.g. without rarefaction; prevalence filter 5% vs 10%; cage-mean analysis instead of mixed model>

## Exploratory analyses
Anything not listed above is exploratory and must be labelled as exploratory in reports.

## Deviations
<!-- Append one dated entry per change after the plan was committed. Never delete entries.
     - YYYY-MM-DD: what changed (config key / method), why, and whether results had been seen. -->
