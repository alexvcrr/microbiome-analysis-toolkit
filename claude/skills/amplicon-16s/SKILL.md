---
name: amplicon-16s
description: Lab SOP and QC gates for 16S rRNA amplicon analysis (DADA2 or QIIME 2 to ASVs, taxonomy, decontamination, diversity, differential abundance). Use whenever processing 16S reads, building or editing amplicon workflow rules, choosing filtering/truncation/classifier/DA methods, or reviewing 16S results. Overrides generic amplicon skills on thresholds.
---

# 16S amplicon SOP

Parameters referenced here live in `config/config.yaml` under `amplicon:`. Change them there, with a justification comment, never inline.

## 0. Before touching reads
- Confirm from metadata: primer pair and region, read length, run/plate per sample, negative controls (extraction + PCR blanks), positive controls / mock community. If controls are absent, say so in the report: decontamination is then weaker.
- Check primers are present and in the expected orientation on a 1,000-read subsample (`cutadapt --report=minimal` or `seqkit grep`) before choosing trimming.
- Compute expected overlap: `read_len_F + read_len_R - amplicon_len` after truncation must be ≥ 20 nt (DADA2 `minOverlap` default 12; we require margin).

## 1. ASV inference (DADA2, per sequencing run)
- Remove primers first (cutadapt, `--discard-untrimmed`), then `filterAndTrim(maxN=0, maxEE=c(2,2), truncQ=2, rm.phix=TRUE)`.
- **Truncation lengths are chosen from `plotQualityProfile` of that run** (where median quality drops below ~25–30) *and* constrained by the overlap rule. Record them per run in config.
- `learnErrors` **separately per run** (error profiles are run-specific). Inspect `plotErrors`; if NovaSeq binned quality scores, use a monotonic error-model fix and say so.
- Merge, build sequence table, `removeBimeraDenovo(method="consensus")`, then merge runs.
- Length-filter ASVs to the expected amplicon range (record the range).
- **QC gate:** produce the read-tracking table (input → filtered → denoised → merged → nonchim) per sample. Flag samples retaining < 50% of input or < `amplicon.min_reads` (default 5,000) final reads. Flag if chimeras exceed 25% of merged reads (usually primers not removed).

QIIME 2 route: `q2-cutadapt` → `q2-dada2 denoise-paired` with the same logic; keep `.qza` provenance and report the QIIME 2 release.

## 2. Taxonomy
- Classifier: naive Bayes (q2-feature-classifier) trained **on your primer region**, or DADA2 `assignTaxonomy` + `addSpecies` (exact matching).
- Database and release **must be recorded** in `config/databases.yaml` (e.g. SILVA 138.2, GTDB release, plus the classifier file sha256). Do not mix taxonomies across datasets you intend to merge.
- If downstream MICOM/AGORA2 modeling is planned, note that AGORA2 uses NCBI names. See `micom-agora2` for name matching.
- `minBoot` 80 (DADA2) or confidence 0.7 (q2) default; species-level calls from 16S V4 are unreliable. Report genus as the lowest routine rank.
- Remove chloroplast, mitochondria, Eukaryota, and unassigned-at-phylum ASVs; report how many reads were removed.

## 3. Decontamination
- `decontam` prevalence method using negative controls (`threshold = amplicon.decontam_threshold`, default 0.1; 0.5 is aggressive). Optionally the frequency method if DNA concentrations exist.
- Report the contaminant ASVs removed and their total abundance. Never drop a taxon only because it is "a known contaminant genus" without evidence from your controls.
- Mock community: report expected vs observed composition (and how many spurious ASVs appeared).

## 4. Diversity
- **Alpha:** rarefaction is acceptable *only* for alpha diversity; do it repeatedly (e.g. 100 iterations, seed from config) at a depth chosen from rarefaction curves, and report how many samples were dropped. Coverage-based (iNEXT) or breakaway estimates are preferred alternatives. Model alpha with covariates (lm/lmm), not only Wilcoxon.
- **Beta:** Aitchison (robust CLR / CLR with explicit pseudocount) as the primary metric; Bray–Curtis on relative abundances and (weighted/unweighted) UniFrac as secondary (UniFrac needs a tree: record method). PERMANOVA (`adonis2`, `by="margin"`, permutations ≥ 999, `strata` for repeated measures) **always paired with `betadisper`**. A significant PERMANOVA with unequal dispersion is not a location effect.

## 5. Differential abundance
- Pre-declare a prevalence filter in config (default: present in ≥ 10% of samples) and the taxonomic rank tested.
- Run **at least two** compositionally aware methods (ANCOM-BC2, MaAsLin3, ALDEx2, LinDA) with the same covariates; report the consensus and each method's hits. ANCOM-BC2's default p-adjustment is Holm: set it explicitly.
- Include known confounders (batch/run, antibiotics, age, BMI, etc.) and random effects for repeated sampling.
- Report effect sizes with CIs, not only q-values. BH FDR across all taxa tested.
- Never: t-test/Wilcoxon on raw relative abundances as the primary result; LEfSe as sole method; PICRUSt2 output presented as measured function (label it "predicted").

## 6. Report checklist (STORMS-aligned)
Primers/region, platform/run, DADA2/QIIME 2 versions, truncation per run, read tracking table, database + release, decontam settings + removed reads, rarefaction depth or alternative, distance metrics, PERMANOVA model formula + betadisper, DA methods + versions + covariates + filters, seeds.
