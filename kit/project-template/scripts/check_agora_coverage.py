#!/usr/bin/env python3
"""QC gate for MICOM + AGORA2: what fraction of each sample's abundance has a model?

Inputs
  --abundance  TSV. Either wide (first column = taxon name at --rank, other columns = samples)
               or long (columns: sample_id, <rank>, abundance). Counts or relative abundance.
  --manifest   CSV/TSV from the MICOM model database (has a column named like the rank,
               e.g. 'genus' or 'species'). A plain text file with one name per line also works.
  --synonyms   optional TSV with columns: from, to (explicit, versioned name fixes).

Outputs a per-sample report and a ranked list of unmatched taxa. Exit code 1 if the median
per-sample coverage is below --min-coverage (so the workflow stops at the gate).
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import pandas as pd

PREFIX = re.compile(r"^[kpcofgst]__", re.I)
GTDB_SUFFIX = re.compile(r"_[A-Z]{1,2}(?=$|\s)")  # e.g. Bacteroides_A, Prevotella_B


def normalize(name: str) -> str:
    if not isinstance(name, str):
        return ""
    name = name.strip().split("|")[-1]          # MetaPhlAn lineage strings
    name = PREFIX.sub("", name)
    name = re.sub(r"[\[\]']", "", name)          # [Ruminococcus] torques
    name = name.replace("_", " ")
    name = GTDB_SUFFIX.sub("", name.replace(" ", "_")).replace("_", " ")
    name = re.sub(r"\s+", " ", name).strip().lower()
    return name


def read_table(path: str) -> pd.DataFrame:
    sep = "," if path.endswith(".csv") else "\t"
    return pd.read_csv(path, sep=sep, comment=None)


def load_manifest(path: str, rank: str) -> set[str]:
    p = Path(path)
    if p.suffix in {".csv", ".tsv"}:
        df = read_table(path)
        cols = {c.lower(): c for c in df.columns}
        if rank not in cols:
            sys.exit(f"manifest {path} has no '{rank}' column (columns: {list(df.columns)})")
        names = df[cols[rank]].dropna().astype(str)
    else:
        names = pd.Series(p.read_text().splitlines())
    return {normalize(n) for n in names if normalize(n)}


def to_long(df: pd.DataFrame, rank: str) -> pd.DataFrame:
    lower = {c.lower(): c for c in df.columns}
    if {"sample_id", rank, "abundance"} <= set(lower):
        out = df.rename(columns={lower["sample_id"]: "sample_id", lower[rank]: "taxon", lower["abundance"]: "abundance"})
        return out[["sample_id", "taxon", "abundance"]]
    taxon_col = df.columns[0]
    return df.melt(id_vars=taxon_col, var_name="sample_id", value_name="abundance").rename(columns={taxon_col: "taxon"})


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--abundance", required=True)
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--rank", default="genus", choices=["genus", "species"])
    ap.add_argument("--synonyms")
    ap.add_argument("--min-coverage", type=float, default=0.6)
    ap.add_argument("--out", default="coverage_report.tsv")
    ap.add_argument("--unmatched-out", default="unmatched_taxa.tsv")
    args = ap.parse_args()

    models = load_manifest(args.manifest, args.rank)
    long = to_long(read_table(args.abundance), args.rank)
    long["abundance"] = pd.to_numeric(long["abundance"], errors="coerce").fillna(0)
    long = long[long["abundance"] > 0].copy()

    long["norm"] = long["taxon"].map(normalize)
    if args.synonyms:
        syn = read_table(args.synonyms)
        mapping = {normalize(a): normalize(b) for a, b in zip(syn["from"], syn["to"], strict=True)}
        long["norm"] = long["norm"].map(lambda n: mapping.get(n, n))
    unclassified = long["norm"].str.contains(r"unclassified|unknown|^uncultured|^$", regex=True)
    long["matched"] = long["norm"].isin(models) & ~unclassified

    long["rel"] = long["abundance"] / long.groupby("sample_id")["abundance"].transform("sum")
    report = (
        long.groupby("sample_id")
        .agg(
            n_taxa=("taxon", "size"),
            n_matched=("matched", "sum"),
            coverage=("rel", lambda s: s[long.loc[s.index, "matched"]].sum()),
            unclassified_fraction=("rel", lambda s: s[unclassified.loc[s.index]].sum()),
        )
        .reset_index()
    )
    report["passes_gate"] = report["coverage"] >= args.min_coverage
    report.sort_values("coverage").to_csv(args.out, sep="\t", index=False, float_format="%.4f")

    unmatched = (
        long[~long["matched"]]
        .groupby("taxon")
        .agg(mean_rel_abundance=("rel", "mean"), prevalence=("sample_id", "nunique"))
        .sort_values("mean_rel_abundance", ascending=False)
        .reset_index()
    )
    unmatched.to_csv(args.unmatched_out, sep="\t", index=False, float_format="%.5f")

    med = report["coverage"].median()
    failing = int((~report["passes_gate"]).sum())
    print(f"AGORA2 coverage at {args.rank} level: median {med:.3f}, range {report['coverage'].min():.3f}-{report['coverage'].max():.3f}")
    print(f"{failing}/{len(report)} samples below gate {args.min_coverage}")
    print("Top unmatched taxa (add verified synonyms to config/taxon_synonyms.tsv if they are naming mismatches):")
    print(unmatched.head(10).to_string(index=False))
    if med < args.min_coverage:
        print(f"GATE FAILED: median coverage {med:.3f} < {args.min_coverage}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
