# Testing the kit's own machinery

The kit is careful about making *analyses* verifiable. It has not been careful about verifying
*itself*. This document says what that means concretely, why it matters, and the order to fix it in.

## The evidence this is a real gap, not a tidiness concern

`install.sh` copied `claude/CLAUDE.md` wholesale over `~/.claude/CLAUDE.md` for the kit's entire
history, while that file opened with `<!-- microbiome-kit:start ... edit outside this block -->`.
Every install silently deleted whatever the user had written outside the block. In one lab that
section held a cluster-specific scheduler rule (`never --exclude=moneta`) that a project's own
CLAUDE.md requires to stay in step with two SLURM config files; losing it would have changed how
jobs were submitted, with no error and no message. The backup made the loss recoverable, not
visible.

CI had run `bash -n install.sh` since the beginning. Syntax was never the problem. **Nothing tested
what the installer did**, only that bash could parse it.

That is the shape of every finding below: a file advertises a contract, nothing checks the
contract, and the check that does exist tests something adjacent and cheaper.

## What is and is not covered today

Measured, not estimated (`grep -rc <module> tests/`):

| Layer | Files | Covered |
|---|---|---|
| Bootstrap | `install.sh` | behavioural test added (`tests/test_install.sh`) |
| Bootstrap | `kit/new-project.sh` | smoke test added (`tests/test_new_project.sh`) |
| Bootstrap | `kit/install_external_skills.sh` | **nothing** — 0 references |
| Template scripts | `validate_samples`, `qc_gates`, `plan_hash`, `compare_outputs`, `check_release`, `check_report_numbers` | covered |
| Template scripts | `write_provenance` | **nothing** — and rules 6 and 15 both depend on it |
| Template scripts | `check_agora_coverage`, `check_staged_inputs`, `metabolomics_qc_filter` | **nothing** |
| Workflow | processes in `workflow/modules/local/*.nf` | declaration/stub parity added (`tests/test_process_outputs.py`) |
| Enforcement | `claude/hooks/*` (5 files, 494 lines) | **nothing** |
| Enforcement | `claude/agents/*.md`, `claude/CLAUDE.md`, skills | prose; not mechanically checkable |

## Three principles, each earned the hard way

**1. A test must fail on the defect it names.** Write the test, reintroduce the defect, watch it
fail, restore. Without that step a test asserts that the code does what it does. Three checks
written in one project in one afternoon turned out to be unfalsifiable — one compared a value
against a rebuild of itself, one counted rows after the filter that removed the rows it was
counting, and one published a hard-coded literal where it meant to publish a derived value. Each
looked like a check and none could fail. This is cheap to do and nothing else substitutes for it.

**2. Test the contract the file advertises, not the behaviour it currently has.** `install.sh`
advertised "edit outside this block". The useful test is "notes outside the block survive an
install", which is readable from the marker comment alone and would have been written before the
bug existed. A test derived from reading the implementation would have asserted the `cp`.

**3. A stub that satisfies a declaration the real code cannot is the kit's characteristic failure.**
The kit mandates a `stub:` block on every process (rule 1) and uses `-stub-run` as the pre-flight
check. So the stub is part of the schema, and a stub that writes an output the real script stopped
writing makes the pipeline green in CI, green in `-preview`, green in `-stub-run`, and dead on the
first real task. This happened: a process declared `path 'fiber_set.tsv'` while the script's write
had been deleted in an unrelated edit, and three test layers all passed. Stub and real must be
checked *against each other*, which no amount of running either one alone achieves.

## The plan, in priority order

### T1. Bootstrap smoke test — `claude-new-project` end to end — DONE
`tests/test_new_project.sh`. It found two real defects on its first run, below.
Generate a project into a temp dir, then assert on the result rather than on the script:
- every `.sh` passes `bash -n`, every `.py` passes `py_compile`
- `git log` shows the initial commit, and `git status` is clean
- `<PROJECT NAME>` / `<project-name>` placeholders are substituted, and **no un-substituted
  placeholder token remains anywhere** in the tree
- `plan_hash.py --check` reports the template plan's placeholders rather than crashing
- `check_release.py` exits non-zero with a *readable* summary on a fresh project (it should fail —
  there are no results — but it must not traceback)
- the launcher's pre-flight refuses to run with no approved plan

This one test covers `new-project.sh`, the template's internal consistency, and the first-run
experience simultaneously. It is also the only way to catch template rot: a file referenced by
`config.yaml` but never copied.

Note for T1: `new-project.sh` uses `sed -i "s|...|...|"`, which is GNU-only — BSD/macOS `sed -i`
requires an argument. An Ubuntu-only CI will never see it. If anyone in the lab runs macOS, add a
`macos-latest` leg to the matrix; otherwise record Linux-only as a supported-platform decision.

### T2. Declaration/stub parity — DONE
`kit/project-template/tests/test_process_outputs.py`, ported from the project where the defect was
found, with its negative control.

For every process in `workflow/modules/local/*.nf`, parse the `output:` block and assert that every
literal filename it declares is written by **both** the `script:` and the `stub:` block. Parsing
Nextflow with a regex is crude, but the failure it catches is total (the run aborts on its first
task) and the check is ~40 lines. Catches the `fiber_set.tsv` class exactly.

### T3. Hook contracts
The five hooks are the enforcement surface — `guard_bash.sh` is what blocks `rm` under `data/raw/`.
A regression there is silent and the damage is unrecoverable. Each hook has a defined stdin/exit
contract, so each is directly testable: feed a crafted tool call, assert the exit code and that the
message names the offending path. Must include the *allow* cases, or the test is satisfied by a hook
that blocks everything.

### T4. The four untested template scripts
`write_provenance.py` first, since rules 6 and 15 both rest on it and the Stop hook reads its output.

### T5. Rule/reference drift
CLAUDE.md, the agent definitions and the SOP skills name specific paths (`scripts/check_release.py`,
`workflow/lib/Env.groovy`, `results/qc/design_report.md`). A test that every such path exists in the
template is ~15 lines and catches documentation rot, which is the slow version of all of the above.

## What this strategy deliberately does not do

It does not add a gate that merely asserts a test *exists*. A gate satisfied by registering a token
entry converts an absent check into an apparently-passing one, which is worse than the absence — the
project this came from has a documented case where populating a known-answer registry would have
meant "a script bent to fit a harness that does not match it". Coverage of the kit's machinery is
worth having because the tests are real, not because a counter goes up.

## What T1 and T2 found on their first run

Both were written against the contract, not the implementation, and both failed immediately — which
is the argument for writing them at all.

- **`new-project.sh` copied generated files into every new project.** It walked the template with
  `find`, which knows nothing about `.gitignore`, so a maintainer who had ever run the template's
  tests or a stub run shipped `.nextflow/`, `.nextflow.log`, `.pytest_cache/`, `__pycache__/`,
  `tests/output/` and stale `logs/nextflow/` reports to every user. Measured: all eight were present
  and copyable in a working checkout. The tell was an un-substituted `<project-name>` surviving in
  the generated project — from a stub `params.yaml` that should never have been copied. Fixed by
  pruning generated paths explicitly (not via git: the installed kit under `~/.local/share/` is not
  a repository).
- **The template cannot run its own default pipeline.** `DADA2_DENOISE` is wired into `main.nf`,
  `amplicon` is in the default `steps`, and `scripts/dada2_denoise.R` **is not shipped**. A default
  fresh project fails on its first real amplicon task. No stub run can see this, because the `stub:`
  block never invokes the script. Left as a **pinned known defect** in both tests rather than
  silently exempted: fixing it means shipping a DADA2 script or dropping `amplicon` from the default
  steps, which is a maintainer's decision. Any *new* missing script still fails, and the pin fails if
  the defect is fixed without updating it.

Both are the same shape as the installer bug: a promise made in one file, checked nowhere, and
invisible to every cheap check that did exist.
