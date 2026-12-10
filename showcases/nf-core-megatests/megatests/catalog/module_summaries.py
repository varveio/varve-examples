"""Final joins/exports: module catalog for joins, task->module summary, kind x module, outdir doc coverage numbers."""
import duckdb, os
HERE = os.environ.get("SHOWCASE_CATALOG") or os.path.dirname(os.path.abspath(__file__))  # where this stage keeps its tables
con = duckdb.connect(os.path.join(HERE, 'b.duckdb'))
q = lambda s: print(con.sql(s))
# reusable module mapping: module -> description, homepage, keywords, EDAM (+ labels), doc url
con.sql("create or replace table edam_lab as select * from read_csv('%s/edam-format-labels.csv')" % HERE)
con.sql(f"""create or replace table module_map as
 with m as (select * from read_parquet('{HERE}/module_catalog.parquet') where component_type='module'),
 e as (select component, string_agg(distinct t||'='||coalesce(l.label,'?'), '; ') edam_output_labeled
       from (select component, unnest(string_split(edam_output, ',')) t from m where edam_output<>'') x
       left join edam_lab l on l.edam_id=x.t group by 1)
 select m.component module, m.description, m.keywords, m.tools, m.tool_homepage, m.tool_documentation, m.tool_doi, m.tool_license,
        m.biotools, m.edam_output, e.edam_output_labeled, m.edam_input,
        'https://nf-co.re/modules/'||m.component module_url, m.path module_meta_path
 from m left join e using(component)""")
con.sql(f"copy module_map to '{HERE}/module_map.parquet' (format parquet)")
con.sql(f"copy module_map to '{HERE}/module_map.csv' (header)")
# task -> module with catalog facts
con.sql(f"""create or replace table task_module_full as
 select t.*, m.description module_description, m.tool_homepage, m.keywords, m.edam_output, m.module_url
 from read_parquet('{HERE}/task_module_inferred.parquet') t left join module_map m using(module)""")
con.sql(f"copy task_module_full to '{HERE}/task_module_inferred_with_catalog.parquet' (format parquet)")
con.sql(f"copy task_module_full to '{HERE}/task_module_inferred_with_catalog.csv' (header)")
q("""select count(*) tasks, count(module) with_module, round(100.0*count(module)/count(*),1) pct,
     round(100.0*count(*) filter (where confidence in ('high','medium'))/count(*),1) pct_hm,
     round(100.0*sum(bytes) filter (where module is not null)/sum(bytes),1) pct_bytes_any,
     round(100.0*sum(bytes) filter (where confidence in ('high','medium'))/sum(bytes),1) pct_bytes_hm,
     count(distinct module) modules from task_module_full""")
con.sql(f"""copy (select pipeline, module, confidence, count(*) tasks, round(sum(bytes)/1e9,1) gb, any_value(tied_with) example_ties,
   any_value(module_description) description from task_module_full group by all order by gb desc) to '{HERE}/task_module_summary.csv' (header)""")
# kind x area summary (long form) and kind x inferred module (work, high/medium)
con.sql(f"""copy (select k.kind, d.data_kind, o.area, count(*) objects, sum(o.size) bytes
   from obj o join objkind k using(key) join kind_def d using(kind) group by all order by bytes desc) to '{HERE}/file_kinds_by_area.csv' (header)""")
con.sql("""create or replace table kind_module as
 select k.kind, t.module, count(*) objects, sum(o.size) bytes
 from obj o join objkind k using(key) join task_module_full t using(task_dir)
 where o.area='work' and t.confidence in ('high','medium') group by all""")
con.sql(f"""copy (select kind, string_agg(module||' ('||round(bytes/1e9,1)||' GB)', ', ' order by bytes desc) top_modules
   from (select *, row_number() over (partition by kind order by bytes desc) rn from kind_module) where rn<=4 group by kind)
   to '{HERE}/file_kind_top_modules.csv' (header)""")
con.close()
