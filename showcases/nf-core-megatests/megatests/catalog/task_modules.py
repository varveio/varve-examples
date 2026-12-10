"""Part 4: infer the producing nf-core module of every work task folder from its output file names,
using module output `pattern`s (components.json). INFERENCE ONLY (no .command.* read).
Candidate modules = modules nf-co.re lists for the work folder's release (or union over the pipeline's releases).
Fallback for unmatched tasks: all nf-core modules, but only specific patterns (literal length >= 8).
Writes task_module_inferred.parquet, module_catalog_join.parquet/.csv
"""
import duckdb, os, re, collections, multiprocessing as mp
import pandas as pd
from docs_text import to_parquet
HERE = os.environ.get("SHOWCASE_CATALOG") or os.path.dirname(os.path.abspath(__file__))  # where this stage keeps its tables

def glob_to_regex(p):
    p = re.sub(r'\$\{[^}]*\}|\$[A-Za-z_][A-Za-z0-9_.]*', '*', p.strip().strip('"\''))
    out, i, depth = [], 0, 0
    while i < len(p):
        ch = p[i]
        if ch == '*':
            if p[i:i+2] == '**':
                out.append('.*'); i += 2; continue
            out.append('[^/]*')
        elif ch == '?': out.append('[^/]')
        elif ch == '{': out.append('(?:'); depth += 1
        elif ch == '}' and depth: out.append(')'); depth -= 1
        elif ch == ',' and depth: out.append('|')
        else: out.append(re.escape(ch))
        i += 1
    out.extend(')' * depth)
    return '^' + ''.join(out) + '/?$'

def lit_len(p):
    p = re.sub(r'\$\{[^}]*\}|\$[A-Za-z_][A-Za-z0-9_.]*', '', p)
    return len(re.sub(r'[\*\?\{\},\[\]\s]', '', p))

con = duckdb.connect(os.path.join(HERE, 'b.duckdb'))
mo = con.sql(f"select component, channel, pattern from read_parquet('{HERE}/module_outputs.parquet') where component_type='module'").df()
MODS = collections.defaultdict(list)
for r in mo.itertuples():
    pat = r.pattern.strip()
    L = lit_len(pat)
    if L < 2: continue
    try: rx = re.compile(glob_to_regex(pat), re.I)
    except re.error: continue
    MODS[r.component].append((r.channel, rx, L, '/' in pat.strip('/')))
NCH = {m: len({c for c, *_ in v}) for m, v in MODS.items()}
rel = con.sql(f"select pipeline, tag_name, tag_sha, modules from read_parquet('{HERE}/releases.parquet')").df()
by_sha = {(r.pipeline, r.tag_sha): set(filter(None, (r.modules or '').split(','))) for r in rel.itertuples() if r.tag_name != 'dev'}
union = collections.defaultdict(set)
for r in rel.itertuples(): union[r.pipeline] |= set(filter(None, (r.modules or '').split(',')))

# Files in task folders, without Nextflow's and Fusion's own helpers.
con.sql("""create or replace table task_files as
 select o.pipeline, o.runfolder, o.profile, o.task_dir, o.task_rel, o.fname, o.size, k.kind
 from obj o join objkind k using(key)
 where o.area='work' and o.task_dir is not null
   and k.kind not in ('fusion_fs_helper','nf_task_helper','folder_marker','versions_yml','scratch_temp')""")
tf = con.sql("""select pipeline, runfolder, task_dir, task_rel, size from task_files""").df()
tasks_all = con.sql("""select pipeline, runfolder, task_dir, sum(size) bytes, count(*) n_obj from obj
   where area='work' and task_dir is not null group by all""").df()

def score_task(names, cands, min_lit=0):
    """names: list of task_rel strings. returns list of (score, module, coverage, chans, maxlit)"""
    n = len(names)
    out = []
    probes = []
    for t in names:
        parts = t.split('/')
        probes.append((parts[-1], parts[0], [ '/'.join(parts[:k]) for k in range(1, len(parts)+1)]))
    for m in cands:
        pats = MODS.get(m)
        if not pats: continue
        matched, chans, maxlit, specsum = 0, set(), 0, 0.0
        for base, first, prefixes in probes:
            best = 0
            for ch, rx, L, has_slash in pats:
                if L < min_lit: continue
                ok = any(rx.match(p) for p in prefixes) if has_slash else (rx.match(base) or rx.match(first))
                if ok:
                    chans.add(ch); maxlit = max(maxlit, L); best = max(best, L)
            if best:
                matched += 1; specsum += min(best, 25) / 25
        if matched:
            cov = matched / n; spec = specsum / matched
            out.append((round(cov * (0.5 + 0.5 * spec) + 0.02 * min(len(chans), 5), 6), m, cov, len(chans), maxlit, round(cov * (0.5 + 0.5 * spec), 4)))
    out.sort(reverse=True)
    return out

def work(args):
    key, rows = args
    pipeline, runfolder = key
    sha = re.search(r'[0-9a-f]{40}', runfolder)
    cands = by_sha.get((pipeline, sha.group(0))) if sha else None
    basis = 'release modules' if cands else 'union of pipeline release modules'
    cands = cands or union.get(pipeline, set())
    res = []
    for task_dir, items in rows:
        # drop Fusion symlink stubs of staged inputs (tiny objects) when real outputs exist
        real = [t for t, sz in items if sz is None or sz >= 400]
        stubs = len(items) - len(real)
        names = real if real else [t for t, sz in items]
        # cap: shallow paths first, distinct
        names = sorted(set(names), key=lambda s: (s.count('/'), s))[:80]
        sc = score_task(names, cands) if cands else []
        how = basis
        if not sc or sc[0][2] < 0.34:
            sc2 = score_task(names, list(MODS), min_lit=8)
            if sc2 and sc2[0][2] >= 0.5 and (not sc or sc2[0][0] > sc[0][0] + 0.2):
                sc, how = sc2, 'all nf-core modules (specific patterns)'
        if not sc:
            res.append(dict(task_dir=task_dir, module=None, confidence='none', candidates_basis=how, n_files=len(names), n_stub_inputs=stubs)); continue
        top = sc[0]; ties = [s[1] for s in sc[1:] if s[5] == top[5]][:6]
        second = sc[1][0] if len(sc) > 1 else 0
        if ties: conf = 'ambiguous'
        else: conf = 'high' if top[2] >= 0.8 and top[4] >= 10 else ('medium' if top[2] >= 0.5 else 'low')
        res.append(dict(task_dir=task_dir, module=top[1], confidence=conf, candidates_basis=how, n_files=len(names), n_stub_inputs=stubs,
                        coverage=round(top[2], 3), channels_hit=top[3], max_pattern_literal=top[4], score=round(top[0], 3),
                        runner_up=sc[1][1] if len(sc) > 1 else None, runner_up_score=round(second, 3), tied_with=','.join(ties) or None))
    return res

if __name__ == '__main__':
    groups = collections.defaultdict(lambda: collections.defaultdict(list))
    for r in tf.itertuples(index=False):
        groups[(r.pipeline, r.runfolder)][r.task_dir].append((r.task_rel, r.size))
    jobs = []
    for k, d in groups.items():
        items = list(d.items())
        for i in range(0, len(items), 300): jobs.append((k, items[i:i+300]))
    with mp.Pool(4) as pool:
        out = [x for chunk in pool.imap_unordered(work, jobs) for x in chunk]
    res = pd.DataFrame(out)
    res = tasks_all.merge(res, on='task_dir', how='left')
    res['confidence'] = res['confidence'].fillna('no output files (helpers only)')
    to_parquet(res, os.path.join(HERE, 'task_module_inferred.parquet'))
    con.sql(f"create or replace table task_mod as select * from read_parquet('{HERE}/task_module_inferred.parquet')")
    print(con.sql("""select confidence, count(*) tasks, round(100.0*count(*)/sum(count(*)) over(),1) pct_tasks,
        round(sum(bytes)/1e12,3) tb, round(100.0*sum(bytes)/sum(sum(bytes)) over(),1) pct_bytes from task_mod group by 1 order by tasks desc"""))
    print(con.sql("select candidates_basis, count(*) from task_mod group by 1"))
    print(con.sql("select pipeline, module, confidence, count(*) n, round(sum(bytes)/1e9,1) gb from task_mod group by all order by gb desc limit 40").fetchall())
