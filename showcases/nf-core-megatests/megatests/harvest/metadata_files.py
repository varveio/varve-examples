"""Classify every object in the bucket listing into metadata 'kinds'.

Usage: python3 metadata_files.py META_DB INVENTORY_GLOB
Creates tables: inv (listing), mfile (one row per metadata object: key, size,
last_modified, kind, family), kind_summary.
No network access.
"""
import sys
import duckdb

db, glob = sys.argv[1], sys.argv[2]
con = duckdb.connect(db)
con.execute(f"create or replace table inv as select key,size,last_modified,etag,storage_class from read_parquet('{glob}')")

# order matters: first match wins
KINDS = [
    # family, kind, SQL predicate on key/base
    ("nextflow-report", "execution_report", r"regexp_matches(base, '^execution_report[^/]*\.html$')"),
    ("nextflow-report", "execution_trace", r"regexp_matches(base, '^execution_trace[^/]*\.txt$')"),
    ("nextflow-report", "execution_timeline", r"regexp_matches(base, '^execution_timeline[^/]*\.html$')"),
    ("nextflow-report", "pipeline_dag", r"regexp_matches(base, '^pipeline_dag[^/]*\.(html|dot|svg|mmd|png|pdf|gexf)$')"),
    ("nf-core", "params_json", r"key like '%/pipeline_info/%' and regexp_matches(base, '^params_[^/]*\.json$')"),
    ("nf-core", "software_versions", r"key like '%/pipeline_info/%' and regexp_matches(base, '(versions\.ya?ml|software_versions\.(csv|tsv))$')"),
    ("nf-core", "samplesheet_valid", r"key like '%/pipeline_info/%' and regexp_matches(base, '^samplesheet.*\.valid\.(csv|tsv)$')"),
    ("nf-prov", "bco_manifest", r"regexp_matches(base, '\.bco\.json$')"),
    ("nf-prov", "prov_other", r"regexp_matches(base, '^(manifest|provenance)[^/]*\.(json|html)$') or regexp_matches(base, '^(wrroc|ro-crate-metadata)[^/]*\.json$')"),
    ("nf-co2footprint", "co2_trace", r"regexp_matches(base, '^co2footprint_trace[^/]*\.txt$')"),
    ("nf-co2footprint", "co2_summary", r"regexp_matches(base, '^co2footprint_summary[^/]*\.txt$')"),
    ("nf-co2footprint", "co2_report", r"regexp_matches(base, '^co2footprint_report[^/]*\.html$')"),
    ("multiqc", "multiqc_report_html", r"regexp_matches(base, 'multiqc[^/]*report[^/]*\.html$')"),
    ("multiqc", "multiqc_data_json", r"base = 'multiqc_data.json'"),
    ("multiqc", "multiqc_parquet", r"base = 'multiqc.parquet'"),
    ("multiqc", "multiqc_general_stats", r"regexp_matches(base, '^multiqc_general_stats\.(txt|tsv|csv|json|yaml)$')"),
    ("multiqc", "multiqc_sources", r"regexp_matches(base, '^multiqc_sources\.(txt|tsv|yaml|json)$')"),
    ("multiqc", "multiqc_software_versions", r"regexp_matches(base, '^multiqc_software_versions\.(txt|tsv|yaml|json)$')"),
    ("multiqc", "multiqc_citations", r"base = 'multiqc_citations.txt'"),
    ("multiqc", "multiqc_log", r"base = 'multiqc.log'"),
    ("multiqc", "multiqc_other_data", r"key like '%multiqc_data/%' or key like '%_data/multiqc_%'"),
    ("nextflow-task", "command_run", r"base = '.command.run'"),
    ("nextflow-task", "command_sh", r"base = '.command.sh'"),
    ("nextflow-task", "command_trace", r"base = '.command.trace'"),
    ("nextflow-task", "exitcode", r"base = '.exitcode'"),
    ("nextflow-task", "command_begin", r"base = '.command.begin'"),
    ("nextflow-task", "command_log", r"base = '.command.log'"),
    ("nextflow-task", "command_err", r"base = '.command.err'"),
    ("nextflow-task", "command_out", r"base = '.command.out'"),
    ("nextflow-task", "command_env", r"base = '.command.env'"),
    ("nextflow-task", "command_stub", r"base like '.command.%'"),
    ("fusion", "fusion_trace_json", r"key like '%/.fusion/trace.json'"),
    ("fusion", "fusion_metrics", r"key like '%/.fusion/metrics.jsonl.gz'"),
    ("fusion", "fusion_dump", r"key like '%/.fusion/dump/%'"),
    ("fusion", "fusion_log", r"base = '.fusion.log'"),
    ("fusion", "fusion_symlinks", r"base = '.fusion.symlinks'"),
    ("fusion", "fusion_v1_shadow", r"key like '%/.fusion/v1/%'"),
    ("fusion", "fusion_doctor", r"base like 'fusion-doctor%'"),
    ("fusion", "fusion_other", r"key like '%/.fusion/%'"),
    ("nextflow-cache", "cache_index", r"regexp_matches(key, '^\.cache/[^/]+/index\.')"),
    ("nextflow-cache", "cache_entry", r"regexp_matches(key, '^\.cache/[^/]+/[0-9a-f]{32}$')"),
    ("nextflow-cache", "nextflow_dir_cache", r"key like '%.nextflow/cache/%'"),
    ("nextflow-cache", "nextflow_launch_stage", r"key like '%/.nextflow-launch/%'"),
    ("seqera", "studios_checkpoint", r"key like '.studios/%'"),
    ("nf-core", "pipeline_info_other", r"key like '%/pipeline_info/%' and not ends_with(key, '/')"),
    ("other", "nextflow_log", r"regexp_matches(base, '^\.?nextflow\.log')"),
    ("other", "nextflow_config", r"base = 'nextflow.config' or regexp_matches(base, '^(params|nf-params)\.(ya?ml|json)$')"),
    ("other", "output_index", r"regexp_matches(base, '^index[^/]*\.(json|csv|ya?ml)$')"),
]
case = "case " + " ".join(f"when {p} then '{f}|{k}'" for f, k, p in KINDS) + " end"
con.execute(f"""
create or replace table mfile as
with b as (select *, regexp_extract(key, '[^/]+$') as base from inv)
select key, size, last_modified, base, split_part(c, '|', 1) family, split_part(c, '|', 2) kind,
       split_part(key, '/', 1) top
from (select *, {case} as c from b) where c is not null""")
con.execute("""
create or replace table kind_summary as
select family, kind, count(*) n, sum(size) bytes, round(avg(size)) avg_size, max(size) max_size,
       count(distinct case when top='work' then split_part(key,'/',2) else top end) pipelines,
       min(last_modified)::date first, max(last_modified)::date last
from mfile group by all order by family, n desc""")
con.sql("select * from kind_summary").show(max_rows=100, max_width=250)
