---
name: shotgun-metagenomics
description: Lab SOP and QC gates for shotgun metagenomics (read QC, host removal, MetaPhlAn taxonomic profiling, HUMAnN functional profiling, optional assembly/MAGs). Use whenever processing shotgun reads, editing metagenomics workflow rules, choosing databases or normalization, or reviewing taxonomic/functional profiles. Overrides generic metagenomics skills on thresholds.
---

# Shotgun metagenomics SOP

Parameters live in `config/config.yaml` under `metagenomics:`; database versions in `config/databases.yaml`.

## 1. Read QC
- `fastp` (adapter auto-detect for PE, `--detect_adapter_for_pe`, quality trimming, `--length_required 50`); keep the JSON report per sample.
- Deduplication is optional and must be a declared choice (affects HUMAnN abundances).
- Include negative extraction controls and, if available, a mock community (e.g. ZymoBIOMICS) through the *whole* pipeline.

## 2. Host removal
- Align to the host reference (human: T2T-CHM13 or GRCh38 + decoys; mouse: GRCm39) with Bowtie2 (KneadData) or `hostile`. Record the index build and sha256.
- **QC gate:** report % host reads per sample. Flag samples with < `metagenomics.min_nonhost_reads` (default 1M read pairs) after host removal. Low-biomass samples with > 90% host need a caveat.
- Never upload or share pre-host-removal human reads outside approved storage.

## 3. Taxonomic profiling (MetaPhlAn)
- Pin MetaPhlAn version **and** the marker database index (e.g. `mpa_vJun23_CHOCOPhlAnSGB_202403`, whatever is installed; record the exact string from `metaphlan --version` and the index name). Profiles from different indexes must not be merged.
- Keep `--unclassified_estimation` on so relative abundances are not inflated; report the unclassified fraction.
- Save both relative abundance and estimated read counts (`-t rel_ab_w_read_stats`) since count-based DA methods need counts.
- SGB-level names (`t__SGB…`) do not map to AGORA2 directly. Use species/genus for MICOM (see `micom-agora2`).
- Kraken2/Bracken is acceptable as an alternative only with a pinned database build date; do not mix with MetaPhlAn profiles.

## 4. Functional profiling (HUMAnN)
- HUMAnN version must be compatible with the MetaPhlAn database version. Record both, plus ChocoPhlAn and UniRef90 (or UniRef50) database versions.
- Concatenate R1+R2 (HUMAnN is not pair-aware) after host removal.
- Normalize with `humann_renorm_table` to **CPM** (or relab) and regroup (`humann_regroup_table` → KO/EC/MetaCyc). Analyze unstratified tables for DA; use stratified tables to attribute contributors.
- Report % unmapped and % unintegrated reads per sample.

## 5. Statistics
- Same compositional rules as `amplicon-16s` §5: prevalence filter declared up front, ≥ 2 DA methods (MaAsLin3 is the default for MetaPhlAn/HUMAnN tables; add ANCOM-BC2 or LinDA on counts), covariates for batch/sequencing depth, random effects for repeated measures, BH FDR, effect sizes.
- Include log(sequencing depth after host removal) as a covariate or check that it is not associated with the exposure.
- Beta diversity: Aitchison on CLR (pseudocount declared) plus Bray–Curtis; PERMANOVA + betadisper.

## 6. Optional assembly / MAGs
- MEGAHIT or metaSPAdes (per sample or co-assembly: declare which), binning with ≥ 2 binners + DAS Tool, quality with CheckM2, taxonomy with GTDB-Tk (pin the GTDB release). Report MAGs by MIMAG tiers (high: > 90% completeness, < 5% contamination, plus rRNA/tRNA criteria; medium: ≥ 50%, < 10%).

## 7. Report checklist
fastp settings + reads per step, host reference + % host, MetaPhlAn version + index, unclassified fraction, HUMAnN + database versions, normalization, DA methods + covariates + filters, depth covariate handling, controls/mock results, seeds.
