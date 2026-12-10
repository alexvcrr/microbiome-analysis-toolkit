#!/usr/bin/env python3
"""Simulate count tables with a planted (or null) group effect, for known-answer tests of stats scripts.

  python tests/known_answer/simulate.py --outdir tests/output/ka_planted --seed 1 --fold-change 4
  python tests/known_answer/simulate.py --outdir tests/output/ka_null    --seed 2 --fold-change 1

Writes counts.tsv (taxa x samples), metadata.tsv (sample_id, group) and truth.tsv (taxon, is_effect).
Counts are Dirichlet-multinomial: a shared Dirichlet base composition, n_effect taxa multiplied
by fold_change in group B (then renormalised, so this is a compositional shift, as in real data),
per-sample overdispersion via a Dirichlet draw with precision `--precision`, then multinomial
sampling at `--depth`.

This is a fast plumbing/sanity simulator: it checks that a DA or beta-diversity script recovers a
large planted effect and stays quiet under the null. For realistic benchmarking use an
established simulator such as SparseDOSSA2 (Bioconductor) or metaSPARSim.
"""
# custom-method: test-data generator only (no inference); Dirichlet-multinomial is the standard
# generative model for overdispersed microbiome counts (La Rosa et al. 2012, doi:10.1371/journal.pone.0052078).
import argparse
from pathlib import Path

import numpy as np
import pandas as pd


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--outdir", required=True)
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--n-taxa", type=int, default=200)
    ap.add_argument("--n-per-group", type=int, default=12)
    ap.add_argument("--depth", type=int, default=20000)
    ap.add_argument("--n-effect", type=int, default=10)
    ap.add_argument("--fold-change", type=float, default=4.0)
    ap.add_argument("--precision", type=float, default=200.0, help="Dirichlet precision; lower = more overdispersed")
    a = ap.parse_args()

    rng = np.random.default_rng(a.seed)
    base = rng.dirichlet(np.full(a.n_taxa, 0.5))
    # plant effects in moderately abundant taxa so they are detectable at this depth
    candidates = np.argsort(base)[::-1][10: 10 + 4 * a.n_effect]
    effect = rng.choice(candidates, size=a.n_effect, replace=False) if a.fold_change != 1 else np.array([], int)
    shifted = base.copy()
    shifted[effect] *= a.fold_change
    shifted /= shifted.sum()

    taxa = [f"taxon_{i:04d}" for i in range(a.n_taxa)]
    cols, groups = [], []
    counts = []
    for g, comp in (("A", base), ("B", shifted)):
        for j in range(a.n_per_group):
            p = rng.dirichlet(comp * a.precision + 1e-6)
            counts.append(rng.multinomial(a.depth, p))
            cols.append(f"{g}{j + 1:02d}")
            groups.append(g)

    out = Path(a.outdir)
    out.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(np.array(counts).T, index=pd.Index(taxa, name="taxon"), columns=cols).to_csv(out / "counts.tsv", sep="\t")
    pd.DataFrame({"sample_id": cols, "group": groups}).to_csv(out / "metadata.tsv", sep="\t", index=False)
    pd.DataFrame({"taxon": taxa, "is_effect": np.isin(np.arange(a.n_taxa), effect)}).to_csv(out / "truth.tsv", sep="\t", index=False)
    print(f"wrote {out}: {a.n_taxa} taxa, {len(cols)} samples, {len(effect)} planted effects (fold change {a.fold_change})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
