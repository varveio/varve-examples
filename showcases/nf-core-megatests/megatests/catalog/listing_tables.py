"""Build the parsed object table `obj` in WORK/catalog/b.duckdb from the 2026-12-06 inventory.

Columns: key,size,last_modified,storage_class,pipeline,area,runfolder,run_sha,run_kind,
outdir,variant,outdir_child,relpath,fname,ext,task_dir,task_rel,profile
"""
import duckdb, os
HERE = os.environ.get("SHOWCASE_CATALOG") or os.path.dirname(os.path.abspath(__file__))  # where this stage keeps its tables
con = duckdb.connect(os.path.join(HERE, 'b.duckdb'))
con.sql("set threads=4")
con.sql("create or replace view inv as select * from read_parquet('%s/../listing/*.parquet')" % HERE)

# outdirs = every folder with its own pipeline_info/ (non-work); nested allowed
con.sql("""create or replace table outdirs as
  select distinct regexp_extract(key,'^(.*)/pipeline_info/',1) od from inv
  where key like '%/pipeline_info/%' and key not like 'work/%'""")
# the greedy regex can catch nested pipeline_info dirs inside a pipeline_info; also add non-greedy
con.sql("""insert into outdirs select distinct regexp_extract(key,'^(.*?)/pipeline_info/',1) from inv
  where key like '%/pipeline_info/%' and key not like 'work/%'""")
con.sql("create or replace table outdirs as select distinct od from outdirs where od<>'' and od not like '%/pipeline_info%'")
print(con.sql("select count(*) from outdirs"))

con.sql(r"""
create or replace table obj as
with b as (
  select key, size, last_modified, storage_class,
         string_split(key,'/') parts
  from inv
), c as (
  select *,
    parts[1] s1, parts[2] s2, parts[3] s3, len(parts) np
  from b
), d as (
  select c.*,
    case when s1='work' then 'work'
         when np>=3 and s2 like 'results%' then 'results'
         else 'other' end area,
    case when s1='work' then s2 else s1 end pipeline,
    case when s1='work' then s3 when np>=3 then s2 end runfolder
  from c
)
select d.* exclude(parts,s1,s2,s3),
  nullif(regexp_extract(runfolder,'([0-9a-f]{40})',1),'') run_sha,
  case when runfolder is null then null
       when regexp_matches(runfolder,'^(results|work)-[0-9a-f]{40}$') then 'sha'
       when runfolder in ('results-dev','work-dev') then 'dev'
       when regexp_matches(runfolder,'[0-9a-f]{40}') then 'sha+suffix'
       else 'other' end run_kind,
  parts[np] fname
from d
""")
# longest outdir prefix (depth up to 8)
con.sql("""create or replace table pref as
  with k as (select key, string_split(key,'/') p from obj where area<>'work'
             and split_part(key,'/',1) in (select distinct split_part(od,'/',1) from outdirs)),
  c as (select key, array_to_string(list_slice(p,1,d::int),'/') pre
        from (select key, p, unnest(generate_series(1, least(len(p)-1, 8))) d from k))
  select c.key, max_by(c.pre, len(c.pre)) outdir from c join outdirs x on x.od=c.pre group by c.key""")
con.sql("""create or replace table obj as
  select o.*, p.outdir from obj o left join pref p using(key)""")
con.sql(r"""create or replace table obj as
 select *,
   case when outdir is not null then substr(key, len(outdir)+2) end relpath,
   case when outdir is not null and area='results' then
        nullif(regexp_replace(outdir, '^[^/]+/[^/]+/?', ''),'') end variant
 from obj""")
con.sql(r"""create or replace table obj as
 select *,
   case when relpath is null then null
        when relpath like '%/%' then split_part(relpath,'/',1)
        else '(root file)' end outdir_child,
   regexp_extract(key, '^(work/[^/]+/[^/]+/(?:[^/]+/)*?[0-9a-f]{2}/[0-9a-f]{30})/', 1) task_dir0,
   lower(fname) lf
 from obj""")
con.sql(r"""create or replace table obj as
 select * exclude(task_dir0),
   nullif(task_dir0,'') task_dir,
   case when task_dir0<>'' then substr(key, len(task_dir0)+2) end task_rel,
   case when task_dir0<>'' then nullif(regexp_extract(task_dir0,'^work/[^/]+/[^/]+/(.*)/[0-9a-f]{2}/[0-9a-f]{30}$',1),'') end profile,
   -- extension: last 1-2 suffixes, compressing .gz/.bz2/.zst/.tbi/.csi/.bai etc. handled later
   case when lf like '.%' and lf not like '%.%.%' then lf
        when regexp_matches(lf, '\.(gz|bz2|zst|xz|zip|tbi|csi|bai|crai|fai|gzi)$') and regexp_matches(lf,'\.[^./]+\.[^./]+$')
          then regexp_extract(lf, '(\.[^./]+\.[^./]+)$', 1)
        else coalesce(nullif(regexp_extract(lf, '(\.[^./]+)$', 1),''), '(none)') end ext
 from obj""")
print(con.sql("select area, run_kind, count(*), round(sum(size)/1e12,3) tb from obj group by all order by all"))
print(con.sql("select count(*) n, count(task_dir) in_task, count(distinct task_dir) tasks from obj where area='work'"))
print(con.sql("select count(*), round(sum(size)/1e12,3) from obj where area='results' and outdir is null"))
con.close()
