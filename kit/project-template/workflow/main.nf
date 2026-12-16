#!/usr/bin/env nextflow
/*
 * Skeleton pipeline. Every process has: label (resources), conda env (Env.project() / Env.of(key): existing envs registered in workflow/lib/Env.groovy),
 * publishDir under params.outdir / params.logdir, a stub block, and params from config/config.yaml.
 *
 *   VALIDATE_SAMPLES -> step processes (amplicon, micom, ...) -> QC_GATES (+ MOCK_SCORE)
 *   Downstream statistics read QC_GATES.out.passing, never the raw sample sheet.
 *
 * Run from the project root:
 *   sbatch workflow/run_slurm.sh                     real run (checks, SLURM, -resume, provenance)
 *   sbatch workflow/run_slurm.sh --determinism       re-run stochastic steps without -resume and compare
 *   nextflow run workflow/main.nf -params-file config/config.yaml -preview          DAG check, runs nothing
 *   bash tests/run_stub_test.sh                      plumbing test on fake inputs (writes tests/output)
 */
nextflow.enable.dsl = 2

include { VALIDATE_SAMPLES       } from './modules/local/validate'
include { DADA2_DENOISE          } from './modules/local/amplicon'
include { MICOM_COVERAGE         } from './modules/local/micom'
include { QC_GATES; MOCK_SCORE   } from './modules/local/qc'

workflow {
    if (!params.outdir || !params.samples) {
        error "Parameters missing: run with -params-file config/config.yaml from the project root."
    }
    def steps = params.steps as List
    // Params travel to Python as a JSON value (content-hashed, so -resume still works).
    def params_json = groovy.json.JsonOutput.toJson(params)

    VALIDATE_SAMPLES(params_json)
    validated = VALIDATE_SAMPLES.out.samples
    sample_ids = validated
        .splitCsv(header: true, sep: '\t')
        .map { row -> row.sample_id }

    metric_tables = Channel.empty()   // every step adds its per-sample metrics table here

    if ('amplicon' in steps) {
        reads = sample_ids
            .flatMap { s ->
                [ file("${params.amplicon.reads_dir}/${s}_R1.fastq.gz", checkIfExists: true),
                  file("${params.amplicon.reads_dir}/${s}_R2.fastq.gz", checkIfExists: true) ]
            }
            .collect()
        DADA2_DENOISE(reads)
        metric_tables = metric_tables.mix(DADA2_DENOISE.out.tracking)
    }

    if ('micom' in steps) {
        // .map on the validated sheet makes these wait for validation
        abundance = validated.map { file(params.micom.abundance, checkIfExists: true) }
        manifest  = validated.map { file(params.micom.agora2_manifest, checkIfExists: true) }
        MICOM_COVERAGE(abundance, manifest)
        metric_tables = metric_tables.mix(MICOM_COVERAGE.out.report)
    }

    if ('controls' in steps) {
        table    = validated.map { file(params.controls.taxon_table, checkIfExists: true) }
        expected = validated.map { file(params.controls.expected_mock, checkIfExists: true) }
        MOCK_SCORE(params_json, table, expected)
    }

    QC_GATES(params_json, validated, metric_tables.collect().ifEmpty([]))
}
