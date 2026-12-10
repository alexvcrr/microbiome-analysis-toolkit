// Example process pattern. Replace the script with your DADA2 implementation (scripts/dada2_denoise.R).
// Check nf-core first (CLAUDE.md rule 11): nf-core/ampliseq or `nf-core modules list remote | grep dada2`.

process DADA2_DENOISE {
    tag "all_samples"
    label 'process_medium'
    conda Env.conda(projectDir, 'dada2')
    publishDir "${params.outdir}/amplicon", mode: 'copy', pattern: '*.{rds,tsv}'
    publishDir "${params.logdir}/amplicon", mode: 'copy', pattern: '*.log'

    input:
    path fastqs, stageAs: 'reads/*'

    output:
    path 'seqtab_nochim.rds', emit: seqtab
    path 'read_tracking.tsv', emit: tracking
    path 'dada2_denoise.log', emit: log

    script:
    def trunc = groovy.json.JsonOutput.toJson(params.amplicon.trunc_len)
    """
    Rscript ${projectDir}/../scripts/dada2_denoise.R \\
        --reads reads \\
        --trunc-len '${trunc}' \\
        --max-ee '${params.amplicon.max_ee.join(',')}' \\
        --threads ${task.cpus} \\
        --seed ${params.seed} \\
        --seqtab seqtab_nochim.rds \\
        --tracking read_tracking.tsv \\
        > dada2_denoise.log 2>&1
    """

    stub:
    """
    touch seqtab_nochim.rds read_tracking.tsv dada2_denoise.log
    """
}
