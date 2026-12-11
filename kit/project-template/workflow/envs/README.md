# Environments

Every process runs in an **existing** conda env. Nextflow never builds one, and there are no per-process
`.yml` files: don't add any here. The envs a project uses, and what each is used for, are registered in
one place: `ENVS` in `workflow/lib/Env.groovy`, mirrored in the "Environments" table of CLAUDE.md.

## Choosing the envs (project setup, and before adding any new analysis)
1. List what the analyses need: Python/conda packages, R packages, command-line tools.
2. Survey what already exists:
   `python3 scripts/project_envs.py survey --from-scripts --needs micom cobra --r dada2 decontam`
3. Propose to the user, explicitly: which env runs which analysis, and why. Prefer **one** env for the whole
   project; use a second only where the first truly can't run a step (e.g. QIIME 2, an R-only tool).
4. Once agreed, register each env: `key: [env: '<name or path>', used_for: '<analyses / processes>']`, and
   fill the CLAUDE.md table (`python3 scripts/project_envs.py check --markdown` prints it).

## Using them
- Local processes: `conda Env.project()`, or `conda Env.of('<key>')` for a registered non-default env.
- nf-core modules ship `conda "${moduleDir}/environment.yml"`, which would build an env. Point each of
  their processes at a registered env in `workflow/conf/envs.config` (`withName`), which takes precedence.
- `python3 scripts/project_envs.py check` (run by `run_slurm.sh` before every launch) fails on an unset or
  missing env, an unregistered env, or any process whose env would be built.

## Changing an env, or creating one: ask first
If no existing env has what an analysis needs, **stop and tell the user**: what is missing, which env it
would go in (or why a new env is needed), and the exact command. Do not install, update or create anything
until they agree. Installing into the shared envs changes them for every project, and a new env is a last
resort. Record the decision with its date in CLAUDE.md "Project-specific decisions".

Provenance: `scripts/write_provenance.py` saves `conda list --explicit` and `pip freeze` for each registered
env to `results/envs/` and hashes them in `PROVENANCE.json`. Because the envs are shared and long-lived,
the repro audit compares these exports with the env as it is now.
