// First step of every run: sample metadata, raw files, checksums, database pins, design confounding.
// Everything downstream is built from its validated sample sheet, so nothing runs if it fails.

process VALIDATE_SAMPLES {
    tag "metadata"
    label 'process_low'
    conda Env.conda(projectDir, 'qc')
    cache false      // re-verify raw data and database checksums on every run
    publishDir "${params.outdir}/qc", mode: 'copy', pattern: '*.{tsv,md}'
    publishDir "${params.logdir}/qc", mode: 'copy', pattern: '*.log'

    input:
    val params_json

    output:
    path 'samples.validated.tsv', emit: samples
    path 'sample_validation.tsv', emit: checks
    path 'design_report.md',      emit: report
    path 'validate_samples.log',  emit: log

    script:
    """
    set -o pipefail
    cat > params.json <<'PARAMS_JSON'
    ${params_json}
    PARAMS_JSON
    python ${projectDir}/../scripts/validate_samples.py \\
        --params params.json --project-root ${launchDir} 2>&1 | tee validate_samples.log
    """

    stub:
    """
    cp ${launchDir}/${params.samples} samples.validated.tsv
    touch sample_validation.tsv design_report.md validate_samples.log
    """
}
