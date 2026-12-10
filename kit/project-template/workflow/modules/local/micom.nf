process MICOM_COVERAGE {
    // QC gate: how much of each sample's abundance maps to AGORA2 models.
    tag "${params.micom.rank}"
    label 'process_low'
    conda Env.conda(projectDir, 'micom')
    publishDir "${params.outdir}/micom", mode: 'copy', pattern: '*.tsv'
    publishDir "${params.logdir}/micom", mode: 'copy', pattern: '*.log'

    input:
    path abundance
    path manifest

    output:
    path 'coverage_report.tsv', emit: report
    path 'unmatched_taxa.tsv',  emit: unmatched
    path 'coverage.log',        emit: log

    script:
    """
    python ${projectDir}/../scripts/check_agora_coverage.py \\
        --abundance ${abundance} \\
        --manifest ${manifest} \\
        --rank ${params.micom.rank} \\
        --min-coverage ${params.micom.min_coverage} \\
        --out coverage_report.tsv \\
        --unmatched-out unmatched_taxa.tsv \\
        > coverage.log 2>&1
    """

    stub:
    """
    touch coverage_report.tsv unmatched_taxa.tsv coverage.log
    """
}
