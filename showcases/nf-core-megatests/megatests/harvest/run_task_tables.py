"""Build normalized tables and joins in META_DB from the listing and parsed files.

Usage: python3 run_task_tables.py META_DB
Needs: inv, mfile (metadata_files.py), tables from run_files.py and task_files.py.
Creates: rfolder, run, run_param_wide, task, task_status, cache_run, task_run_link, coverage views.
"""
import sys
import duckdb

con = duckdb.connect(sys.argv[1])
X = con.execute

# ------------------------------------------------------------------ files under pipeline_info, with launch timestamps
X(r"""create or replace table pi_file as
select key, size, last_modified, kind, base,
  regexp_extract(key,'^(.*?/)pipeline_info/',1) run_dir,
  try_strptime(regexp_extract(base,'_(\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2})\.',1), '%Y-%m-%d_%H-%M-%S') ts
from mfile where key like '%/pipeline_info/%'""")

# ------------------------------------------------------------------ results folders
X(r"""create or replace table rfolder as
with o as (
  select regexp_extract(key,'^([^/]+/results-[^/]+/)',1) rf, size, last_modified, key from inv
  where regexp_matches(key,'^[^/]+/results-[^/]+/'))
select rf, split_part(rf,'/',1) pipeline, split_part(rf,'/',2) folder,
  case when regexp_matches(split_part(rf,'/',2),'^results-[0-9a-f]{40}$') then 'commit'
       when split_part(rf,'/',2) = 'results-dev' then 'dev'
       when regexp_matches(split_part(rf,'/',2),'^results-test-[0-9a-f]{40}$') then 'test-commit'
       when regexp_matches(split_part(rf,'/',2),'^results-[0-9a-f]{40}-') then 'commit-suffixed'
       else 'other' end name_kind,
  count(*) objects, sum(size) bytes, min(last_modified) first_write, max(last_modified) last_write,
  count(*) filter (where key like '%/pipeline_info/%') pi_objects
from o group by rf""")

# ------------------------------------------------------------------ runs: one per (run_dir, launch timestamp)
X(r"""create or replace table run_anchor as
select distinct run_dir, ts from pi_file
where kind in ('execution_report','execution_trace','pipeline_dag','execution_timeline','bco_manifest')""")
X(r"""create or replace table run as
with a as (
  select run_dir, ts,
    run_dir || '@' || coalesce(strftime(ts,'%Y-%m-%d_%H-%M-%S'),'untimed') run_id
  from run_anchor),
rep as (select r.*, f.ts from report r join pi_file f on f.key = r.key),
tr as (select f.run_dir, f.ts, f.key trace_key, c.rows trace_rows from pi_file f left join trace_cols c on c.key=f.key where f.kind='execution_trace'),
dg as (select f.run_dir, f.ts, d.key dag_key, d.format dag_format, d.n_processes dag_processes from pi_file f join dag d on d.key=f.key where f.kind='pipeline_dag'),
bc as (select f.run_dir, f.ts, b.key bco_key from pi_file f join bco b on b.key=f.key)
select a.run_id, a.run_dir, a.ts launch_ts,
  regexp_extract(a.run_dir,'^([^/]+/results-[^/]+/)',1) results_folder,
  split_part(a.run_dir,'/',1) top,
  nullif(substr(a.run_dir, length(regexp_extract(a.run_dir,'^([^/]+/results-[^/]+/)',1))+1),'') variant,
  rep.key report_key, rep.run_name, rep.status, rep.session, rep.started, rep.ended, rep.duration_s,
  rep.n_succeeded, rep.n_cached, rep.n_ignored, rep.n_failed, rep.n_retries, rep.cpu_hours,
  rep.command, rep.profile, rep.revision, rep.commit, rep.repository, rep.nextflow, rep.nextflow_build,
  rep.wave, rep.fusion, rep.fusion_version, rep.tower, rep.seqera_launch, rep.resumed,
  rep.container_engine, rep.workflow_container, rep.launch_dir, rep.work_dir, rep.project_dir, rep.script_id,
  rep.wf_name, rep.wf_version, rep.wf_description, rep.cmd_outdir, rep.cmd_workdir,
  rep.err_exit, rep.err_process, rep.err_workdir, rep.error,
  tr.trace_key, tr.trace_rows, dg.dag_key, dg.dag_format, dg.dag_processes, bc.bco_key
from a
left join rep on rep.run_dir=a.run_dir and rep.ts is not distinct from a.ts
left join tr on tr.run_dir=a.run_dir and tr.ts is not distinct from a.ts
left join dg on dg.run_dir=a.run_dir and dg.ts is not distinct from a.ts
left join bc on bc.run_dir=a.run_dir and bc.ts is not distinct from a.ts""")

# params: attach to the latest run launched at or before the params timestamp, within 6 h
X(r"""create or replace table params_file as
select f.key, f.run_dir, f.ts from pi_file f where f.kind='params_json'""")
X(r"""create or replace table run_params as
select p.key params_key, p.run_dir, p.ts params_ts, r.run_id, date_diff('second', r.launch_ts, p.ts) lag_s
from params_file p asof left join run r on r.run_dir = p.run_dir and p.ts >= r.launch_ts""")
# a run writes one params file seconds-to-minutes after launch; later ones are launches that left no report/trace/DAG
X(r"""create or replace table run_params as
select * replace (case when lag_s between 0 and 1800 and rn = 1 then run_id end as run_id),
  not (lag_s between 0 and 1800 and rn = 1) as orphan
from (select *, row_number() over (partition by run_id order by lag_s) rn from run_params)""")
X(r"""create or replace table run_param_wide as
select rp.run_id, rp.params_key, rp.lag_s,
  max(value) filter (where param='outdir') outdir,
  max(value) filter (where param='input') input,
  max(value) filter (where param='genome') genome,
  max(value) filter (where param='aligner') aligner,
  max(value) filter (where param='tools') tools,
  max(value) filter (where param='trace_report_suffix') trace_report_suffix,
  max(value) filter (where param='config_profile_name') config_profile_name,
  max(value) filter (where param='config_profile_description') config_profile_description,
  max(value) filter (where param='igenomes_base') igenomes_base,
  max(value) filter (where param='publish_dir_mode') publish_dir_mode,
  max(value) filter (where param='multiqc_title') multiqc_title,
  count(*) n_params
from run_params rp join params p on p.key = rp.params_key where rp.run_id is not null group by all""")

# co2: same timestamp as the run, else nearest preceding run
X(r"""create or replace table run_co2 as
select f.key, f.kind, r.run_id, s.co2e, s.energy, s.plugin_version, s.ci, s.location, s.pue
from pi_file f asof left join run r on r.run_dir=f.run_dir and f.ts >= r.launch_ts
left join co2_summary s on s.key=f.key
where f.kind='co2_summary'""")

# ------------------------------------------------------------------ task folders
X(r"""create or replace table tobj as
select key, size, last_modified,
  regexp_extract(key, '^(.*?/)[0-9a-f]{2}/[0-9a-f]{30}/',1) root,
  regexp_extract(key,'/([0-9a-f]{2})/[0-9a-f]{30}/',1)||regexp_extract(key,'/[0-9a-f]{2}/([0-9a-f]{30})/',1) hash,
  regexp_extract(key,'/[0-9a-f]{2}/[0-9a-f]{30}/(.*)$',1) rel
from inv where regexp_matches(key,'/[0-9a-f]{2}/[0-9a-f]{30}/')""")
X(r"""create or replace table tfolder as
select root || substr(hash,1,2) || '/' || substr(hash,3) || '/' dir, root, hash,
  case when regexp_matches(root, '/stage-[0-9a-f-]{36}/$') then 'stage'
       when regexp_matches(root, '/tmp/$') then 'tmp'
       when root like '%/.fusion/v1/%' then 'fusion_shadow' else 'task' end kind,
  regexp_extract(root, 'stage-([0-9a-f-]{36})/$', 1) stage_session,
  case when root like 'work/%' then split_part(root,'/',2) else split_part(root,'/',1) end pipeline,
  count(*) objects, sum(size) bytes, min(last_modified) first_write, max(last_modified) last_write,
  bool_or(rel='.command.begin') has_begin, bool_or(rel='.exitcode') has_exitcode,
  bool_or(rel='.command.trace') has_trace, bool_or(rel='.command.run') has_run,
  bool_or(rel='.fusion/trace.json') has_fusion_trace,
  sum(size) filter (where rel like '.command.%' or rel like '.fusion%' or rel='.exitcode') meta_bytes,
  sum(size) filter (where rel like '.fusion/tmp/%' or rel like '.fusion/dump/%') fusion_tmp_bytes
from tobj group by root, hash""")

# fusion trace.json pivot
X(r"""create or replace table task_fusion as
pivot (select dir, path, value from task_fusion_kv) on path using first(value) group by dir""")

# cache: hash -> (session, run name) from index files; entries decoded for a sample
X(r"""create or replace table cache_run as
select hash, list(distinct session) sessions, list(distinct run_name) run_names, count(*) n_index_records,
  max(cached) any_cached_flag
from cache_index_rec group by hash""")

# reports by session (a session can have several runs when resumed)
X(r"""create or replace table session_run as
select session, run_id, run_name, run_dir, results_folder, variant, status, launch_ts, work_dir
from run where session is not null""")

# trace rows -> task folder via work dir + 8-hex hash prefix
X(r"""create or replace table trace_link as
select t.key trace_key, r.run_id, t.task_id, t.hash, t.process, t.module, t.tag, t.status, t.exit,
  regexp_replace(coalesce(r.work_dir,''), '^(s3://nf-core-awsmegatests/|/fusion/s3/nf-core-awsmegatests/)', '') || '/' wroot
from trace_task t join run r on r.trace_key = t.key""")

X(r"""create or replace table task as
with tr as (select * from task_trace), ex as (select * from task_exit), rn as (select * from task_run)
select f.dir, f.root, f.hash, f.pipeline, f.objects, f.bytes, f.first_write, f.last_write, f.meta_bytes, f.fusion_tmp_bytes,
  f.has_begin, f.has_exitcode, f.has_trace, f.has_run, f.has_fusion_trace,
  rn.name, rn.process, rn.module, rn.tag, rn.container, rn.fusion_path, rn.n_outputs,
  ex.exitcode, ex.raw exit_raw,
  tr.realtime_ms, tr.cpu_pct/10.0 cpu_pct, tr.mem_pct/10.0 mem_pct, tr.peak_rss_kb*1024 peak_rss, tr.peak_vmem_kb*1024 peak_vmem,
  tr.rchar, tr.wchar, tr.read_bytes, tr.write_bytes, tr.cpu_model,
  case when ex.exitcode = 0 then 'succeeded'
       when ex.exitcode is not null then 'failed'
       when f.has_exitcode then 'exitcode-unreadable'
       when f.has_begin then 'started-no-exit'
       when f.has_run then 'submitted-not-started'
       else 'no-command-files' end folder_status,
  cr.sessions cache_sessions, cr.run_names cache_run_names
from tfolder f
left join rn on rn.dir=f.dir
left join ex on ex.dir=f.dir
left join tr on tr.dir=f.dir
left join cache_run cr on cr.hash=f.hash
where f.kind='task'""")

# task -> run: 1) cache session(s) -> report with that session; 2) trace hash prefix in run's work dir
X(r"""create or replace table task_link as
with c as (
  select t.dir, unnest(t.cache_sessions) session from task t where t.cache_sessions is not null),
cs as (
  select c.dir, c.session, s.run_id, s.run_dir from c left join session_run s using(session)),
tl as (
  select t.dir, l.run_id from task t join trace_link l
    on l.wroot = t.root and t.hash like replace(l.hash,'/','') || '%')
select t.dir,
  (select list(distinct session) from cs where cs.dir=t.dir) sessions,
  (select list(distinct run_id) from cs where cs.dir=t.dir and run_id is not null) runs_via_cache,
  (select list(distinct run_id) from tl where tl.dir=t.dir) runs_via_trace
from task t""")
for t in ["pi_file", "rfolder", "run", "run_params", "run_param_wide", "run_co2", "tfolder", "task_fusion",
          "cache_run", "session_run", "trace_link", "task", "task_link"]:
    print(t, con.execute(f"select count(*) from {t}").fetchall()[0][0], file=sys.stderr)
