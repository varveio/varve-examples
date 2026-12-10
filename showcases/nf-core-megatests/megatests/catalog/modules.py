"""Flatten components.json:
  module_catalog.parquet/.csv : module -> description, keywords, tools (homepage, doi, license, biotools), EDAM (all terms used), n outputs
  module_outputs.parquet        : module, channel, pattern, regex, description, edam terms (one row per output file entry)
"""
import json, os, re, duckdb, pandas as pd
from docs_text import to_parquet
HERE = os.environ.get("SHOWCASE_CATALOG") or os.path.dirname(os.path.abspath(__file__))  # where this stage keeps its tables
C = json.load(open(os.path.join(HERE, '../ext/components.json')))

def glob_to_regex(p):
    """nextflow/glob pattern (with {a,b} braces, *, **, ?) -> anchored python regex string."""
    out, i, depth = [], 0, 0
    while i < len(p):
        ch = p[i]
        if ch == '*':
            if p[i:i+2] == '**':
                out.append('.*'); i += 2
                if i < len(p) and p[i] == '/': i += 1; out.append('(?:/)?')
                continue
            out.append('[^/]*')
        elif ch == '?': out.append('[^/]')
        elif ch == '{': out.append('(?:'); depth += 1
        elif ch == '}' and depth: out.append(')'); depth -= 1
        elif ch == ',' and depth: out.append('|')
        elif ch == '[':
            j = p.find(']', i)
            if j > i: out.append(p[i:j+1]); i = j + 1; continue
            out.append(re.escape(ch))
        else: out.append(re.escape(ch))
        i += 1
    out.extend(')' * depth)
    return '^' + ''.join(out) + '$'

def literal_len(p):
    return len(re.sub(r'[\*\?\{\},\[\]]', '', p))

def edam_terms(d):
    out = []
    for o in d.get('ontologies') or []:
        if isinstance(o, dict):
            for v in o.values():
                if isinstance(v, str) and 'edamontology' in v: out.append(v.rsplit('/', 1)[-1])
    return out

mods, outs = [], []
for comp_type in ('modules', 'subworkflows'):
    for m in C[comp_type]:
        meta = m.get('meta') or {}
        name = m['name']
        tools = []
        for t in meta.get('tools') or []:
            if isinstance(t, dict):
                for tn, tv in t.items():
                    tv = tv if isinstance(tv, dict) else {}
                    lic = tv.get('licence') or tv.get('license')
                    tools.append(dict(tool=tn, homepage=tv.get('homepage'), documentation=tv.get('documentation'),
                                      doi=tv.get('doi'), license=','.join(lic) if isinstance(lic, list) else lic,
                                      biotools=tv.get('identifier')))
        all_edam = []
        # outputs: new style dict(channel -> list of [ [meta, {file: spec}], ...] ) or old style list
        output = meta.get('output') or {}
        items = []
        if isinstance(output, dict):
            for ch, v in output.items():
                if isinstance(v, list):
                    for el in v:
                        els = el if isinstance(el, list) else [el]
                        for e in els:
                            if isinstance(e, dict):
                                for fk, spec in e.items(): items.append((ch, fk, spec))
                elif isinstance(v, dict):
                    items.append((ch, ch, v))
        elif isinstance(output, list):
            for e in output:
                if isinstance(e, dict):
                    for fk, spec in e.items(): items.append((fk, fk, spec))
        for ch, fk, spec in items:
            if not isinstance(spec, dict): continue
            if spec.get('type') not in ('file', 'directory', None): continue
            pat = spec.get('pattern')
            if not pat and spec.get('type') == 'directory': pat = fk
            if not pat or not isinstance(pat, str): continue
            ed = edam_terms(spec); all_edam += ed
            for pp in [pat]:
                if ch in ('versions',) or 'versions.yml' in pp: continue
                try:
                    rx = glob_to_regex(pp.strip().strip('"').strip("'")); re.compile(rx)
                except re.error:
                    continue
                outs.append(dict(component=name, component_type=comp_type[:-1], channel=ch, file_key=fk,
                                 pattern=pp, regex=rx, literal_len=literal_len(pp), ftype=spec.get('type'),
                                 description=(spec.get('description') or '').strip().replace('\n', ' '),
                                 edam=','.join(ed)))
        # input edam too (for module-level EDAM list)
        in_edam = []
        def walk(x):
            if isinstance(x, dict):
                if 'ontologies' in x: in_edam.extend(edam_terms(x))
                for v in x.values(): walk(v)
            elif isinstance(x, list):
                for v in x: walk(v)
        walk(meta.get('input'))
        mods.append(dict(component=name, component_type=comp_type[:-1], path=m.get('path'),
                         description=(meta.get('description') or '').strip().replace('\n', ' '),
                         keywords=','.join(k for k in (meta.get('keywords') or []) if isinstance(k, str)),
                         tools=','.join(t['tool'] for t in tools),
                         tool_homepage=next((t['homepage'] for t in tools if t['homepage']), None),
                         tool_documentation=next((t['documentation'] for t in tools if t['documentation']), None),
                         tool_doi=next((t['doi'] for t in tools if t['doi']), None),
                         tool_license=next((t['license'] for t in tools if t['license']), None),
                         biotools=next((t['biotools'] for t in tools if t['biotools']), None),
                         edam_output=','.join(sorted(set(all_edam))), edam_input=','.join(sorted(set(in_edam))),
                         subcomponents=','.join(meta.get('components') or []) if comp_type == 'subworkflows' else None,
                         n_output_patterns=sum(1 for o in outs if o['component'] == name)))
md = pd.DataFrame(mods); od = pd.DataFrame(outs)
to_parquet(md, os.path.join(HERE, 'module_catalog.parquet'))
to_parquet(od, os.path.join(HERE, 'module_outputs.parquet'))
c = duckdb.connect()
c.sql(f"copy (select * from read_parquet('{HERE}/module_catalog.parquet')) to '{HERE}/module_catalog.csv' (header)")
print(md.component_type.value_counts(), len(od), od.component.nunique())
print('modules with homepage', md.tool_homepage.notna().sum(), 'doi', md.tool_doi.notna().sum(), 'license', md.tool_license.notna().sum(),
      'biotools', md.biotools.notna().sum(), 'edam_out', (md.edam_output != '').sum())
print('output patterns with edam', (od.edam != '').mean())
