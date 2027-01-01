"""Every REQUIRED argument of a project Python script must be passed by the process that calls it.

Why this exists (2026_VE303, 2026-12-31): BUILD_COMMUNITIES never passed `--synonyms`, which the script it
calls declares `required=True`. The first real run would have died on a missing argument after
VALIDATE_SAMPLES had already completed, and every cheap check was green: a `stub:` block never executes the
script, `-preview` never runs a task, and the unit tests call the script directly with a full argument list.
Adapted for the kit from VE303's tests/test_process_args.py.

How: the script's argparse calls are read with `ast` (not a regex, which stops at the first `)` inside a
`help=` string), including subcommands: a flag added to `sub.add_parser("build")` is required only when
the process invokes `script.py build`, a flag added to the top-level parser always, and the common shapes
`for p in (b, g): p.add_argument(...)` and `for name in [...]: p = sub.add_parser(name); if name == "x": ...`
are followed. The process side is every `--flag` token in the invocation (backslash continuations joined,
plus any Groovy `def` in the script: block, where optional flags are often assembled).

Deliberately static: it cannot see a flag built at runtime and does not judge the value passed, only that
the flag is there. R scripts are not parsed and are listed as unchecked, not passed.
"""
from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
MODULES = sorted((ROOT / "workflow" / "modules" / "local").glob("*.nf"))

import importlib.util as _ilu  # noqa: E402

_spec = _ilu.spec_from_file_location("_process_outputs", Path(__file__).with_name("test_process_outputs.py"))
_po = _ilu.module_from_spec(_spec)
_spec.loader.exec_module(_po)        # reuse its process/section parsing and comment stripping

ALL = None   # "applies to every subcommand"


def required_flags(source: str) -> tuple[dict, bool]:
    """({subcommand or ALL: {--flag, ...}}, has_subcommands) from a script's argparse calls."""
    tree = ast.parse(source)
    found: dict = {}
    subs_seen = [False]

    def add(scope, flag):
        keys = [ALL] if scope is ALL else sorted(scope)
        for k in keys:
            found.setdefault(k, set()).add(flag)

    def call_of(node, attr):
        return (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == attr)

    def visit(stmts, env, derived, loopvals):
        for s in stmts:
            if isinstance(s, ast.Assign) and len(s.targets) == 1 and isinstance(s.targets[0], ast.Name):
                var, v = s.targets[0].id, s.value
                if call_of(v, "add_parser") and v.args:
                    subs_seen[0] = True
                    a0 = v.args[0]
                    if isinstance(a0, ast.Constant):
                        env[var], derived[var] = {a0.value}, None
                    elif isinstance(a0, ast.Name) and a0.id in loopvals:
                        env[var], derived[var] = set(loopvals[a0.id]), a0.id
                elif isinstance(v, ast.Call) and getattr(v.func, "attr", getattr(v.func, "id", "")) == "ArgumentParser":
                    env[var], derived[var] = ALL, None
                elif (call_of(v, "add_argument_group") or call_of(v, "add_mutually_exclusive_group")) \
                        and isinstance(v.func.value, ast.Name) and v.func.value.id in env:
                    env[var], derived[var] = env[v.func.value.id], derived.get(v.func.value.id)
            elif isinstance(s, ast.Expr) and call_of(s.value, "add_argument") \
                    and isinstance(s.value.func.value, ast.Name) and s.value.func.value.id in env:
                c = s.value
                req = any(k.arg == "required" and isinstance(k.value, ast.Constant) and k.value.value is True
                          for k in c.keywords)
                flags = [a.value for a in c.args if isinstance(a, ast.Constant) and isinstance(a.value, str)
                         and a.value.startswith("--")]
                if req and flags:
                    add(env[s.value.func.value.id], flags[0])
            elif isinstance(s, ast.For) and isinstance(s.target, ast.Name):
                env2, der2, lv2 = dict(env), dict(derived), dict(loopvals)
                it = s.iter
                if isinstance(it, (ast.List, ast.Tuple)) and it.elts:
                    if all(isinstance(e, ast.Constant) for e in it.elts):
                        lv2[s.target.id] = [e.value for e in it.elts]
                    elif all(isinstance(e, ast.Name) and e.id in env for e in it.elts):
                        scopes = [env[e.id] for e in it.elts]
                        env2[s.target.id] = ALL if any(x is ALL for x in scopes) else set().union(*scopes)
                        der2[s.target.id] = None
                visit(s.body, env2, der2, lv2)
                env.update({k: v for k, v in env2.items() if k not in env})
            elif isinstance(s, ast.If):
                restrict = _restriction(s.test, loopvals)
                if restrict:
                    lvar, allowed = restrict
                    env2 = dict(env)
                    for var, src in derived.items():
                        if src == lvar and env2.get(var) not in (None, ALL):
                            env2[var] = env2[var] & set(allowed)
                    visit(s.body, env2, derived, {**loopvals, lvar: allowed})
                else:
                    visit(s.body, env, derived, loopvals)
                visit(s.orelse, env, derived, loopvals)
            else:
                for field in ("body", "orelse", "finalbody"):
                    visit(getattr(s, field, []) or [], env, derived, loopvals)
                for h in getattr(s, "handlers", []) or []:
                    visit(h.body, env, derived, loopvals)

    visit(tree.body, {}, {}, {})
    return found, subs_seen[0]


def _restriction(test, loopvals):
    """`name == "x"` / `name in ("x", "y")` on a loop variable -> (name, allowed values)."""
    if isinstance(test, ast.Compare) and isinstance(test.left, ast.Name) and test.left.id in loopvals \
            and len(test.ops) == 1 and len(test.comparators) == 1:
        op, c = test.ops[0], test.comparators[0]
        if isinstance(op, ast.Eq) and isinstance(c, ast.Constant):
            return test.left.id, [c.value]
        if isinstance(op, ast.In) and isinstance(c, (ast.List, ast.Tuple, ast.Set)) \
                and all(isinstance(e, ast.Constant) for e in c.elts):
            return test.left.id, [e.value for e in c.elts]
    return None


INVOKE = re.compile(r"(?:\$\{?(?:projectDir|baseDir|moduleDir)\}?/(?:\.\./)*)?((?:[\w.-]+/)*[\w.-]+\.py)\b([^\n]*)")


def invocations(script_block: str):
    """(script path ref, argument text) for each Python script the block runs."""
    code = _po._strip_comments(script_block)
    joined = re.sub(r"\\\s*\n\s*", " ", code)                 # backslash continuations
    defs = "\n".join(l for l in code.splitlines() if l.strip().startswith("def "))
    for m in INVOKE.finditer(joined):
        yield m.group(1), m.group(2) + "\n" + defs


WORKFLOW_FILES = sorted((ROOT / "workflow").glob("*.nf"))   # main.nf etc., where `val` flag strings are built


def val_flag_text(body: str, args: str) -> str:
    """Flags can arrive as a `val` input (`${db_args}`, assembled in main.nf). When the invocation has a
    bare `${x}` token and x is a `val` input of the process, the workflow files are searched too: the
    flag then appears where the string is built. Bounded: only for processes that take such a value."""
    vals = set(re.findall(r"^\s*val\s*\(?\s*(\w+)", _po._section(body, "input"), re.M))
    vals |= {v for tup in re.findall(r"tuple\s+([^\n]+)", _po._section(body, "input"))
             for v in re.findall(r"val\s*\(\s*(\w+)\s*\)", tup)}
    used = set(re.findall(r"(?:^|\s)\$\{(\w+)\}(?=\s|$)", args, re.M)) & vals
    return "\n".join(_po._strip_comments(f.read_text()) for f in WORKFLOW_FILES) if used else ""


CASES = []
for _mod in MODULES:
    for _proc, _body in _po._processes(_mod.read_text()):
        for _ref, _args in invocations(_po._section(_body, "script")):
            CASES.append((_mod.name, _proc, _ref, _args + "\n" + val_flag_text(_body, _args)))


def check(source: str, args: str) -> list[str]:
    """Required flags the invocation does not pass."""
    flags, has_subs = required_flags(source)
    passed = set(re.findall(r"(?<![\w-])(--[A-Za-z0-9][\w-]*)", args))
    need = set(flags.get(ALL, set()))
    if has_subs:
        tokens = [t for t in args.split() if not t.startswith("-")]
        sub = tokens[0] if tokens else None
        need |= flags.get(sub, set())
    return sorted(need - passed)


@pytest.mark.parametrize("module,proc,ref,args", CASES, ids=[f"{m}:{p}:{Path(r).name}" for m, p, r, _ in CASES])
def test_required_arguments_are_passed(module, proc, ref, args):
    path = _po._resolve_script(ref)
    if path is None:
        pytest.skip(f"{ref} does not exist (test_process_outputs.py::test_referenced_scripts_exist owns that)")
    missing = check(path.read_text(), args)
    assert not missing, (
        f"{module}:{proc} runs {ref} without {missing}, which the script declares required=True. The "
        f"real task dies on a missing argument; a stub run cannot catch it because the stub never runs "
        f"the script.")


def test_the_check_covers_something():
    """A parametrised test that collects nothing passes: make sure at least one call is checked."""
    checked = [c for c in CASES if _po._resolve_script(c[2]) and required_flags(_po._resolve_script(c[2]).read_text())[0]]
    assert checked, "no process invokes a Python script with required arguments: the parser matched nothing"


# --- the parser itself --------------------------------------------------------------------------------------
SUBCOMMAND_SCRIPT = '''
import argparse
def main():
    ap = argparse.ArgumentParser(help=str("x (y)"))
    ap.add_argument("--params", required=True, help="has (brackets) inside")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--db", required=True)
    g = sub.add_parser("grow")
    g.add_argument("--media", required=True)
    g.add_argument("--note", help="optional")
    for p in (b, g):
        p.add_argument("--threads", type=int, required=True)
    for name in ["tradeoff", "complete"]:
        q = sub.add_parser(name)
        q.add_argument("--models", required=True)
        if name == "complete":
            q.add_argument("--added", required=True)
'''


@pytest.mark.parametrize("args,missing", [
    ("build --params p --db d --threads 2", []),
    ("build --params p --threads 2", ["--db"]),                      # the VE303 defect
    ("grow --params p --media m --threads 2", []),                   # --db belongs to build only
    ("grow --media m --threads 2", ["--params"]),                    # top-level flag, every subcommand
    ("tradeoff --params p --models m", []),                          # --added only under `complete`
    ("complete --params p --models m", ["--added"]),
])
def test_subcommand_attribution(args, missing):
    assert check(SUBCOMMAND_SCRIPT, args) == missing


def test_flags_from_a_val_input_are_looked_up_in_the_workflow(tmp_path, monkeypatch):
    body = ("    input:\n    val params_json\n    val db_args\n\n    script:\n    \"\"\"\n"
            "    python ${projectDir}/../scripts/c.py --params p ${db_args}\n    \"\"\"\n")
    (ref, args), = list(invocations(_po._section(body, "script")))
    wf = tmp_path / "main.nf"
    wf.write_text('db_args = dbs.collect { "--db ${it}" }.join(" ")\n')
    monkeypatch.setattr(sys.modules[__name__], "WORKFLOW_FILES", [wf])
    src = 'import argparse\nap = argparse.ArgumentParser()\nap.add_argument("--db", required=True)\n' \
          'ap.add_argument("--params", required=True)\n'
    assert check(src, args) == ["--db"]                              # not visible in the module alone
    assert check(src, args + "\n" + val_flag_text(body, args)) == []
    wf.write_text("db_args = ''\n")
    assert check(src, args + "\n" + val_flag_text(body, args)) == ["--db"]   # still caught if nobody builds it


def test_flags_assembled_in_a_groovy_def_count():
    block = ('    def tfile = analysis == "x" ? "--tradeoff-file t.tsv" : ""\n'
             '    """\n    python ${projectDir}/../scripts/s.py --a 1 \\\n        ${tfile}\n    """\n')
    (ref, args), = list(invocations(block))
    assert ref == "scripts/s.py" and "--a" in args and "--tradeoff-file" in args
