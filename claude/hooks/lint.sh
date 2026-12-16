#!/usr/bin/env bash
# PostToolUse hook for Write/Edit: lint the file just written.
# exit 2 shows stderr to Claude (the edit already happened), so it can fix problems right away.
input=$(cat)
f=$(printf '%s' "$input" | jq -r '.tool_input.file_path // empty')
[ -z "$f" ] || [ ! -f "$f" ] && exit 0
cd "${CLAUDE_PROJECT_DIR:-.}" || exit 0
# ruff + YAML syntax run everywhere; the reproducibility checks only in kit analysis projects.
kit=0; [ -f config/config.yaml ] && [ -d workflow ] && kit=1

problems=""

# CLAUDE.md rule 11: flag code that looks like a hand-written statistical method (kit projects only).
# Heuristic, so it asks for a justification rather than forbidding: a '# custom-method: <reason> <citation>'
# comment anywhere in the file silences it.
handrolled() { # $1 = py | r | both
  [ "$kit" = 1 ] || return 0
  grep -q 'custom-method:' "$f" && return 0
  local pat hits
  # shared: PCoA/Gower double-centering (-0.5 * D**2 / D^2)
  pat='-[[:space:]]*0?\.5[[:space:]]*\*[^#]*(\*\*[[:space:]]*2|\^[[:space:]]*2|np\.square)'
  if [ "$1" != r ]; then
    pat+='|linalg\.(eigh?|eigvalsh?|svd)\('                                        # eigendecomposition / SVD = DIY PCA/PCoA
    pat+='|for[[:space:]][^:]*[[:space:]]in[[:space:]]+(range|tqdm|trange)\([^)]*(perm|n_iter|niter|999)'  # permutation loop
    pat+='|\.(permutation|shuffle)\('                                               # label shuffling for a DIY permutation test
    pat+='|\*[[:space:]]*(n|m|len\([^)]*\))[[:space:]]*/[[:space:]]*(rank|ranks|np\.arange)'  # DIY Benjamini-Hochberg
  fi
  if [ "$1" != py ]; then
    pat+='|(^|[^.[:alnum:]_])(eigen|svd)\('
    pat+='|for[[:space:]]*\([^)]*in[[:space:]]*(1:|seq_len\()[^)]*(perm|999)'
    pat+='|(^|[^.[:alnum:]_])replicate\([^,]*(perm|999)'
  fi
  hits=$(grep -nE -e "$pat" "$f" | grep -vE '^[0-9]+:[[:space:]]*#' | head -n 5)
  [ -n "$hits" ] && problems+="$f looks like it implements ordination / a permutation test / FDR by hand (CLAUDE.md rule 11):\n$hits\nUse the maintained implementation (skbio, vegan::adonis2/betadisper, ape::pcoa, sklearn PCA, statsmodels multipletests, p.adjust …). If no package fits, add '# custom-method: <why> <citation>' and a test in tests/ against a reference.\n"
  return 0
}

# Two defaults that silently change a p-value or double-correct. Both bit real analyses.
inference_defaults() {   # $1 = file
  local g="$1" h
  # statsmodels robust covariance reports z-based p-values unless use_t=True; R's lmtest::coeftest on
  # lm uses t with the residual df. At small n the two differ by an order of magnitude: measured on a
  # kit project at n=38, p=3.0e-6 (z) against p=6.4e-5 (t) for the same fit -- enough to move a BH call.
  h=$(grep -nE "cov_type\s*=\s*['\"]HC[0-3]['\"]" "$g" | head -n 5)
  if [ -n "$h" ] && ! grep -qE "use_t\s*=\s*True" "$g"; then
    problems+="$g fits with cov_type='HC*' but never sets use_t=True, so statsmodels reports z-based p-values while R's coeftest on lm uses t with the residual df (at small n these differ ~10x):\n$h\nPass use_t=True, or say in a comment why the normal approximation is right here.\n"
  fi
  # emmeans::contrast(method="trt.vs.ctrl") applies a Dunnett adjustment by default. Following it with
  # BH corrects twice; the plan's family is the BH one.
  h=$(grep -nE "trt\.vs\.ctrl" "$g" | head -n 5)
  if [ -n "$h" ] && ! grep -qE "adjust\s*=" "$g"; then
    problems+="$g uses emmeans trt.vs.ctrl without an explicit adjust=, which applies Dunnett by default; if BH follows, the tests are corrected twice:\n$h\nPass adjust=\"none\" when you correct afterwards, or adjust=\"dunnett\" deliberately.\n"
  fi
}

case "$f" in
  *.nf|*/nextflow.config|*/conf/*.config|*/lib/Env.groovy)
    # Env registry: every process in a registered existing env, none built (lab rule 2). "not set" is normal at setup.
    if [ "$kit" = 1 ] && [ -f scripts/project_envs.py ]; then
      envout=$(python3 scripts/project_envs.py check 2>&1 | grep '^ERROR' | grep -v 'is not set' | head -n 6)
      [ -n "$envout" ] && problems+="conda envs (python3 scripts/project_envs.py check; lab rule 2):\n$envout\n"
    fi
    case "$f" in *.groovy) [ -n "$problems" ] && { printf "Lint check after editing %s:\n%b" "$f" "$problems" >&2; exit 2; }; exit 0;; esac
    # nextflow lint exists from 25.04; the 24.10 module lacks it, so the grep checks below are the baseline.
    if command -v nextflow >/dev/null 2>&1 && nextflow lint -h >/dev/null 2>&1; then
      out=$(timeout 45 nextflow lint "$f" 2>&1) || problems+="nextflow lint:\n$(printf '%s' "$out" | tail -n 25)\n"
    fi
    [ "$kit" = 1 ] || exit 0
    case "$f" in *.nf)
      missing=$(awk '
        function flush() {
          if (name == "") return
          m = ""
          if (!env) m = m " conda/container"; if (!lab) m = m " label"
          if (!pub) m = m " publishDir";      if (!stb) m = m " stub:"
          if (m != "") printf "  process %s (line %d) is missing:%s\n", name, start, m
          name = ""
        }
        /^[[:space:]]*process[[:space:]]+[A-Za-z0-9_]+[[:space:]]*\{/ { flush(); name = $2; sub(/\{.*/, "", name); start = NR; env = lab = pub = stb = 0; next }
        /^[[:space:]]*workflow([[:space:]]+[A-Za-z0-9_]+)?[[:space:]]*\{/ { flush() }
        name != "" && /^[[:space:]]*(conda|container)[[:space:]]/ { env = 1 }
        name != "" && /^[[:space:]]*label[[:space:]]/            { lab = 1 }
        name != "" && /^[[:space:]]*publishDir[[:space:]]/       { pub = 1 }
        name != "" && /^[[:space:]]*stub:/                       { stb = 1 }
        END { flush() }' "$f")
      [ -n "$missing" ] && problems+="Nextflow process directives missing in $f (CLAUDE.md rule 1):\n$missing\n"
      ;;
    esac
    # Analysis parameters belong in config/config.yaml (the -params-file), not in Nextflow code/config.
    defs=$(grep -nE '^[[:space:]]*params([[:space:]]*\{|\.[A-Za-z_][A-Za-z0-9_.]*[[:space:]]*=[^=])' "$f" | head -n 5)
    [ -n "$defs" ] && problems+="$f defines params; analysis parameters live in config/config.yaml (passed with -params-file):\n$defs\n"
    abs=$(grep -nE "(^|[[:space:]'\"=(])(/home|/users|/scratch|/data|/mnt|/Users)/" "$f" | grep -vE '^[0-9]+:[[:space:]]*//' | head -n 5)
    [ -n "$abs" ] && problems+="hard-coded absolute path(s) in $f; use params from config/config.yaml or \${projectDir}:\n$abs\n"
    ;;
  *.py)
    if command -v ruff >/dev/null 2>&1; then
      out=$(ruff check --quiet --select E9,F,B "$f" 2>&1) || problems+="ruff:\n$(printf '%s' "$out" | head -n 25)\n"
    fi
    # Hard-coded absolute data paths defeat config-driven reproducibility
    if [ "$kit" = 1 ] && grep -nE "['\"](/home|/scratch|/data|/mnt|/Users)/" "$f" | grep -v '^\s*#' | head -n 5 | grep -q .; then
      problems+="hard-coded absolute path(s) in $f — read paths from config/config.yaml instead:\n$(grep -nE "['\"](/home|/scratch|/data|/mnt|/Users)/" "$f" | head -n 5)\n"
    fi
    handrolled py
    inference_defaults "$f"
    ;;
  *.R|*.r|*.Rmd|*.qmd)
    [ "$kit" = 1 ] || exit 0
    case "$f" in *.qmd|*.Rmd) handrolled both;; *) handrolled r;; esac   # notebooks can mix R and Python chunks
    inference_defaults "$f"
    # rule 16: numbers in report prose come from inline code
    case "$f" in *.qmd|*.Rmd)
      if [ -f scripts/check_report_numbers.py ]; then
        out=$(python3 scripts/check_report_numbers.py "$f" 2>/dev/null) || problems+="typed numbers in report prose (rule 16); compute them with inline code from results/, or mark non-result numbers <!-- literal-ok -->:\n$(printf '%s' "$out" | head -n 8)\n"
      fi;;
    esac
    if grep -nE "set\.seed\(" "$f" >/dev/null; then :; elif grep -nqE "(rarefy|sample\(|aldex|vegan::adonis|adonis2|randomForest|ancombc)" "$f"; then
      problems+="$f uses stochastic functions but never calls set.seed(); read the seed from config.\n"
    fi
    if grep -nE "setwd\(" "$f" >/dev/null; then problems+="$f calls setwd(); use project-relative paths (here::here) instead.\n"; fi
    ;;
  *.yml|*.yaml)
    if command -v python3 >/dev/null 2>&1; then
      python3 -c "import sys,yaml; yaml.safe_load(open(sys.argv[1]))" "$f" 2>/tmp/yamlerr.$$ || problems+="YAML parse error in $f: $(tail -n 3 /tmp/yamlerr.$$)\n"
      rm -f /tmp/yamlerr.$$
    fi
    [ "$kit" = 1 ] && case "${f#"$PWD"/}" in
      workflow/envs/*.yml|workflow/envs/*.yaml|*environment.yml|*environment.yaml)
        # Lab rule 2: processes run in EXISTING envs registered in workflow/lib/Env.groovy; nothing is built.
        problems+="$f is an env spec. Processes don't build envs (lab rule 2): use an existing env registered in ENVS in workflow/lib/Env.groovy (survey: python3 scripts/project_envs.py survey --needs ...). If no existing env fits, stop and ask the user before updating one or creating a new one. Remove this file unless the user asked for it.\n";;
      config/config.yaml)
        out=$(python3 "$HOME/.claude/hooks/lint_science.py" config config/config.yaml 2>&1)
        [ -n "$out" ] && problems+="config/config.yaml:\n$out\n";;
    esac
    ;;
  *.md)
    [ "$kit" = 1 ] || exit 0
    case "${f#"$PWD"/}" in docs/analysis_plan.md)
      out=$(python3 "$HOME/.claude/hooks/lint_science.py" plan docs/analysis_plan.md 2>&1)
      [ -n "$out" ] && problems+="docs/analysis_plan.md:\n$out\n";;
    esac
    ;;
esac

if [ -n "$problems" ]; then
  printf "Lint check after editing %s:\n%b" "$f" "$problems" >&2
  exit 2
fi
exit 0
