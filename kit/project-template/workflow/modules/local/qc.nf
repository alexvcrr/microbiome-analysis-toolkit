// Executable QC gates and control scoring. Thresholds come from config (qc.gates, controls.*);
// samples are only ever dropped here, so every drop is recorded with its reason.

process QC_GATES {
    tag "gates"
    label 'process_low'
    conda Env.conda(projectDir, 'qc')
    publishDir "${params.outdir}/qc", mode: 'copy', pattern: '*.tsv'
    publishDir "${params.logdir}/qc", mode: 'copy', pattern: '*.log'

    input:
    val params_json
    path samples
    path tables, stageAs: 'tables/*'

    output:
    path 'gates.tsv',           emit: gates
    path 'passing_samples.tsv', emit: passing   // downstream statistics use this sample sheet
    path 'dropped_samples.tsv', emit: dropped
    path 'qc_gates.log',        emit: log

    script:
    """
    set -o pipefail
    mkdir -p tables
    cat > params.json <<'PARAMS_JSON'
    ${params_json}
    PARAMS_JSON
    python ${projectDir}/../scripts/qc_gates.py \\
        --params params.json --samples ${samples} --tables tables 2>&1 | tee qc_gates.log
    """

    stub:
    """
    cp ${samples} passing_samples.tsv
    touch gates.tsv dropped_samples.tsv qc_gates.log
    """
}

process MOCK_SCORE {
    tag "controls"
    label 'process_low'
    conda Env.conda(projectDir, 'qc')
    publishDir "${params.outdir}/qc", mode: 'copy', pattern: '*.tsv'
    publishDir "${params.logdir}/qc", mode: 'copy', pattern: '*.log'

    input:
    val params_json
    path taxon_table
    path expected

    output:
    path 'controls_report.tsv', emit: report
    path 'mock_score.log',      emit: log

    script:
    """
    set -o pipefail
    cat > params.json <<'PARAMS_JSON'
    ${params_json}
    PARAMS_JSON
    python ${projectDir}/../scripts/score_mock.py \\
        --table ${taxon_table} --expected ${expected} --params params.json 2>&1 | tee mock_score.log
    """

    stub:
    """
    touch controls_report.tsv mock_score.log
    """
}
