---
name: micom-agora2
description: Lab SOP and QC gates for MICOM community metabolic modeling with AGORA2 (taxonomy-to-model matching, abundance cutoffs, diet/medium, tradeoff selection, growth simulation, solver, flux interpretation and statistics). Use whenever building or running MICOM models, choosing a medium or tradeoff, editing modeling workflow rules, or interpreting predicted growth rates and exchange fluxes. Overrides generic community-modeling skills.
---

# MICOM + AGORA2 SOP

Parameters live in `config/config.yaml` under `micom:`. Model database, medium and solver versions live in `config/databases.yaml`. Check the installed MICOM API with `help(micom.workflows.build)` etc. before writing code. Function signatures change between releases.

## 1. Inputs and the model database
- Use a **MICOM-formatted AGORA2 database** (from the MICOM databases Zenodo record) at a rank that matches your profile: species or genus. Pick the variant whose taxonomy matches your profiler: an NCBI/RefSeq-named DB for MetaPhlAn or SILVA-classified data; a GTDB-mapped DB if you classified with GTDB. Record the file name + sha256.
- Taxonomy table for `micom.workflows.build`: one row per taxon per sample with `sample_id`, `id`, the rank column(s) (`genus`/`species`), and `abundance` (relative or counts).
- Shotgun (MetaPhlAn) profiles are preferred over 16S for species-level models; 16S should be modeled at genus level.

## 2. QC gate: abundance coverage (do this FIRST and report it)
Run `python scripts/check_agora_coverage.py --abundance <table> --manifest <db manifest.csv> --rank genus --min-coverage <micom.min_coverage>`. It normalizes names (strips `g__`/`s__`, GTDB suffixes like `_A`, brackets, underscores) and reports per-sample fraction of abundance matched plus the top unmatched taxa.
- Default gate: median per-sample matched abundance ≥ 0.6 (genus) / ≥ 0.5 (species). Flag every sample below the gate. Models of a 30%-covered community are not interpretable.
- Fix name mismatches with an explicit, versioned synonym table (`config/taxon_synonyms.tsv`), never by silent fuzzy matching.

## 3. Build
- `build(taxonomy, model_db, out_folder, cutoff=micom.abundance_cutoff, threads=...)`. MICOM's default cutoff is 1e-4; many gut studies use 1e-3. Declare and justify. Record how many taxa per sample were dropped by the cutoff.
- Seeds and thread count fixed in config so reruns are identical.

## 4. Medium / diet
- Use a defined diet medium formatted for AGORA (e.g. the MICOM-provided Western or high-fiber diet media); record source and version. Gut diets are usually applied with a dilution factor for small-intestine absorption: record it.
- If many taxa cannot grow, complete the medium with the minimal set of additional imports (`complete_db_medium` / `complete_community_medium` in current MICOM). **Report every metabolite added** and its flux bound; the added list is part of the methods.
- Never use an unconstrained "all exchanges open" medium for results.

## 5. Tradeoff selection
- Run the `tradeoff` workflow over a grid (e.g. 0.1–1.0). Choose the **largest tradeoff at which most taxa (e.g. ≥ 90% of abundant taxa) have non-zero growth**, following the MICOM paper's guidance. Save the tradeoff plot and the chosen value + criterion in config. Do not use a default without this analysis.

## 6. Grow
- `grow(manifest, model_folder, medium, tradeoff=micom.tradeoff, strategy="minimal imports")` (or `"pFBA"`; declare). Solver: Gurobi/CPLEX preferred for the QP; OSQP/HiGHS acceptable. Record solver + version, because small numerical differences are solver-dependent.
- Check for failed/infeasible samples and report them; don't drop them silently.
- Sanity checks: community growth rates in a plausible range for gut (~0.1–1 h⁻¹ order); no taxon with absurd growth; exchange fluxes respect the medium bounds.

## 7. Interpretation and statistics
- Outputs are **predictions** (mmol/gDW/h, per taxon and community). Use language like "predicted production of butyrate"; never "measured".
- Many fluxes are exactly zero. Use non-parametric or zero-aware tests, BH FDR, and report the fraction of samples with non-zero flux.
- Growth rates can be compared against replication-rate estimates (e.g. CoPTR/iRep) as a validation where shotgun data allow.
- Comparing predicted production with measured metabolomics: rank correlation or concordance of direction, with FDR; fecal metabolite levels reflect absorption too, so expect partial agreement.
- Elasticity analysis (`micom.elasticity`) is appropriate for asking "which taxa/diet components drive metabolite X".

## 8. Report checklist
MICOM + cobra versions, DB file + sha256 + rank, coverage per sample + gate, cutoff + taxa dropped, medium source + dilution + completion additions, tradeoff grid + chosen value + plot, strategy, solver + version, failed samples, statistical tests on fluxes.
