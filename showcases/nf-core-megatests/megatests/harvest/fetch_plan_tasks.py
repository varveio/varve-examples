"""Second-round download jobs: what each task ran, why failed tasks failed, every cache record.

Usage: python3 fetch_plan_tasks.py META_DB OUT_TSV
Needs: inv (metadata_files.py), task (run_task_tables.py).
- .command.sh of every task folder (the script the task ran; first 64 KB)
- the last 8 KB of .command.err and .command.log of tasks that failed or never wrote an exit code
- every .cache/<session>/<task hash> record not fetched yet (fetch.py skips keys already done)
About 51,000 requests and 150 MB at most.
"""
import sys
import duckdb

con = duckdb.connect(sys.argv[1], read_only=True)
rows = con.execute(r"""
  select 'command_sh' kind, key, size, '65535' rng from inv
   where regexp_matches(key, '/[0-9a-f]{2}/[0-9a-f]{30}/\.command\.sh$')
     and not regexp_matches(key, '/stage-[0-9a-f-]{36}/') and key not like '%/.fusion/v1/%'
  union all
  select 'command_err_tail', i.key, i.size, '-8192' from inv i join task t on i.key in (t.dir || '.command.err', t.dir || '.command.log')
   where t.folder_status in ('failed', 'started-no-exit') and i.size > 0
  union all
  select 'cache_entry', key, size, '' from inv where regexp_matches(key, '^\.cache/[^/]+/[0-9a-f]{32}$')
  order by 1, 2""").fetchall()
with open(sys.argv[2], "w") as out:
    for r in rows:
        out.write("\t".join(str(x) for x in r) + "\n")
print(len(rows), "jobs", file=sys.stderr)
