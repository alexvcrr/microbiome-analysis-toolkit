// Picks the conda spec for a process: the fully resolved explicit lock file if it exists
// (workflow/envs/<name>.linux-64.lock.txt, exact builds, reproducible), otherwise the pinned .yml
// (versions pinned, transitive dependencies re-solved at build time; fine for development).
// Create the lock with:
//   conda-lock lock -f workflow/envs/<name>.yml -p linux-64 --kind explicit \
//       --filename-template 'workflow/envs/<name>.{platform}.lock.txt'
// Explicit lock files cannot hold pip packages: take every dependency from conda channels.
class Env {
    static String conda(projectDir, String name) {
        def lock = new File("${projectDir}/envs/${name}.linux-64.lock.txt")
        return lock.exists() ? lock.path : "${projectDir}/envs/${name}.yml"
    }
}
