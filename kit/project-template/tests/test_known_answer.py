"""Known-answer tests for the project's statistics scripts (CLAUDE.md rule 13).

Each entry in config.yaml known_answer.commands is a command template run on simulated data:
  {counts}    taxa x samples count table (tests/known_answer/simulate.py)
  {metadata}  sample_id, group
  {out}       TSV the command must write, with columns: taxon, qvalue
A planted effect must be recovered (recall >= known_answer.min_recall at alpha) and the null
dataset must give at most known_answer.max_null_discoveries discoveries.

Run: python -m pytest tests/test_known_answer.py -q   (from the project root, in the env the commands need)
"""
import subprocess
import sys
from pathlib import Path

import pandas as pd
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
CFG = yaml.safe_load((ROOT / "config/config.yaml").read_text())
KA = CFG.get("known_answer") or {}
COMMANDS = KA.get("commands") or {}


def simulate(outdir: Path, seed: int, fold_change: float) -> Path:
    args = [sys.executable, str(ROOT / "tests/known_answer/simulate.py"), "--outdir", str(outdir), "--seed", str(seed),
            "--fold-change", str(fold_change)]
    for k in ("n_taxa", "n_per_group", "depth", "n_effect"):
        if KA.get(k) is not None:
            args += [f"--{k.replace('_', '-')}", str(KA[k])]
    subprocess.run(args, check=True, capture_output=True)
    return outdir


def run_command(template: str, d: Path) -> pd.DataFrame:
    out = d / "result.tsv"
    cmd = template.format(counts=d / "counts.tsv", metadata=d / "metadata.tsv", out=out)
    r = subprocess.run(cmd, shell=True, capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, f"command failed:\n{cmd}\n{r.stderr[-2000:]}"
    return pd.read_csv(out, sep="\t")


@pytest.mark.skipif(not COMMANDS, reason="known_answer.commands is empty in config.yaml: add each stats script before trusting it")
@pytest.mark.parametrize("name", sorted(COMMANDS))
def test_recovers_planted_effect(tmp_path, name):
    seed = int(CFG["seed"]) + int(KA.get("seed_offset", 1))
    d = simulate(tmp_path / "planted", seed, float(KA.get("fold_change", 4)))
    res = run_command(COMMANDS[name], d)
    truth = pd.read_csv(d / "truth.tsv", sep="\t")
    hits = set(res.loc[res["qvalue"] < KA.get("alpha", 0.05), "taxon"])
    true = set(truth.loc[truth["is_effect"], "taxon"])
    recall = len(hits & true) / len(true)
    assert recall >= KA.get("min_recall", 0.5), f"{name}: recall {recall:.2f} on a planted fold change of {KA.get('fold_change', 4)}"


@pytest.mark.skipif(not COMMANDS, reason="known_answer.commands is empty in config.yaml")
@pytest.mark.parametrize("name", sorted(COMMANDS))
def test_quiet_under_null(tmp_path, name):
    seed = int(CFG["seed"]) + int(KA.get("seed_offset", 1)) + 1
    d = simulate(tmp_path / "null", seed, 1.0)
    res = run_command(COMMANDS[name], d)
    n = int((res["qvalue"] < KA.get("alpha", 0.05)).sum())
    assert n <= KA.get("max_null_discoveries", 1), f"{name}: {n} discoveries under the null"
