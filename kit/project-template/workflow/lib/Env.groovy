// Conda environments are EXISTING envs, used by path. Nextflow never builds one (lab rule 2).
//
// ENVS below is the project's env registry: every env the pipeline uses, and what it is used for.
//   - Fill it at project setup, with the user, after surveying what exists:
//       python3 scripts/project_envs.py survey --needs pandas scipy pyyaml micom ...
//   - 'project' is the default env: every process uses `conda Env.project()` unless it truly can't.
//   - A process that cannot run in it uses another registered env: `conda Env.of('qiime2')`.
//     Add an entry here first (env + used_for), and record it in CLAUDE.md "Environments".
//   - nf-core modules ship `conda "${moduleDir}/environment.yml"`, which would BUILD an env: point each of
//     their processes at a registered env in workflow/conf/envs.config instead.
//   - Updating an env or creating a new one is the user's decision: ask first, every time.
// scripts/project_envs.py check (run by run_slurm.sh) verifies all of this and prints the env -> process map.
//
// A name is looked up under envsRoot() ($CONDA_ENVS_ROOT, else the envs dir of $CONDA_EXE's conda, else
// $HOME/anaconda3/envs); an absolute path is used as is.
// NXF_PROJECT_ENV overrides the 'project' entry for one run.
class Env {
    static final Map<String, Map<String, String>> ENVS = [
        project: [env: 'FILL_ME', used_for: 'all processes unless listed below'],   // ask the user, e.g. 'micom'
        // qiime2: [env: 'qiime2-amplicon', used_for: 'DADA2_DENOISE, CLASSIFY_TAXONOMY: QIIME 2 is not in the project env'],
    ]

    static String project() { return of('project') }

    // Fails loudly: a conda value Nextflow cannot find as a directory would make it BUILD an env from that string.
    static String of(String key) {
        if (System.getenv('NXF_STUB_NO_ENV')) return null   // tests/run_stub_test.sh: stubs need no env
        if (!ENVS.containsKey(key))
            throw new IllegalStateException("Env '${key}' is not in the ENVS registry in workflow/lib/Env.groovy. Survey existing envs (scripts/project_envs.py survey), agree the env with the user, then register it with what it is used for.")
        def name = (key == 'project' && System.getenv('NXF_PROJECT_ENV')) ? System.getenv('NXF_PROJECT_ENV') : ENVS[key].env
        if (!name || name.contains('FILL_ME'))
            throw new IllegalStateException("Env '${key}' not set in workflow/lib/Env.groovy: ask the user which EXISTING env to use.")
        def root = envsRoot()
        def path = name.startsWith('/') ? name : "${root}/${name}"
        if (!new File(path, 'conda-meta').isDirectory())
            throw new IllegalStateException("Conda env not found: ${path}. This pipeline uses existing envs and never builds one; fix the name/path, or ask the user.")
        return path
    }

    // $CONDA_ENVS_ROOT, else <conda install>/envs from $CONDA_EXE, else $HOME/anaconda3/envs.
    static String envsRoot() {
        if (System.getenv('CONDA_ENVS_ROOT')) return System.getenv('CONDA_ENVS_ROOT')
        def exe = System.getenv('CONDA_EXE')
        if (exe) return new File(exe).parentFile.parentFile.path + '/envs'
        return "${System.getenv('HOME')}/anaconda3/envs"
    }

    // Kept so older modules still resolve; new code uses Env.of(key) so the env is registered with its purpose.
    @Deprecated
    static String existing(String nameOrPath) {
        def hit = ENVS.find { k, v -> v.env == nameOrPath }
        if (!hit) throw new IllegalStateException("Env.existing('${nameOrPath}'): register it in ENVS (with used_for) and use Env.of(key).")
        return of(hit.key)
    }
}
