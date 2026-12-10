"""Compute coverage/join statistics from META_DB and print them as Markdown.

Usage: python3 statistics_report.py META_DB > stats.md
"""
import os
import re
import sys
import duckdb

con = duckdb.connect(sys.argv[1], read_only=True)


def md(title, sql, limit=None):
    rel = con.sql(sql)
    cols = rel.columns
    rows = rel.fetchall()
    if limit:
        rows = rows[:limit]
    print(f"\n### {title}\n")
    print("| " + " | ".join(cols) + " |")
    print("|" + "---|" * len(cols))
    for r in rows:
        r = [re.sub(r"https://hooks\.slack\.com/\S+", "<redacted Slack webhook URL>", v) if isinstance(v, str) else v for v in r]
        print("| " + " | ".join("" if v is None else (f"{v:,.1f}" if isinstance(v, float) else str(v)).replace("|", "\\|").replace("\n", " ")[:160] for v in r) + " |")


md("Metadata kinds in the listing", "select family, kind, n objects, round(bytes/1e9,3) gb, avg_size, pipelines, first, last from kind_summary order by family, n desc")

md("Results folders by name kind", "select name_kind, count(*) folders, round(sum(bytes)/1e12,2) tb, count(*) filter (where pi_objects>0) with_pipeline_info from rfolder group by 1 order by 2 desc")

md("Results-folder coverage by metadata kind (share of 1 results folders / of their bytes)".replace("1 results", str(con.sql("select count(*) from rfolder").fetchall()[0][0]) + " results"), """
with f as (select distinct regexp_extract(key,'^([^/]+/results-[^/]+/)',1) rf, kind from mfile where regexp_matches(key,'^[^/]+/results-[^/]+/')),
t as (select sum(bytes) b, count(*) n from rfolder)
select kind, count(*) folders, round(100.0*count(*)/any_value(t.n),1) pct_folders,
  round(100.0*sum(r.bytes)/any_value(t.b),1) pct_bytes
from f join rfolder r on r.rf=f.rf, t group by kind order by folders desc""")

md("Runs (one per pipeline_info folder + launch timestamp): column coverage", """
select 'runs' what, count(*) n, 100.0 pct from run
union all select 'with execution report', count(report_key), round(100.0*count(report_key)/count(*),1) from run
union all select 'with execution trace', count(trace_key), round(100.0*count(trace_key)/count(*),1) from run
union all select 'with pipeline DAG', count(dag_key), round(100.0*count(dag_key)/count(*),1) from run
union all select 'with params file', count(p.run_id), round(100.0*count(p.run_id)/count(*),1) from run r left join run_param_wide p using(run_id)
union all select 'with BCO manifest', count(bco_key), round(100.0*count(bco_key)/count(*),1) from run
union all select 'with co2 summary', (select count(distinct run_id) from run_co2), round(100.0*(select count(distinct run_id) from run_co2)/count(*),1) from run
union all select 'session id', count(session), round(100.0*count(session)/count(*),1) from run
union all select 'commit', count(commit), round(100.0*count(commit)/count(*),1) from run
union all select 'revision (not null/\"null\")', count(*) filter (where revision is not null and revision<>'null'), round(100.0*count(*) filter (where revision is not null and revision<>'null')/count(*),1) from run
union all select 'workflow name/version/description', count(wf_name), round(100.0*count(wf_name)/count(*),1) from run
union all select 'container engine', count(container_engine), round(100.0*count(container_engine)/count(*),1) from run
union all select 'wave/fusion flags', count(wave), round(100.0*count(wave)/count(*),1) from run
union all select 'variant subfolder', count(variant), round(100.0*count(variant)/count(*),1) from run
""")

md("Run status by year", """select year(launch_ts) as launch_year, count(*) runs, count(*) filter (where status='succeeded') succeeded,
 count(*) filter (where status='failed') failed, count(*) filter (where report_key is null) no_report,
 round(sum(cpu_hours)) cpu_hours, count(*) filter (where wave='true') wave, count(*) filter (where fusion='true') fusion,
 count(*) filter (where seqera_launch) seqera_params_file from run group by 1 order by 1""")

md("Report header fields (share of execution reports)", """select field, count(*) reports, round(100.0*count(*)/(select count(*) from report),1) pct, any_value(value) example from report_kv group by 1 order by 2 desc""")

md("Most common parameters (share of runs with a params file)", """select param, count(distinct key) files, round(100.0*count(distinct key)/(select count(distinct key) from params),1) pct, count(distinct value) distinct_values, any_value(value) example from params group by 1 order by 2 desc""", 60)

md("Task folders (work/ and other xx/30-hex layouts)", """select kind, count(*) folders, round(sum(bytes)/1e12,3) tb, sum(objects) objects from tfolder group by 1 order by 2 desc""")

md("Task-folder file coverage (task kind only)", """
with t as (select count(*) n, sum(bytes) b from task)
select 'has .command.run' f, count(*) filter (where has_run) n, round(100.0*count(*) filter (where has_run)/any_value(t.n),1) pct, round(100.0*sum(bytes) filter (where has_run)/any_value(t.b),1) pct_bytes from task, t
union all select 'process parsed from .command.run', count(process), round(100.0*count(process)/any_value(t.n),1), round(100.0*sum(bytes) filter (where process is not null)/any_value(t.b),1) from task, t
union all select 'container in .command.run', count(container), round(100.0*count(container)/any_value(t.n),1), round(100.0*sum(bytes) filter (where container is not null)/any_value(t.b),1) from task, t
union all select 'has .command.begin', count(*) filter (where has_begin), round(100.0*count(*) filter (where has_begin)/any_value(t.n),1), round(100.0*sum(bytes) filter (where has_begin)/any_value(t.b),1) from task, t
union all select 'has .exitcode', count(*) filter (where has_exitcode), round(100.0*count(*) filter (where has_exitcode)/any_value(t.n),1), round(100.0*sum(bytes) filter (where has_exitcode)/any_value(t.b),1) from task, t
union all select 'has .command.trace', count(*) filter (where has_trace), round(100.0*count(*) filter (where has_trace)/any_value(t.n),1), round(100.0*sum(bytes) filter (where has_trace)/any_value(t.b),1) from task, t
union all select 'has .fusion/trace.json', count(*) filter (where has_fusion_trace), round(100.0*count(*) filter (where has_fusion_trace)/any_value(t.n),1), round(100.0*sum(bytes) filter (where has_fusion_trace)/any_value(t.b),1) from task, t
union all select 'hash in a .cache index', count(cache_sessions), round(100.0*count(cache_sessions)/any_value(t.n),1), round(100.0*sum(bytes) filter (where cache_sessions is not null)/any_value(t.b),1) from task, t
""")

md("Task folder status (from .exitcode / .command.begin)", """select folder_status, count(*) folders, round(sum(bytes)/1e12,3) tb, round(100.0*sum(bytes)/(select sum(bytes) from task),1) pct_bytes from task group by 1 order by 2 desc""")
md("Non-zero exit codes", """select exitcode, count(*) folders, round(sum(bytes)/1e9,1) gb, any_value(module) example_module from task where exitcode<>0 group by 1 order by 2 desc""")

md("Work bytes by module (last part of the process name), top 30", """select coalesce(module,'(unknown)') module, count(*) folders, round(sum(bytes)/1e12,3) tb, count(distinct pipeline) pipelines,
  count(*) filter (where folder_status<>'succeeded') not_succeeded from task group by 1 order by tb desc""", 30)

md("Work bytes by pipeline and status", """select pipeline, count(*) folders, round(sum(bytes)/1e12,3) tb,
 round(sum(bytes) filter (where folder_status='succeeded')/1e12,3) tb_ok, round(sum(bytes) filter (where folder_status='failed')/1e12,3) tb_failed,
 round(sum(bytes) filter (where folder_status not in ('succeeded','failed'))/1e12,3) tb_other from task group by 1 order by tb desc""", 30)

md("Task folders linked to sessions and runs", """
with t as (select count(*) n, sum(bytes) b from task)
select 'session via .cache index' link, count(*) filter (where len(l.sessions)>0) folders, round(100.0*sum(k.bytes) filter (where len(l.sessions)>0)/any_value(t.b),1) pct_bytes from task_link l join task k using(dir), t
union all select 'run report via cache session', count(*) filter (where len(runs_via_cache)>0), round(100.0*sum(k.bytes) filter (where len(runs_via_cache)>0)/any_value(t.b),1) from task_link l join task k using(dir), t
union all select 'run via execution_trace hash prefix', count(*) filter (where len(runs_via_trace)>0), round(100.0*sum(k.bytes) filter (where len(runs_via_trace)>0)/any_value(t.b),1) from task_link l join task k using(dir), t
union all select 'either', count(*) filter (where len(runs_via_trace)>0 or len(runs_via_cache)>0), round(100.0*sum(k.bytes) filter (where len(runs_via_trace)>0 or len(runs_via_cache)>0)/any_value(t.b),1) from task_link l join task k using(dir), t
union all select 'more than one run', count(*) filter (where len(list_distinct(list_concat(coalesce(runs_via_trace,[]),coalesce(runs_via_cache,[]))))>1), null from task_link l join task k using(dir), t
""")

md("Work roots (work-<x>/ folders) vs results folders and reports", """
with wr as (select regexp_extract(root,'^(work/[^/]+/work-[^/]+/)',1) wroot, sum(bytes) b, count(*) n from task where root like 'work/%' group by 1),
rep as (select distinct regexp_replace(work_dir,'^(s3://nf-core-awsmegatests/|/fusion/s3/nf-core-awsmegatests/)','') w from run where work_dir is not null)
select count(*) work_roots, round(sum(b)/1e12,2) tb,
 count(*) filter (where exists (select 1 from rfolder r where r.pipeline=split_part(wroot,'/',2) and r.folder = replace(split_part(wroot,'/',3),'work-','results-'))) with_same_named_results_folder,
 count(*) filter (where exists (select 1 from rep where rep.w || '/' like wroot || '%')) named_by_a_report_work_dir
from wr""")

md("Stage folders (stage-<uuid>/) matched to sessions", """
select count(*) stage_folders, count(distinct stage_session) sessions,
 count(distinct stage_session) filter (where stage_session in (select session from run)) sessions_with_report,
 count(distinct stage_session) filter (where stage_session in (select session from cache_index)) sessions_in_cache,
 round(sum(bytes)/1e9,1) gb from tfolder where kind='stage'""")

md("Cache index files", """select count(*) index_files, count(distinct session) sessions, sum(n_records) records, sum(n_cached_flag) cached_flag_records,
 count(*) filter (where session in (select session from run)) with_report_session,
 count(*) filter (where run_name in (select run_name from run)) run_name_has_report from cache_index""")

md("Cache entries (sample) decoded", """select count(*) entries, count(*) filter (where error is null) decoded_ok, round(avg(n_fields),1) avg_fields,
 count(status) with_status, count(context) with_context, (select count(*) from cache_ctx_status where error is null) contexts_fully_decoded,
 (select count(distinct key) from cache_ctx) contexts_partly_decoded, (select count(*) from cache_lineage) lineage_edges from cache_entry""")

md("Cache entry status vs task folder exit code (sample)", """select c.status cache_status, t.folder_status, count(*) n from cache_entry c join task t on t.hash=c.hash group by all order by 3 desc""")

md("Variant subfolders: what names them", """
with v as (select run_id, run_dir, split_part(trim(variant,'/'),'/',-1) v, work_dir, profile from run where variant is not null),
pm as (select distinct v.run_id, p.param from v join run_params rp on rp.run_id=v.run_id join params p on p.key=rp.params_key
  where p.param not in ('outdir') and (v.v = p.param||'_'||trim(p.value,'"') or v.v = trim(p.value,'"')))
select count(distinct v.run_id) runs_with_variant,
 count(distinct v.run_id) filter (where trim(work_dir,'/') like '%/'||v.v) work_dir_ends_with_variant,
 count(distinct v.run_id) filter (where profile like '%'||replace(v.v,'_aws','')||'%') profile_matches,
 count(distinct pm.run_id) named_by_param_value,
 string_agg(distinct pm.param, ', ') params_used
from v left join pm using(run_id)""")

md("params.outdir vs the folder holding pipeline_info", """
select count(*) runs_with_params,
 count(*) filter (where regexp_replace(regexp_replace(outdir,'^s3://nf-core-awsmegatests/',''),'/*$','/') = r.run_dir) outdir_equals_folder,
 count(*) filter (where regexp_replace(regexp_replace(outdir,'^s3://nf-core-awsmegatests/',''),'/*$','/') <> r.run_dir) differs
from run r join run_param_wide p using(run_id)""")

md("Fusion trace.json: OOM kills and cgroup memory limit", """
select cast(f."cgroup.memory_oom_kills" as int) oom_kills, count(*) folders, round(sum(t.bytes)/1e9,1) gb,
  string_agg(distinct t.module, ', ') modules
from task_fusion f join task t using(dir) group by 1 order by 1""")

md(".command.trace vs .fusion/trace.json agreement (realtime ms, peak rss)", """
select count(*) both_present,
  count(*) filter (where t.realtime_ms = cast(f."proc.realtime" as bigint)) realtime_equal,
  count(*) filter (where t.peak_rss = cast(f."proc.peak_rss" as bigint)*1024 or t.peak_rss = cast(f."proc.peak_rss" as bigint)) peak_rss_equal,
  count(*) filter (where cast(f."proc.realtime" as bigint)=0) fusion_realtime_zero
from task t join task_fusion f using(dir) where t.realtime_ms is not null""")

md("Empty or truncated task files", """
select 'empty .command.trace' what, count(*) n from mfile where kind='command_trace' and size=0
union all select 'empty .exitcode', count(*) from mfile where kind='exitcode' and size=0
union all select 'empty .command.run', count(*) from mfile where kind='command_run' and size=0
union all select '.command.run without name header', count(*) from task_run where name is null
union all select 'task folders with .command.begin but no .exitcode', count(*) from task where has_begin and not has_exitcode""")

md("MultiQC files that name the producing task folder", """
select 'multiqc_sources.txt rows with a work task path' what, count(*) n, count(distinct key) files from mqc_sources where regexp_matches(source, '/[0-9a-f]{2}/[0-9a-f]{30}/')
union all select 'multiqc_sources.txt rows with /tmp/nxf.* staging path', count(*), count(distinct key) from mqc_sources where source like '/tmp/nxf.%'
union all select 'multiqc_data.json head: report_multiqc_command', count(multiqc_command), count(distinct key) from mqc_data_head
union all select 'multiqc_data.json head: task dirs found', sum(n_task_dirs), count(*) filter (where n_task_dirs>0) from mqc_data_head
union all select 'multiqc_data.json tail: config_version', count(version), count(*) from mqc_data""")

md("Software versions files: tools per file", """select count(distinct key) files, count(*) rows, count(distinct tool) tools, count(distinct process) processes,
 round(count(*)*1.0/count(distinct key),1) rows_per_file from versions""")
md("Task versions.yml (in task folders)", """select count(distinct dir) task_folders, count(*) rows, count(distinct tool) tools from task_versions""")

md("Sample sheets", """select count(*) files, round(avg(rows),1) avg_rows, max(rows) max_rows, count(*) filter (where input_hosts like '%s3://nf-core-awsmegatests%') reads_from_this_bucket,
 count(*) filter (where input_hosts like '%ngi-igenomes%') from_igenomes, count(*) filter (where input_hosts like '%http%') from_http, count(*) filter (where truncated) truncated from sheet""")

D = os.path.dirname(os.path.abspath(sys.argv[1]))
logs = ", ".join(f"'{D}/{d}/requests.log'" for d in ("raw", "raw_head") if os.path.exists(f"{D}/{d}/requests.log"))
md("Request and byte accounting (HTTP attempts logged by fetch.py; code -1 = network error, retried)",
   f"""select split_part(filename, '/', -2) cache, code, count(*) requests, sum(nbytes) bytes
   from read_csv([{logs}], delim='\\t', header=false, filename=true, columns={{'ts':'BIGINT','code':'VARCHAR','nbytes':'BIGINT','key':'VARCHAR'}})
   group by all order by 1, 2""")
