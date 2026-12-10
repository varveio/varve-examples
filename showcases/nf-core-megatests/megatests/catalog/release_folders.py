"""Part 1: join results-*/work-* run folders to nf-co.re releases by tag_sha."""
import duckdb, os
HERE = os.environ.get("SHOWCASE_CATALOG") or os.path.dirname(os.path.abspath(__file__))  # where this stage keeps its tables
con = duckdb.connect(os.path.join(HERE, 'b.duckdb'))
con.sql(f"create or replace table rel as select * from read_parquet('{HERE}/releases.parquet')")
con.sql(f"create or replace table pmeta as select * from read_parquet('{HERE}/pipelines_meta.parquet')")
con.sql("""create or replace table runs as
 select pipeline, area, runfolder, any_value(run_sha) run_sha, any_value(run_kind) run_kind,
        count(*) n_obj, sum(size) bytes, min(last_modified) first_mod, max(last_modified) last_mod,
        count(distinct outdir) n_outdirs, count(distinct task_dir) n_tasks
 from obj where area in ('results','work') group by all""")
con.sql("""create or replace table runs_rel as
 select r.*,
   l.tag_name, l.published_at, l.nextflow_version, l.nf_core_version, l.plugins, l.n_modules, l.n_subworkflows,
   (select string_agg(l2.pipeline||'@'||l2.tag_name, ';') from rel l2 where l2.tag_sha=r.run_sha and l2.pipeline<>r.pipeline) other_pipeline_tag,
   p.pipeline is not null as is_nfcore_pipeline, p.archived
 from runs r
 left join rel l on l.tag_sha=r.run_sha and l.pipeline=r.pipeline and l.tag_name<>'dev'
 left join pmeta p on p.pipeline=r.pipeline""")
con.sql(f"copy runs_rel to '{HERE}/runs_releases.csv' (header)")
con.sql(f"copy runs_rel to '{HERE}/runs_releases.parquet' (format parquet)")
q = lambda s: print(con.sql(s))
q("""select area, case when tag_name is not null then 'release' when run_kind='dev' then 'dev'
          when run_kind in ('sha','sha+suffix') then 'sha not a release' else 'other' end cls,
     count(*) folders, count(distinct pipeline) pipelines, round(sum(bytes)/1e12,3) tb, sum(n_obj) objs
     from runs_rel group by all order by all""")
q("""select run_kind, tag_name is not null rel, count(*), round(sum(bytes)/1e12,3) tb from runs_rel where area='results' group by all order by all""")
q("select count(distinct run_sha) shas, count(distinct pipeline||run_sha) from runs_rel where tag_name is not null")
con.close()
