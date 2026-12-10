"""Field coverage of the harvested tables, as Markdown.
usage: python3 -I coverage_report.py META_DB > catalog.md
Run-level fields: share of results folders (and their bytes) with at least one run carrying a non-empty value.
Task-level fields: share of task folders (and bytes) with a non-empty value."""
import sys
import duckdb
con = duckdb.connect(sys.argv[1], read_only=True)

def cov(base, key, total_sql, src_sql, fields):
    tot_n, tot_b = con.sql(total_sql).fetchall()[0]
    out = []
    for f in fields:
        expr = f if ' ' in f or '(' in f else f'"{f}"'
        q = f"""with s as ({src_sql}),
        hit as (select distinct {key} k from s where {expr} is not null and cast({expr} as varchar) not in ('', 'null', '[]', '{{}}'))
        select count(*), coalesce(sum(b.bytes),0),
          (select cast(any_value({expr}) as varchar) from s where {expr} is not null and cast({expr} as varchar) not in ('', 'null'))
        from hit join ({base}) b on b.k = hit.k"""
        n, b, ex = con.sql(q).fetchall()[0]
        ex = (ex or '').replace('\n', ' ').replace('|', '/')[:90]
        out.append((f, n, 100*n/tot_n, 100*b/tot_b if tot_b else 0, ex))
    return tot_n, tot_b, out

def show(title, res):
    tot_n, tot_b, rows = res
    print(f"### {title} (base {tot_n} folders, {tot_b/1e12:.2f} TB)\n")
    print("| field | folders | pct_folders | pct_bytes | example |\n|---|---|---|---|---|")
    for f, n, p, pb, ex in rows:
        print(f"| {f} | {n} | {p:.1f} | {pb:.1f} | {ex} |")
    print()

RF = "select rf k, bytes from rfolder"
RFT = "select count(*), sum(bytes) from rfolder"
run_fields = ['run_name','status','session','started','ended','duration_s','n_succeeded','n_failed','n_cached','n_retries',
  'cpu_hours','command','profile','revision','commit','repository','nextflow','wave','fusion','fusion_version','tower',
  'seqera_launch','resumed','container_engine','workflow_container','work_dir','project_dir','script_id','wf_name',
  'wf_version','wf_description','err_exit','err_process','err_workdir','error','variant','trace_rows','dag_processes','bco_key']
show("Run-level fields (execution report / trace / DAG / BCO), per results folder",
     cov(RF, 'k', RFT, "select results_folder k, * from run", run_fields))

# params: per results folder
show("Params file fields, per results folder",
     cov(RF, 'k', RFT, "select r.results_folder k, p.* from run_param_wide p join run r using (run_id)",
         [c[0] for c in con.sql("describe run_param_wide").fetchall() if c[0] not in ('run_id',)][:40]))

TF = "select dir k, bytes from task"
TFT = "select count(*), sum(bytes) from task"
task_fields = ['name','process','module','tag','container','fusion_path','n_outputs','exitcode','folder_status','realtime_ms',
  'cpu_pct','mem_pct','peak_rss','peak_vmem','rchar','wchar','read_bytes','write_bytes','cpu_model','cache_sessions','cache_run_names']
show("Task-folder fields (.command.run / .exitcode / .command.trace / cache index)", cov(TF, 'k', TFT, "select dir k, * from task", task_fields))
show("Task-folder links", cov(TF, 'k', TFT, "select dir k, * from task_link", ['sessions','runs_via_cache','runs_via_trace']))
fus = [c[0] for c in con.sql("describe task_fusion").fetchall() if c[0] != 'dir']
show("Fusion trace.json fields", cov(TF, 'k', TFT, "select dir k, * from task_fusion", fus))
