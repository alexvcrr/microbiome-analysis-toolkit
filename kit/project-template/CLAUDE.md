# Project: <PROJECT NAME>

<!-- Project-specific context only. Lab-wide rules, layout, and enforcement come from ~/.claude/.
     Keep this short. -->

## Study
- Question: <one line>
- Cohort / samples: <n, sample types, timepoints, design (cross-sectional / longitudinal / intervention)>
- Key covariates to always consider: <e.g. age, BMI, antibiotics in last 3 months, batch/run>
- Owner: <name>. Collaborators who will read the results: <...>

## Data in this project
- 16S: <region, primers, platform, runs>   (delete lines that don't apply)
- Shotgun: <platform, read length, depth target, host>
- Metabolomics: <LC-MS mode(s), column, platform, number of batches, software: MZmine | XCMS | MS-DIAL>
- MICOM: <rank, AGORA2 DB file, diet medium>

## Compute
- SLURM account: <...>, partition: <...> (also in workflow/conf/slurm.config and workflow/run_slurm.sh); scratch for NXF_WORK: <...>
- MICOM solver: <gurobi | cplex | osqp | highs> <version>, license: <path or n/a>

## Environments (existing conda envs only; agreed with the owner)
Chosen at setup from `python3 scripts/project_envs.py survey ...`; registered in `ENVS` in
workflow/lib/Env.groovy. Regenerate this table with `python3 scripts/project_envs.py check --markdown`.
Updating an env or creating a new one: ask the owner first.

| Env key | Conda env | Used for | Processes |
|---|---|---|---|
| project | `<name>` | <all analyses unless listed below> | <...> |

## Project-specific decisions (append as you go, with date and reason)
- <YYYY-MM-DD>: <decision>, because <reason / citation>
