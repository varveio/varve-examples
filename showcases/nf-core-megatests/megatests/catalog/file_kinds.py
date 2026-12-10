"""Part 3: classify every object into a file kind (file_kind_rules.R) and summarize bytes/objects per kind x area."""
import duckdb, os, csv
from file_kind_rules import R, EDAM_CURATED
HERE = os.environ.get("SHOWCASE_CATALOG") or os.path.dirname(os.path.abspath(__file__))  # where this stage keeps its tables
con = duckdb.connect(os.path.join(HERE, 'b.duckdb'))
def lit(s): return "'" + s.replace("'", "''") + "'"
case = 'CASE ' + ' '.join(f"WHEN regexp_matches({'lf' if f=='n' else 'lower(key)'}, {lit(rx)}) THEN {lit(k)}" for k, g, f, rx, *_ in R) + " ELSE 'other' END"
con.sql("create or replace table kind_def as select * from (values " + ','.join(
    f"({lit(k)},{lit(g)},{lit(e) if e else 'NULL'},{lit(d) if d else 'NULL'},{lit(note)},{i})" for i, (k, g, f, rx, e, d, note) in enumerate(R)) +
    ") t(kind, data_kind, edam_format, edam_data, note, rule_order)")
con.sql("insert into kind_def values ('other','other',NULL,NULL,'unclassified',999)")
con.sql(f"create or replace table objkind as select key, {case} kind from obj")
el = {}
for r in csv.DictReader(open(os.path.join(HERE, 'edam-format-labels.csv'))): el[r['edam_id']] = r['label']
con.sql("create or replace table edam_lab as select * from read_csv('%s/edam-format-labels.csv')" % HERE)
con.sql(f"""create or replace table kind_summary as
 select d.data_kind, k.kind, d.edam_format, ef.label edam_format_label, d.edam_data, ed.label edam_data_label,
   d.edam_format in ({','.join(lit(x) for x in EDAM_CURATED)}) edam_curated_not_in_modules,
   count(*) objects, sum(o.size) bytes,
   sum(o.size) filter (where o.area='results') results_bytes, count(*) filter (where o.area='results') results_objects,
   sum(o.size) filter (where o.area='work') work_bytes, count(*) filter (where o.area='work') work_objects,
   sum(o.size) filter (where o.area='other') other_bytes, count(*) filter (where o.area='other') other_objects,
   any_value(o.fname) example, d.note
 from obj o join objkind k using(key) join kind_def d using(kind)
 left join edam_lab ef on ef.edam_id=d.edam_format left join edam_lab ed on ed.edam_id=d.edam_data
 group by all order by bytes desc""")
con.sql(f"copy kind_summary to '{HERE}/file_kinds_summary.csv' (header)")
print(con.sql("select data_kind, kind, objects, round(bytes/1e12,3) tb, round(results_bytes/1e12,3) r_tb, round(work_bytes/1e12,3) w_tb, edam_format, edam_data from kind_summary order by bytes desc").fetchall())
print(con.sql("""select round(100*sum(bytes) filter (where edam_format is not null or edam_data is not null)/sum(bytes),1) pct_bytes_edam,
  round(100*sum(objects) filter (where edam_format is not null or edam_data is not null)/sum(objects),1) pct_obj_edam,
  round(100*sum(bytes) filter (where (edam_format is not null and not edam_curated_not_in_modules) or edam_data is not null)/sum(bytes),1) pct_bytes_edam_from_modules,
  round(100*sum(bytes) filter (where kind not in ('other','no_extension','binary_other'))/sum(bytes),1) pct_bytes_classified
  from kind_summary"""))
con.close()
