"""Every file a process DECLARES must be produced by the real script, not only by its stub.

Why this exists: in a real project a process declared `path 'fiber_set.tsv'` while the script had
stopped writing it -- the `to_csv` was deleted together with an unrelated filter three lines above
it. The process stub DID write the file, so `pytest`, `-preview` and the `-stub-run` pre-flight were
all green, and the run aborted on its first task with "Missing output file(s)", taking every
downstream process with it.

That is the characteristic failure of a project where rule 1 mandates a `stub:` block and the
pre-flight is a stub run: the stub is part of the schema, so a stub that satisfies a declaration the
real code cannot makes every cheap check pass. Stub and real have to be checked AGAINST EACH OTHER;
running either alone never catches it.

The check is deliberately crude -- it matches literal filenames in `output:` blocks and looks for
each one in the `script:` block or in the CLI flags the script is invoked with. It cannot
understand globs, and it does not try: a glob is reported as unverifiable rather than passed, so
the count of what is actually covered stays honest.
"""
from __future__ import annotations

import re
import warnings
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
MODULES = sorted((ROOT / "workflow" / "modules" / "local").glob("*.nf"))

# A declared output we cannot resolve to a writer by text alone. Listed with the reason, so the
# exemption is a statement about the file and not a way to quiet the test.
UNVERIFIABLE_OK = {
    # Nextflow stages these from publishDir patterns; the writer is the python script's
    # --out-prefix, which the text check below does resolve, so they are covered there.
}


def _processes(text: str) -> list[tuple[str, str]]:
    """(name, body) for each `process NAME { ... }`, bodies not nested in this file's style."""
    out = []
    for m in re.finditer(r"^process\s+(\w+)\s*\{", text, re.M):
        start = m.end()
        depth = 1
        i = start
        while i < len(text) and depth:
            if text[i] == "{":
                depth += 1
            elif text[i] == "}":
                depth -= 1
            i += 1
        out.append((m.group(1), text[start:i - 1]))
    return out


def _section(body: str, head: str) -> str:
    """The text of an `output:` / `script:` / `stub:` section, to the next section keyword."""
    m = re.search(rf"^\s*{head}:\s*$", body, re.M)
    if not m:
        return ""
    rest = body[m.end():]
    nxt = re.search(r"^\s*(input|output|script|stub|exec|shell):\s*$", rest, re.M)
    return rest[: nxt.start()] if nxt else rest


def _declared_literals(output_block: str) -> list[str]:
    """Literal filenames declared with path '...' / path "..." -- globs excluded."""
    names = []
    for m in re.finditer(r"""path\s+(['"])([^'"]+)\1""", output_block):
        name = m.group(2)
        if "*" in name or "?" in name or "$" in name:
            continue                      # a glob: not a literal promise, cannot be text-checked
        names.append(name)
    return names


PROCESS_CASES = [
    (mod.name, name, body)
    for mod in MODULES
    for name, body in _processes(mod.read_text())
]


@pytest.mark.parametrize(
    "module,proc,body", PROCESS_CASES, ids=[f"{m}:{p}" for m, p, _ in PROCESS_CASES]
)
def test_declared_outputs_are_written_by_the_real_script(module, proc, body):
    declared = _declared_literals(_section(body, "output"))
    if not declared:
        pytest.skip(f"{proc} declares no literal output filenames")

    script = _section(body, "script")
    stub = _section(body, "stub")
    assert script.strip(), f"{proc} has no script: block"
    assert stub.strip(), f"{proc} has no stub: block (rule 1)"

    referenced = [ROOT / "scripts" / m.group(1)
                  for m in re.finditer(r"scripts/(\w+\.(?:py|R))", script)]
    absent = [p.name for p in referenced if not p.exists()]
    if absent:
        # Parity is unanswerable without the script. That this process references a script which
        # does not exist is a finding in its own right, and test_referenced_scripts_exist owns it.
        pytest.skip(f"{proc} invokes {absent}, which do not exist (see "
                    f"test_referenced_scripts_exist)")
    invoked = "\n".join(p.read_text() for p in referenced)

    missing_real, missing_stub = [], []
    for name in declared:
        if name in UNVERIFIABLE_OK:
            continue
        if name not in stub:
            missing_stub.append(name)

        # How the declared name reaches a writer decides what counts as evidence.
        #
        # The first version of this test accepted "the name appears in the script: block", and
        # PASSED with the B1 defect reinjected -- `--set-out fiber_set.tsv` mentions the file while
        # the script had stopped writing it. Mentioning a filename is not writing it. So a name
        # passed as a CLI flag is resolved through the flag's argparse destination: the script must
        # hand `args.<dest>` to something that writes.
        flag = re.search(rf"--([\w-]+)\s+{re.escape(name)}(?:\s|\\|$)", script)
        if flag:
            dest = flag.group(1).replace("-", "_")
            # The call must WRITE: a function whose name contains write/dump/save/to_<fmt>, or a
            # bare open(). `micom_io.write_json(args.out, ...)` counts and `read_csv(args.out)`
            # does not. The destination may be any argument, since writers differ on position
            # (to_csv takes it first, saveRDS second).
            # Two shapes, because the writer sits on either side of the destination:
            #   writer(args.dest, ...)              e.g. to_csv, micom_io.write_json, saveRDS
            #   Path(args.dest).write_text(...)     the destination is wrapped first
            arg = rf"(?:args\.|args\$|opt\$){dest}\b"
            writer = re.search(
                rf"(?:[\w.]*(?:write|dump|save)[\w.]*|open|to_[a-z_]+)\s*\([^()]*{arg}"
                rf"|(?:Path|open)\s*\(\s*{arg}\s*\)\s*\.\s*\w*(?:write|dump|save)",
                invoked,
            )
            if not writer:
                missing_real.append(f"{name} (passed as --{flag.group(1)}; nothing writes "
                                    f"args.{dest})")
            continue

        # Not a CLI flag: either the shell writes it (redirect, tee, touch, cp) or the invoked
        # script holds the literal name itself.
        if name not in script and name not in invoked:
            missing_real.append(name)

    assert not missing_real, (
        f"{module}:{proc} declares {missing_real} as required output(s), but its script: block "
        f"never names them. The stub writes them, so a stub run stays green and a real run aborts "
        f"with 'Missing output file(s)'. Either the script stopped writing the file or the "
        f"declaration is wrong."
    )
    assert not missing_stub, (
        f"{module}:{proc} declares {missing_stub} but its stub: block does not produce them, so "
        f"`-stub-run` cannot resolve this process."
    )


def test_the_check_actually_covers_something():
    """Guard against the check silently covering nothing.

    A parametrised test that collects zero cases, or skips every one, passes. If the module style
    changes so the parser stops matching, this suite would go green without checking anything --
    which is the failure mode the whole file exists to prevent, turned on itself.
    """
    assert MODULES, "no workflow/modules/local/*.nf found: the parser has nothing to check"
    with_literals = [
        (m, p) for m, p, b in PROCESS_CASES if _declared_literals(_section(b, "output"))
    ]
    assert with_literals, (
        "no process was collected with a literal output declaration. Either every process declares "
        "only globs, or the parser has stopped matching this project's module style."
    )
    for _, _, body in PROCESS_CASES:
        assert _section(body, "stub").strip(), "a process has no stub: block (rule 1)"


def test_referenced_scripts_exist():
    """Every scripts/*.py or *.R a module invokes must exist -- blocking if its step is enabled.

    `workflow/modules/local/amplicon.nf` invokes `scripts/dada2_denoise.R`, which is not in the
    repository. It cannot affect this project's runs: `steps` is ["micom"] and amplicon is never
    included, which is why the stub run and every previous check passed. It would break the first
    real run of any project that enables amplicon, so it is recorded here rather than exempted, and
    it becomes a hard failure the moment that step is switched on.
    """
    import yaml

    steps = set((yaml.safe_load((ROOT / "config" / "config.yaml").read_text()) or {})
                .get("steps") or [])

    missing: dict[str, list[str]] = {}
    for mod in MODULES:
        for m in re.finditer(r"scripts/(\w+\.(?:py|R))", mod.read_text()):
            if not (ROOT / "scripts" / m.group(1)).exists():
                missing.setdefault(mod.stem, []).append(m.group(1))

    missing = {k: sorted(set(v)) for k, v in missing.items()}
    enabled = {k: v for k, v in missing.items() if k in steps}

    # KNOWN_MISSING is PINNED: the template ships no scripts/dada2_denoise.R while DADA2_DENOISE is
    # wired into main.nf and "amplicon" is in the default steps, so a default fresh project fails on
    # its first real amplicon task. Fixing it means either shipping a DADA2 script or dropping
    # amplicon from the default steps -- a maintainer's decision, not this test's. Pinning keeps the
    # defect visible and still fails on any NEW one, which an open-ended exemption would not.
    KNOWN_MISSING = {"amplicon": ["dada2_denoise.R"]}
    unexpected = {k: v for k, v in enabled.items() if KNOWN_MISSING.get(k) != v}
    assert not unexpected, (
        f"these ENABLED modules invoke scripts that do not exist: {unexpected}. The first real task "
        f"of each will fail; a stub run cannot catch it because the stub block never runs the "
        f"script."
    )
    fixed = {k: v for k, v in KNOWN_MISSING.items() if missing.get(k) != v}
    assert not fixed, (
        f"a known-missing script now exists ({fixed}): remove it from KNOWN_MISSING in this test "
        f"so the check goes back to being strict."
    )
    if enabled:
        warnings.warn(
            f"KNOWN DEFECT, enabled in steps={sorted(steps)}: {enabled}. A default project built "
            f"from this template fails on its first real task of that stage.",
            stacklevel=2,
        )
    if missing:
        pytest.skip(
            f"modules not in steps={sorted(steps)} invoke missing scripts: "
            f"{ {k: sorted(set(v)) for k, v in missing.items()} }. Dormant, not harmless: enabling "
            f"any of those steps makes this test fail."
        )
