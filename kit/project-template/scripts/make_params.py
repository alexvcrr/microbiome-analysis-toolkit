#!/usr/bin/env python3
"""Write a copy of config/config.yaml with overrides, for test and determinism runs.

  python scripts/make_params.py config/config.yaml out.yaml outdir=tests/output 'steps=["amplicon"]'

Values are parsed as YAML; dotted keys set nested values (amplicon.reads_dir=tests/16s).
The real config is never modified.
"""
import sys

import yaml


def main() -> int:
    if len(sys.argv) < 3:
        print(__doc__, file=sys.stderr)
        return 1
    src, dst, *overrides = sys.argv[1:]
    with open(src) as fh:
        cfg = yaml.safe_load(fh)
    for item in overrides:
        key, _, raw = item.partition("=")
        cur = cfg
        *parents, leaf = key.split(".")
        for p in parents:
            cur = cur.setdefault(p, {})
        cur[leaf] = yaml.safe_load(raw)
    with open(dst, "w") as fh:
        yaml.safe_dump(cfg, fh, sort_keys=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
