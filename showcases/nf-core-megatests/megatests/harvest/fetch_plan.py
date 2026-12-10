"""Build the fetch plan (fetch-plan.tsv) from the listing in META_DB.

Usage: python3 fetch_plan.py META_DB OUT_TSV
Only metadata files are selected; ranges limit large files to their useful part.
"""
import sys
import duckdb

db, out = sys.argv[1], sys.argv[2]
con = duckdb.connect(db)
Q = []
def add(kind, where, rng="", table="mfile"):
    Q.append(f"select '{kind}' kind, key, size, '{rng}' rng from {table} where {where}")

add("execution_report", "kind='execution_report'", "262143")
add("execution_trace", "kind='execution_trace'")
add("execution_timeline", "kind='execution_timeline'", "262143")
add("pipeline_dag", "kind='pipeline_dag' and regexp_matches(base, '\\.(html|dot|mmd)$')")
add("params_json", "kind='params_json'")
add("software_versions", "kind='software_versions'")
add("samplesheet_valid", "kind='samplesheet_valid'", "1048575")
add("pipeline_info_other", "kind='pipeline_info_other' and base <> 'results_description.html' and size < 1000000")
add("bco_manifest", "kind='bco_manifest'")
add("ro_crate", "kind='prov_other' and base='ro-crate-metadata.json'")
add("nextflow_config", "kind='nextflow_config'")
add("output_index", "kind='output_index'")
add("co2_trace", "kind='co2_trace'")
add("co2_summary", "kind='co2_summary'")
add("co2_report", "kind='co2_report'", "262143")
for k in ["multiqc_general_stats", "multiqc_sources", "multiqc_software_versions", "multiqc_citations", "multiqc_log"]:
    add(k, f"kind='{k}' and size < 2000000")
add("multiqc_data_json", "kind='multiqc_data_json'", "-16384")
add("fusion_doctor", "kind='fusion_doctor'")
add("studios_md", "kind='fusion_v1_shadow' and key like '.studios/%' and base='md.json'")
add("nextflow_dir_cache", "kind='nextflow_dir_cache'")
add("launch_samplesheet", "kind='nextflow_launch_stage' and base like '%.csv'")
add("cache_index", "kind='cache_index'")
# task-level (any task folder layout)
con.execute(r"""create or replace temp table tkeys as
  select key, size, regexp_extract(key,'/[0-9a-f]{2}/[0-9a-f]{30}/(.*)$',1) rel, regexp_extract(key, '^(.*?/)[0-9a-f]{2}/[0-9a-f]{30}/',1) root
  from inv where regexp_matches(key,'/[0-9a-f]{2}/[0-9a-f]{30}/') and not regexp_matches(key, '/stage-[0-9a-f-]{36}/') and key not like '%/.fusion/v1/%'""")
add("command_run", "rel='.command.run'", "2047", "tkeys")
add("command_trace", "rel='.command.trace'", "", "tkeys")
add("exitcode", "rel='.exitcode'", "", "tkeys")
add("fusion_trace_json", "rel='.fusion/trace.json'", "", "tkeys")
add("task_versions", "rel='versions.yml'", "", "tkeys")
# samples
# Hashes of every task-shaped folder (xx/30-hex), to tell cache entries with a work folder from those without.
con.execute(r"""create or replace temp table tf as
  select distinct regexp_extract(key,'/([0-9a-f]{2})/[0-9a-f]{30}/',1) || regexp_extract(key,'/[0-9a-f]{2}/([0-9a-f]{30})/',1) hash
  from inv where regexp_matches(key,'/[0-9a-f]{2}/[0-9a-f]{30}/')""")
add("cache_entry", r"""kind='cache_entry' and (split_part(key,'/',3) not in (select hash from tf) or hash(key) % 20 = 0)""")
add("fusion_metrics", "kind='fusion_metrics' and size < 400000 and hash(key) % 600 = 0")
sql = " union all ".join(Q)
rows = con.sql(f"select kind, key, size, rng from ({sql})").fetchall()
seen = set()
with open(out, "w") as f:
    for r in rows:
        if r[1] in seen:
            continue
        seen.add(r[1])
        f.write("\t".join(map(str, r)) + "\n")
print(con.sql(f"select kind, count(*) n, sum(size) listed_bytes, sum(case when rng='' then size when rng like '-%' then least(size, -cast(rng as bigint)) else least(size, cast(rng as bigint)+1) end) est_bytes from ({sql}) group by 1 order by n desc"))
print(con.sql(f"select count(*), sum(case when rng='' then size when rng like '-%' then least(size, -cast(rng as bigint)) else least(size, cast(rng as bigint)+1) end)/1e9 gb, sum((size>0)::int) requests from ({sql})"))
