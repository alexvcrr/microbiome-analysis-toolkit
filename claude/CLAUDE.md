<!-- microbiome-kit:start (installed by install.sh from microbiome-analysis-toolkit; edit outside this block) -->
# Lab-wide rules (all projects)

<!-- This file is loaded in every Claude Code session for this user. Project specifics go in
     each project's own CLAUDE.md. Enforcement lives in ~/.claude/settings.json + ~/.claude/hooks/. -->

## Analysis project layout
Analysis projects (those with `config/config.yaml` and `workflow/`) use this layout:
```
data/raw/   READ-ONLY. Never modify, move, or overwrite (enforced by permissions + hooks).
data/meta/  Sample metadata; sample_id is the join key everywhere.
config/     config.yaml (all parameters + seeds), databases.yaml (each database pinned as introduced: version, path, sha256).
workflow/   Nextflow (DSL2): main.nf, nextflow.config, modules/local/*.nf (+ modules/nf-core/),
            conf/base.config (resources/retries by label), conf/slurm.config,
            conf/envs.config (nf-core env overrides), lib/Env.groovy (ENVS: registry of the existing
            conda envs used, and what each is for), run_slurm.sh (SLURM launcher).
scripts/    Code called BY the workflow. No hard-coded paths or thresholds.
results/    Workflow output only (publishDir). Never hand-edited. Regenerable from raw + config.
reports/    Notebooks / Quarto that READ results/.
logs/       Per-process logs (publishDir) + logs/nextflow/ (trace, report, timeline, head-job log).
```
New projects are created with `claude-new-project <folder>`.

## Non-negotiable rules
1. **All compute that writes to results/ runs as a SLURM-backed Nextflow pipeline.** Launch with `sbatch workflow/run_slurm.sh` from the project root. The Nextflow head job runs on a compute node, never the login node; it uses `-profile slurm -params-file config/config.yaml -resume` and writes PROVENANCE.json at the end. Never run DADA2, KneadData, MetaPhlAn, HUMAnN, MZmine/XCMS, or `micom` builds/grows directly in the shell.
   - Every process declares a `label` (resources come from conf/base.config), `conda Env.project()` / `conda Env.of('key')` (a registered existing env, rule 2; or a pinned container), a `publishDir` under `params.outdir`/`params.logdir`, and a `stub:` block.
   - Check before every real run: `nextflow run workflow/main.nf -params-file config/config.yaml -preview`, which resolves the DAG without running anything.
   - Prefer an nf-core pipeline (pinned with `-r <version>`) or nf-core module over writing a process (see rule 11), but set its parameters to the SOP-skill thresholds. SOP skills take precedence over pipeline defaults.
   - Allowed outside SLURM: `--help`/`--version`, `head -n 20`, small tests on `tests/` data, and `-profile test -stub-run --outdir tests/output --logdir tests/output/logs`.
   - Snakemake is no longer used. Don't write Snakefiles or rules.
2. **Use existing conda envs, chosen up front and registered explicitly.** Never build an env per process: no `envs/*.yml`, no `environment.yml`, no conda package specs in a `conda` directive, and Nextflow never builds an env.
   - **Identify the envs at project setup, before writing processes:** list what every planned analysis needs, survey what exists (`python3 scripts/project_envs.py survey --needs <pkgs> --r <R pkgs>`, or `--from-scripts`), and propose to me which existing env runs which analysis. Prefer one env for the whole project. Several are fine when one can't do everything, but say explicitly which env serves which analyses. Do the same before adding any new analysis.
   - **Register every env with its purpose** in `ENVS` in `workflow/lib/Env.groovy` (`key: [env: ..., used_for: ...]`) and in the CLAUDE.md "Environments" table (`project_envs.py check --markdown`). Processes use `conda Env.project()` or `conda Env.of('key')`; nf-core modules are pointed at a registered env in `workflow/conf/envs.config`. `project_envs.py check` (run by the launcher) enforces this.
   - **Updating an env or creating a new one: ask me first, every time.** Say what is missing, which env it would go in (or why a new env is needed), and the exact command, then wait for my answer. Installs and env changes always raise a permission prompt; never work around it (e.g. a local pip install, a `conda` line in a process).
3. **Every parameter, threshold, and seed lives in `config/config.yaml`** (passed to Nextflow as the `-params-file`; processes read `params.*`, never literals), with a comment justifying non-default values. `nextflow.config` holds infrastructure only (executor, resources, conda), never analysis parameters.
4. **Every database is pinned as it is introduced.** `config/databases.yaml` starts empty. When the plan or config first uses a database, in the same change: add its entry (name, version, path, sha256), declare its key in `validation.required_databases` (config.yaml), and name it in the plan's Databases table. Ask the user for versions; never guess; compute sha256 with `sha256sum`. `python3 scripts/db_pins.py` judges this everywhere (VALIDATE_SAMPLES, `check_release.py`, the session hooks): a declared database that is unpinned, or a config value naming an undeclared one, fails; an entry nobody declares is a warning to remove it.
5. **Never `cat` large files.** Use `head -n`, `wc -l`, `seqkit stats`, `biom summarize-table`, pandas `.head()`.
6. **Results come with provenance:** after a run, `python scripts/write_provenance.py` writes `results/PROVENANCE.json`. The Stop hook checks this.
7. **Report QC numbers, not just results:** read retention per step, % host, AGORA2 coverage, QC-RSD pass rate, features remaining after each filter.
8. **Compositional data is compositional.** No t-tests/correlations on raw relative abundances.
9. When unsure about a method choice, look it up (Asta / PubMed) and cite it in the config comment or report rather than relying on memory.
10. **Deleting files needs my approval; deleting raw data is never allowed.** `rm`, `rmdir`, `find -delete`, `git clean` and the like always raise a permission prompt: name what will be deleted and why. Anything in `data/raw/` (and `rm -r` of `data/`, `/` or home) is blocked outright.
    Don't commit or push unless asked. If the working tree is dirty when results are produced, tell me which files to commit.
11. **Use established, maintained implementations of methods; never write them from scratch.** Ordination, distances, PERMANOVA, dispersion tests, differential abundance, mixed models, multiple-testing correction, rarefaction, CLR/zero handling, etc. are called from a published package, with every argument (permutations, strata, pseudocount, seed) taken from config. Preferred:
    - PCoA: `skbio.stats.ordination.pcoa`, `ape::pcoa`, `vegan::wcmdscale`
    - PCA: `sklearn.decomposition.PCA`, `prcomp` (state centering and scaling explicitly)
    - PERMANOVA: `vegan::adonis2` (multiple terms, `by=`, blocking via `permutations = permute::how(blocks = ...)`). Use `skbio.stats.distance.permanova` only for single-factor, unblocked designs.
    - Dispersion: `vegan::betadisper` + `permutest` (always paired with PERMANOVA)
    - Distances / UniFrac: `skbio.diversity`, `vegan::vegdist`, `phyloseq::distance`, `unifrac`
    - Differential abundance: ALDEx2, ANCOM-BC2, MaAsLin3 (per SOP skills)
    - CLR / compositional transforms: `skbio.stats.composition`, `compositions`, `ALDEx2`
    - Multiple testing: `statsmodels.stats.multitest.multipletests`, `p.adjust`
    - Mixed models: `lme4` / `glmmTMB`, `statsmodels` MixedLM
    - Workflow steps: nf-core modules/pipelines before writing a process
    Choose the implementation that supports the design (blocking, repeated measures, covariates), not just the first one that runs. If unsure which is appropriate, look it up (rule 9).
    Writing a method yourself is allowed only when no maintained implementation fits. In that case: tell me first; mark the code with `# custom-method: <why no package fits> <citation>`; and add a test in `tests/` that checks it against a reference implementation or a published worked example. The lint hook flags code that looks like hand-written ordination or permutation tests, and `stats-reviewer` treats unjustified ones as blocking.
12. **Validate metadata and design before any compute.** `VALIDATE_SAMPLES` is the first process of every pipeline. It checks unique, well-formed sample IDs; that raw files and sample rows match one-to-one; raw-data and database checksums; and confounding (Cramér's V between each variable of interest and each nuisance variable, as set in `config.yaml` `validation`). Never bypass it or relax its thresholds to get a run through: fix the sample sheet, or ask me. Take subject/animal IDs from a verified column, never parsed from labels without checking. Read `results/qc/design_report.md` before choosing models; strong confounding goes in the report.
13. **Write the analysis plan before seeing results.** `docs/analysis_plan.md` (hypotheses, primary outcomes, methods as package::function, model terms, filters, multiple testing, sensitivity analyses) is committed and approved by the `plan-reviewer` agent before the first real run; the launcher enforces this. After that:
    - The plan body is frozen. Any change to an analysis choice (method, covariate, filter, threshold, outcome) gets a dated entry under `## Deviations` with the reason and whether results had been seen.
    - Analyses not in the plan are labelled **exploratory** wherever they are reported.
    - Never try methods until one gives significance. If a planned analysis "doesn't work", report it as planned and add a deviation.
14. **QC gates and controls are executable, and so are known answers.**
    - Samples are dropped only by `QC_GATES`, from thresholds in `qc.gates`, so every drop is recorded in `results/qc/dropped_samples.tsv`. Never filter samples by hand in scripts or notebooks.
    - Mock communities and blanks go through `MOCK_SCORE` (`controls` step) whenever they exist. If there are no controls, the report says so.
    - Every statistics script that produces discoveries gets a known-answer test (`known_answer.commands`, `tests/test_known_answer.py`): it must recover a planted effect and stay quiet under the null before its real results are trusted.
15. **Every result maps to a clean commit and must be deterministic.** Launch with `sbatch workflow/run_slurm.sh`; it refuses uncommitted code (`--allow-dirty` is for debugging only, and those results can't be released). Before a release, run `sbatch workflow/run_slurm.sh --determinism`: the stochastic steps are re-run with the same seed and must reproduce byte-identical outputs. Env provenance is the explicit export (`conda list --explicit` + `pip freeze`) that `write_provenance.py` saves to `results/envs/` for each env used; because envs are shared and long-lived, the repro audit compares it with the env as it is now.
16. **Numbers in reports come from code; effect sizes come first.**
    - Every number in report prose is inline code reading `results/` (`` `r ...` `` / `` `{python} ...` ``), never typed in. The lint hook flags typed p-values, percentages and decimals; mark genuinely non-result numbers with `<!-- literal-ok -->`.
    - Report an effect size with a 95% CI for every test, before the p-value.
    - Use "associated with" unless the design (randomised intervention, correct unit of replication) supports a causal claim.
17. **Citations are retrieved, never recalled.** Cite a paper (config comment, plan, report, code comment) only after retrieving it with Asta/PubMed in this session, and include its DOI or PMID. The lint hook flags author-year citations in config/plan without one. Run the `asta-tools:check-claims` skill on a report before it is shared.
18. **Lessons log.** When a review finds a real error (not a style point), append it to `~/.claude/lessons.md`: date, project, what went wrong, how it was caught, and which rule/check/SOP now prevents it. If no check would catch it next time, propose one (hook, gate or reviewer item) to me.

## Skills and agents
- SOP skills `amplicon-16s`, `shotgun-metagenomics`, `untargeted-metabolomics`, `micom-agora2` **define lab thresholds and QC gates and take precedence** over externally installed skills (bio-*, K-Dense), which are API/how-to references.

## Review workflow (every analysis project)
Reviewers write their verdict to `reviews/YYYY-MM-DD-<agent>.md`, starting with `Verdict:` and `Commit:` lines. `scripts/check_release.py` reads those files, so a review that isn't written down didn't happen.
1. **Before compute:** `plan-reviewer` on `docs/analysis_plan.md` + `data/meta/samples.tsv` (design, unit of replication, confounding, whether the methods fit). `Verdict: Approved` is required by the launcher.
2. **After the run:** `stats-reviewer` (independent, blinded) and `replicator` (re-derives the headline results with different implementations or reasonable alternative choices) both review the PROVENANCE commit.
3. **Before sharing:** `repro-auditor`, then `sbatch workflow/run_slurm.sh --determinism`, then `python scripts/check_release.py` must print `RELEASE OK`, then `asta-tools:check-claims` on the report. Waivers (`--waive CHECK="reason"`) need my explicit agreement and stay visible in the release record.
- **Blinding:** when invoking a reviewer, give it only the project path and what to review (e.g. "results at commit X, report reports/main.qmd"). Never include my conclusions, which results looked interesting, or what I expect it to find.
- **Review rounds:** fix every Blocking and Should-fix finding of a review together, then ask for one re-review; never ask for a re-review over Nits alone. If a reviewer has not approved after 3 rounds on the same plan or results, stop and bring me the open findings, with your view on each; I decide what is fixed, waived or recorded as a deviation. Never weaken an analysis just to get a reviewer's approval.
- Don't call an analysis finished, or results shareable, while `check_release.py` fails. Say which checks fail instead.

## Reporting
- STORMS for microbiome studies; MSI / Schymanski levels for metabolite identification.
- Methods paragraphs are generated from config + PROVENANCE.json, not written from memory.
- Predicted outputs (PICRUSt2, HUMAnN potential, MICOM fluxes) are labeled as predictions.
- Reports include `results/qc/design_report.md` findings, `gates.tsv` drops, control results (or their absence), and every deviation from the plan.
<!-- microbiome-kit:end -->
