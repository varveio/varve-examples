"""Part 1 detail tables: per release folder what nf-co.re publishes; distributions; comparison with an earlier lisdy."""
import duckdb, os
HERE = os.environ.get("SHOWCASE_CATALOG") or os.path.dirname(os.path.abspath(__file__))  # where this stage keeps its tables
con = duckdb.connect(os.path.join(HERE, 'b.duckdb'))
q = lambda s: con.sql(s)
con.sql("""create or replace table release_folders as
 select r.pipeline, r.area, r.runfolder, r.tag_name, r.published_at, r.nextflow_version, r.nf_core_version, r.plugins,
        r.n_modules, r.n_subworkflows, r.bytes, r.n_obj, r.first_mod, r.last_mod,
        date_diff('day', r.published_at::timestamptz, r.first_mod) days_publish_to_first_write,
        'https://nf-co.re/'||r.pipeline||'/'||r.tag_name||'/' release_url,
        'https://nf-co.re/'||r.pipeline||'/'||r.tag_name||'/docs/output' output_doc_url
 from runs_rel r where r.tag_name is not null""")
con.sql(f"copy release_folders to '{HERE}/release_folders.csv' (header)")
out = {}
out['summary'] = q("""select area, case when tag_name is not null then 'nf-co.re release (tag_sha)'
          when run_kind='dev' then 'dev' when run_kind='sha' then 'commit, not a release'
          when run_kind='sha+suffix' then 'commit+suffix (variant name), not a release' else 'other name' end cls,
     count(*) folders, count(distinct pipeline) pipelines, round(sum(bytes)/1e12,2) tb, sum(n_obj) objects
     from runs_rel group by all order by area, tb desc""").df()
out['nf'] = q("""select coalesce(nextflow_version,'(none)') nextflow_version, count(*) folders, round(sum(bytes)/1e12,2) tb
     from release_folders where area='results' group by 1 order by tb desc""").df()
out['plugins'] = q("""select coalesce(nullif(regexp_replace(plugins,'@[^,]*','','g'),''),'(none)') plugin_set, count(*) folders, round(sum(bytes)/1e12,2) tb
     from release_folders where area='results' group by 1 order by tb desc""").df()
out['lag'] = q("""select case when days_publish_to_first_write < -1 then 'written before release published'
       when days_publish_to_first_write <= 2 then 'within 2 days' when days_publish_to_first_write <= 30 then '3-30 days'
       else '>30 days later (re-run)' end lag, count(*) folders, round(sum(bytes)/1e12,2) tb
     from release_folders where area='results' group by 1 order by folders desc""").df()
out['tags_without'] = q("""select count(*) release_tags, count(*) filter (where not exists (select 1 from runs_rel r where r.run_sha=l.tag_sha and r.area='results')) without_results_folder
     from rel l where tag_name<>'dev' and pipeline in (select distinct pipeline from runs_rel where area='results')""").df()
out['top'] = q("""select pipeline, tag_name, left(published_at,10) published, nextflow_version, n_modules, plugins, round(bytes/1e9,1) gb
     from release_folders where area='results' order by bytes desc limit 25""").df()
out['work'] = q("""select pipeline, runfolder, coalesce(tag_name, run_kind) release_or_kind, round(bytes/1e12,3) tb, n_tasks
     from runs_rel where area='work' order by bytes desc""").df()
for k, v in out.items(): print(k); print(v.to_string(index=False)[:4000])
