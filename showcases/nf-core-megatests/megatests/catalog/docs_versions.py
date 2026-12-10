"""Assign each results run folder the nf-co.re doc version to use (own release, else closest release by date, else dev)."""
import duckdb, os
HERE = os.environ.get("SHOWCASE_CATALOG") or os.path.dirname(os.path.abspath(__file__))  # where this stage keeps its tables
con = duckdb.connect(os.path.join(HERE, 'b.duckdb'))
con.sql("""create or replace table run_docver as
 with r as (select * from runs_rel where area='results' and is_nfcore_pipeline),
 rel_ok as (select * from rel where tag_name<>'dev'),
 prev as (select r.pipeline, r.runfolder, max_by(l.tag_name, l.published_at) tag
          from r join rel_ok l on l.pipeline=r.pipeline and l.published_at::timestamptz <= r.first_mod
          where r.tag_name is null and r.run_kind<>'dev' group by all),
 nxt as (select r.pipeline, r.runfolder, min_by(l.tag_name, l.published_at) tag
          from r join rel_ok l on l.pipeline=r.pipeline and l.published_at::timestamptz > r.first_mod
          where r.tag_name is null and r.run_kind<>'dev' group by all)
 select r.pipeline, r.runfolder, r.bytes,
   coalesce(r.tag_name, case when r.run_kind='dev' then 'dev' end, prev.tag, nxt.tag, 'dev') doc_version,
   case when r.tag_name is not null then 'own release'
        when r.run_kind='dev' then 'dev docs'
        when prev.tag is not null then 'latest release before folder date (inferred)'
        when nxt.tag is not null then 'first release after folder date (inferred)'
        else 'dev docs (no release)' end doc_basis
 from r left join prev using(pipeline, runfolder) left join nxt using(pipeline, runfolder)""")
print(con.sql("select doc_basis, count(*), round(sum(bytes)/1e12,3) from run_docver group by 1"))
print(con.sql("select count(distinct pipeline||'/'||doc_version) from run_docver"))
con.sql(f"copy (select distinct pipeline, doc_version from run_docver order by 1,2) to '{HERE}/doc_versions_to_fetch.csv' (header)")
con.close()
