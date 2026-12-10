"""Flatten pipelines.json -> releases.parquet / pipelines_meta.parquet (one row per pipeline x release)."""
import json, os, pandas as pd
HERE = os.environ.get("SHOWCASE_CATALOG") or os.path.dirname(os.path.abspath(__file__))  # where this stage keeps its tables
P = json.load(open(os.path.join(HERE, '../ext/pipelines.json')))['remote_workflows']
rows, prow = [], []
for p in P:
    prow.append(dict(pipeline=p['name'], description=p.get('description'), topics=','.join(p.get('topics') or []),
                     archived=p.get('archived'), homepage=p.get('homepage'), created_at=p.get('created_at'),
                     n_releases=len([r for r in p['releases'] if r['tag_name'] != 'dev'])))
    for r in p['releases']:
        comp = r.get('components') or {}
        rows.append(dict(pipeline=p['name'], tag_name=r['tag_name'], tag_sha=r.get('tag_sha'),
                         published_at=r.get('published_at'), nextflow_version=r.get('nextflow_version'),
                         nf_core_version=r.get('nf_core_version'),
                         plugins=','.join(r.get('plugins') or []),
                         n_modules=len(comp.get('modules') or []),
                         modules=','.join(sorted(m if isinstance(m, str) else json.dumps(m) for m in (comp.get('modules') or []))),
                         n_subworkflows=len(comp.get('subworkflows') or []),
                         subworkflows=','.join(sorted(m if isinstance(m, str) else json.dumps(m) for m in (comp.get('subworkflows') or []))),
                         doc_files=','.join(r.get('doc_files') or []), has_schema=r.get('has_schema')))
rel = pd.DataFrame(rows); pm = pd.DataFrame(prow)
from docs_text import to_parquet; to_parquet(rel, os.path.join(HERE, "releases.parquet"))
to_parquet(pm, os.path.join(HERE, "pipelines_meta.parquet"))
print(len(pm), 'pipelines', len(rel), 'release rows', rel.tag_sha.nunique(), 'distinct shas')
print(rel[rel.tag_name != 'dev'].groupby('pipeline').size().describe())
