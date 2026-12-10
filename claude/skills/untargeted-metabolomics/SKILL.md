---
name: untargeted-metabolomics
description: Lab SOP and QC gates for untargeted LC-MS/GC-MS metabolomics (run-order design, feature detection with MZmine/XCMS/MS-DIAL, blank and QC filtering, drift and batch correction, normalization, imputation, annotation confidence, statistics). Use whenever processing feature tables, editing metabolomics workflow rules, or reviewing metabolomics results. Overrides generic metabolomics skills on thresholds.
---

# Untargeted metabolomics SOP

Parameters live in `config/config.yaml` under `metabolomics:`. The helper `scripts/metabolomics_qc_filter.py` implements the blank / detection / QC-RSD filters and writes a filter report.

## 0. Design (check before processing; you cannot fix a confounded run order afterwards)
- Sample injection order randomized (or block-randomized by group) **and recorded** in metadata with batch IDs.
- Pooled QC every 5–10 injections, bracketing the start and end of each batch; ~5–10 conditioning QC injections at the start (excluded from all statistics).
- Process blanks (extraction blank) and solvent blanks; ideally a pooled-QC dilution series for linearity filtering.
- **QC gate:** if biological group correlates with injection order or batch, stop and report it to the user before correcting anything.

## 1. Feature detection
- MZmine (save the batch `.mzbatch` / XML), XCMS (save the parameter objects as RDS + script), or MS-DIAL (export the parameter file). The parameter file is a versioned input in `config/`, never ad-hoc GUI clicks.
- Record: software version, m/z tolerance (ppm), RT tolerance, peak-picking algorithm, alignment, gap filling, adduct/isotope grouping.
- Convert vendor files to mzML (ProteoWizard msconvert, version recorded) and checksum them.

## 2. Filtering (order matters)
1. Drop conditioning QCs.
2. **Blank filter:** keep a feature if mean(sample) / mean(blank) ≥ `metabolomics.blank_ratio` (default 3; 5 for low-abundance matrices).
3. **Detection filter:** present in ≥ `metabolomics.min_detect_qc` (default 0.7) of QCs, and in ≥ `metabolomics.min_detect_group` (default 0.5) of samples in at least one group.
4. **Drift correction** within batch against injection order using QCs (QC-RLSC/LOESS or QC-RSC spline; SERRF for large cohorts). Fit span chosen by cross-validation; don't correct features that are absent/weak in QCs or show no drift.
5. **QC-RSD filter after correction:** keep RSD ≤ `metabolomics.max_qc_rsd` (default 0.30; 0.20 strict). Report RSD distributions before and after correction. Optionally a D-ratio filter (QC SD / sample SD ≤ 0.4).
6. Between-batch alignment (QC-anchored median). ComBat only if groups are balanced across batches.
- **Validate correction on held-out QCs**, not only on the QCs used to fit; tighter QC clustering alone is not evidence of a good correction.

## 3. Missing values, normalization, scaling
- Impute **after** filtering, by mechanism: left-censored (below LOD) → half-minimum or QRILC; MAR → kNN or random forest. Record the method and the % of values imputed.
- Sample normalization by matrix: feces: dry weight or input mass at the bench, then PQN; urine: PQN or osmolality/specific gravity; plasma/serum: PQN or median; cells: cell count/protein. Avoid TIC when a few features dominate.
- log (or glog) transform; Pareto or unit-variance scaling **only for multivariate models**. Univariate tests on log data.

## 4. Statistics
- PCA with QCs overlaid: QCs must cluster tightly and centrally (QC gate; include this plot in every report).
- Univariate: linear models with covariates, BH FDR across all features tested.
- PLS-DA/OPLS-DA only with proper cross-validation (Q², not just R²) **and** permutation testing (≥ 1,000 permutations). Never report PLS-DA separation alone as a finding.
- For microbiome–metabolome association: CLR-transform the microbiome side; use proportionality, sparse CCA/mixOmics DIABLO, MMvec, or HAllA with FDR control; state that associations are not mechanisms.

## 5. Annotation
- Feature-based molecular networking (GNPS2), SIRIUS/CSI:FingerID/CANOPUS, spectral library matching (MassBank, GNPS, MoNA). Record library versions and score thresholds.
- Report **identification confidence levels** for every named metabolite (MSI levels 1–4 or Schymanski levels 1–5). Level 1 requires an authentic standard measured on the same system. Do not present level 3–4 annotations as identified metabolites.

## 6. Report checklist
Run order + batch structure, QC frequency, software + parameter file, filter counts at every step (`results/metabolomics/filter_report.tsv`), RSD before/after correction, imputation method + % imputed, normalization, scaling, models + covariates, CV/permutation stats, annotation tools + confidence levels.
