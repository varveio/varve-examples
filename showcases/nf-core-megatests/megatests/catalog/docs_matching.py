"""Part 2: match first-level output dirs (below each outdir) to nf-co.re docs/output sections of the chosen doc version.

Order of rules (match_basis), first hit wins:
  exact-path          a section (listing at most 3 top-level folders) documents files directly in this folder
  folder-list         an index section lists this folder with its own one-line description (e.g. eager's "Output Files")
  shared-section      a section documenting more than 3 folders lists described files of this one (text from those files only)
  section-title       a heading has the folder's name (section prose only; never a parent's or child's text)
  subfolders          sections document only subfolders of this folder; described as the list of those subfolders
  aligner-placeholder the docs use <ALIGNER>/ and the folder is an aligner name
  sample-placeholder  the docs use <sample>/-style folders and this folder is a sample or flowcell of that run
  title-partial       a heading contains the folder name (low)
  path-component      the name is a deeper component of a documented path (low)
  module              not in the docs; the name matches an nf-core module (confidence 'module', no doc_description)
Confidence: high = exact-path/folder-list (or section-title backed by documented paths) with clean text; medium = other
documented matches with text; low = weak name matches. doc_description is clean prose (<= 2 sentences) or, when the prose
is unusable, built from the section's per-file "Output files" list; doc_files is that list summarized.
"""
import duckdb, os, re, json, sys
import pandas as pd
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from docs_text import to_parquet, clean_text, sentences, summarize
HERE = os.environ.get("SHOWCASE_CATALOG") or os.path.dirname(os.path.abspath(__file__))  # where this stage keeps its tables
con = duckdb.connect(os.path.join(HERE, 'b.duckdb'))
con.sql(f"create or replace table doc_sections as select * from read_parquet('{HERE}/doc_sections.parquet')")
# results-area outdir children; results objects outside any pipeline_info outdir use the run folder as outdir
con.sql(r"""create or replace table od_children as
 with x as (
   select pipeline, runfolder, size,
     coalesce(outdir, pipeline||'/'||runfolder) od,
     coalesce(relpath, substr(key, len(pipeline||'/'||runfolder)+2)) rp
   from obj where area='results')
 select pipeline, runfolder, od outdir, nullif(regexp_replace(od, '^[^/]+/[^/]+/?', ''),'') variant,
   case when rp like '%/%' then split_part(rp,'/',1) else '(root file)' end outdir_child,
   count(*) objects, sum(size) bytes
 from x group by all""")
con.sql("""create or replace table od_children as select o.*, d.doc_version, d.doc_basis
  from od_children o left join run_docver d using(pipeline, runfolder)""")

secs = con.sql("select * from doc_sections").df()
norm = lambda s: re.sub(r'[^a-z0-9]', '', (s or '').lower())
idx = {}
for (p, v), g in secs.groupby(['pipeline', 'doc_version']):
    recs = g.sort_values('sec_order').to_dict('records')
    for r in recs:
        for k in ('description', 'h2_title', 'tree_names', 'path_first'):
            if not isinstance(r.get(k), str) or not r.get(k): r[k] = None
        r['_pf_raw'] = [x for x in (r['path_first'] or '').split(',') if x]
        r['_pf'] = [norm(x) for x in r['_pf_raw']]
        r['_npf'] = len(set(r['_pf']))
        r['_ent'] = [(pth, d) for pth, d in zip(json.loads(r['paths']), json.loads(r['path_desc']))]
        src = r.get('path_src') if isinstance(r.get('path_src'), str) else ''
        r['_boxed'] = {norm(pth.split('/')[0]) for pth, c in zip(json.loads(r['paths']), src) if c == 'd'}  # from Output files boxes
        r['_tn'], r['_an'] = norm(r['title']), norm(r['anchor'])
    idx[(p, v)] = recs

ALIGNERS = {'bwa','bwamem','bwamem2','bowtie','bowtie2','chromap','star','star_salmon','star_rsem','hisat2','salmon','kallisto',
            'bismark','bismark_hisat','bwameth','minimap2','graphmap2','dragmap','sentieon','parabricks','bwa_mem','bwa-mem','bwa_mem2'}
SAMPLE_PH = re.compile(r'^[<{$\[][^>}\]]*(sample|group|id|name|patient|run|barcode|prefix|meta|flowcell)[^>}\]]*[>}\]]?$', re.I)
ALIGN_PH = re.compile(r'^[<{\[].*align.*[>}\]]$', re.I)
FLOWCELL = re.compile(r'^(\d{6}_[A-Z0-9]+_\d{3,4}_[A-Z0-9-]+|0{9}-[A-Z0-9]{5}|[A-Z0-9]{5,6}(?:[A-Z]{2}X[XY0-9]|XX|X[0-9Y]))$')

# ---------------------------------------------------------------- text helpers
def sentence_case(t):
    return t[:1].upper() + t[1:] if t and not re.match(r'[a-z]+[A-Z]', t) else t  # keep e.g. 'fastp', 'featureCounts'

def file_desc(d):
    """'If --save_trimmed is specified, FastQ files after trimming will be placed in this directory.' ->
       ('FastQ files after trimming', '--save_trimmed')"""
    d = clean_text(d)
    if not d: return None, None
    d = (sentences(d.split('\n')[0]) or [d])[0]
    d = re.sub(r'(?i)^(that|which)\s+(is|are)\s+', '', d)
    d = re.sub(r'(?i)^(that|which)\s+', '', d)
    flag = None
    if re.match(r'(?i)^\(optional\)\s*', d): d, flag = re.sub(r'(?i)^\(optional\)\s*', '', d), 'optional'
    if d.startswith('('): return None, flag
    m = re.match(r'(?i)^(?:only )?(?:if|when|with)\s+(.{0,140}?)\b(?:is|are|was)\s+(?:specified|set|provided|enabled|used|supplied|given|selected|'
                 r'true|turned on|run|requested|activated|chosen|skipped|not)\b[^,]*,?\s*', d)
    if m:
        f = re.search(r'--?[A-Za-z][\w-]*', m.group(1))
        flag = f.group(0) if f else 'optional'
        if flag != 'optional' and len(flag) < 4: flag = 'optional'
        d = d[m.end():]
    d = re.sub(r'(?i)[\s,]*(which )?(will be|are|is|get|gets|being) (placed|saved|written|stored|output|created|generated|found|put)'
               r'( in| to| into| within)? (this|the output|the|that) (directory|folder)\b', '', d)
    d = re.sub(r'(?i)\s+(in|within) (this|the) (directory|folder)\b', '', d)
    d = re.sub(r'\s*[.:;,]+$', '', d).strip()
    if len(d) < 4: return None, flag
    return sentence_case(d), flag

def files_summary(ents, maxlen=300, max_items=4):
    """ents: [(rel_path, desc)] below one folder -> 'BAM files sorted by coordinate (*.sorted.bam); ...' or None."""
    items = []
    for rel, d in ents:
        if not rel or not d: continue
        fd, flag = file_desc(d)
        if not fd or len(fd) > 160: continue
        depth = rel.rstrip('/').count('/')
        opt = '' if not flag else (' (optional)' if flag == 'optional' else f' (only with {flag})')
        items.append((depth, f"{fd} ({rel}){opt}"))
    if not items:  # no per-file text: name the documented files
        names = [rel for rel, _ in ents if rel and not rel.endswith('/') and re.search(r'[.*]', rel.split('/')[-1])]
        if not names: return None
        return ', '.join(names[:3]) + (f' and {len(names) - 3} more' if len(names) > 3 else '') + ' (no per-file descriptions)'
    items.sort(key=lambda t: t[0])  # files directly in the folder first
    out, n = [], 0
    for _, s in items:
        if len(out) >= max_items or len('; '.join(out + [s])) > maxlen: break
        out.append(s)
    if not out: return None
    rest = len(items) - len(out)
    return '; '.join(out) + (f'; and {rest} more' if rest else '')

def folder_ents(r, key):
    """Entries of section r inside the folder whose first path component satisfies key(raw first) -> [(rel, desc)]."""
    out = []
    for pth, d in r['_ent']:
        first, _, rest = pth.partition('/')
        if key(first): out.append((rest, d))
    return out

YOU = re.compile(r'(?i)\byou(r)?\b')
def prose(r):
    return r['description'] if isinstance(r['description'], str) and r['description'] else None

def best_text(r, files, fdesc=None):
    """Section prose; else the folder's own line in the docs; else the per-file list. Prose that talks to 'you' gives way
    to described files."""
    p = prose(r)
    fd = summarize([sentence_case(x) for x in fdesc.split('\n')]) if fdesc else None
    bare = files and files.endswith('(no per-file descriptions)')
    if p or fd: return p or fd
    if bare: return 'The docs list files named ' + files.replace(' (no per-file descriptions)', '') + '.'
    return files + '.' if files else None

def children(recs, r):
    """Direct subsections of r."""
    out = []
    for x in recs:
        if x['sec_order'] <= r['sec_order']: continue
        if x['level'] <= r['level']: break
        out.append(x)
    top = min((x['level'] for x in out), default=None)
    return [x for x in out if x['level'] == top]

def from_children(recs, r):
    """Text for a heading with no prose of its own: its only subsection's prose, or the list of its subsections."""
    ch = children(recs, r)
    if not ch: return None, None
    if len(ch) == 1 and prose(ch[0]):
        return prose(ch[0]), 'text from its only subsection'
    if sum(1 for x in ch if x['_pf']) * 2 < len(ch): return None, None  # subsections are not output steps (e.g. report plots)
    names = [x['title'] for x in ch]
    t = f"Holds the outputs of the steps the docs list under {r['title']}: {', '.join(names[:5])}" + \
        (f" and {len(names) - 5} more." if len(names) > 5 else '.')
    return t, 'lists its subsections'

def ph_label(k):
    m = re.match(r'^[<{\[$]+([^>}\]]+)[>}\]]*$', k)
    return f"one folder per {m.group(1).lower().replace('_', ' ').replace('-', ' ')}" if m else k + '/'

def h2_of(recs, r):
    return next((h for h in reversed([x for x in recs if x['sec_order'] <= r['sec_order']]) if h['level'] <= 2), r)

def sec_title(r):
    t = r['title']
    return t if r['level'] <= 2 or not r['h2_title'] or r['h2_title'] == t else f"{r['h2_title']} > {t}"

# ---------------------------------------------------------------- samples (from the harvest stage's tables, if present)
# meta.duckdb: $VARVE_META_DB, else ../harvest/meta.duckdb or ./meta.duckdb (first one that opens read-only)
META, m = None, None
for cand in [os.environ.get('VARVE_META_DB', ''), os.path.join(HERE, '..', 'harvest', 'meta.duckdb'), os.path.join(HERE, 'meta.duckdb')]:
    if not cand or not os.path.exists(cand): continue
    try:
        m = duckdb.connect(cand, read_only=True); META = cand; break
    except duckdb.IOException as e:
        print('WARNING: cannot open', cand, '-', str(e).splitlines()[0][:120])
BADTAG = re.compile(r'(?i)[\[\],]|\.(fa|fasta|fna|gz|vcf|bam|cram|bed|gtf|gff|txt|tsv|csv|img|dict|fai|json)$|index')
run_tags, pipe_tags, proc_names = {}, {}, {}
if m is not None:
    print('samples from', META)
    for rd, tag in m.execute("select distinct run_dir, tag from trace_task where tag is not null").fetchall():
        if BADTAG.search(tag) or len(tag) > 80: continue
        run_tags.setdefault(rd.rstrip('/'), set()).add(tag)
        pipe_tags.setdefault(rd.split('/')[0], set()).add(tag)
    for rd, s in m.execute("select distinct run_dir, sample from mqc_sources where sample is not null").fetchall():
        if BADTAG.search(s) or len(s) > 80: continue
        parts = rd.split('/')
        for k in range(2, len(parts)):  # every ancestor folder of the MultiQC data folder may be the outdir
            run_tags.setdefault('/'.join(parts[:k]), set()).add(s)
        pipe_tags.setdefault(parts[0], set()).add(s)
    for pp, proc in m.execute("""select distinct split_part(run_dir, '/', 1), process from trace_task where process is not null
                                 union select distinct split_part(run_dir, '/', 1), process from dag_process where process is not null""").fetchall():
        proc_names.setdefault(pp, set()).add(proc.split(':')[-1].lower())
    m.close()
else:
    print('WARNING: meta.duckdb not found; per-sample folders are matched only when they look like flowcell IDs')

# ---------------------------------------------------------------- nf-core modules
mods = {r[0]: r[1] for r in con.execute("select module, description from module_map").fetchall()}
used = {}
for p, mod, n in con.execute("""select pipeline, module, count(*) from task_mod where module is not null
                                and confidence in ('high','medium','ambiguous') group by all""").fetchall():
    used.setdefault(p, {})[mod] = n
GENERIC = {'merge', 'split', 'index', 'filter', 'stats', 'sort', 'view', 'convert', 'rename', 'validate', 'summary', 'reports',
           'plots', 'results', 'reference', 'genome', 'other', 'output', 'test', 'small', 'errors', 'warnings', 'databases', 'concat',
           'download', 'prepare', 'custom', 'preprocess', 'preprocessing', 'trimming', 'unmapped', 'mapped', 'documentation', 'cigar'}
def mod_desc(d):
    d = clean_text(re.sub(r'(?i)^deprecated\.?\s*(use [^.]*?instead\.?)?\s*', '', d or '')).strip('"\' ')
    if not d: return None
    ss, out = sentences(sentence_case(d)), []
    for x in ss[:2]:
        if out and len(' '.join(out + [x])) > 300: break
        out.append(x)
    t = ' '.join(out)
    return t.rstrip('.') + '.'
def mod_name(m):
    return m.replace('_', '/', 1)

def module_match(p, child):
    c0 = re.sub(r'[-_.]?v?\d+(\.\d+)+.*$', '', child.lower())
    vs = list(dict.fromkeys([c0.replace('-', '_'), c0.replace('-', ''), c0.replace('-', '').replace('_', '')]))
    if not c0 or c0 in GENERIC or len(c0) < 3: return None
    u = dict(used.get(p, {}))
    for pn in proc_names.get(p, set()) & mods.keys(): u.setdefault(pn, 0)  # processes named like a module
    for v in vs:
        if v in mods: return dict(module=mod_name(v), module_description=mod_desc(mods[v]), how=f'folder name = nf-core module {mod_name(v)}')
    for v in vs:
        if len(v) < 6: continue
        is_proc = v in proc_names.get(p, set())  # a process of this pipeline has this name
        tail = [m for m in mods if m.endswith('_' + v) and (m in u or is_proc)]
        if len(tail) > 1: tail = [m for m in tail if m in u]
        if len(tail) == 1:
            return dict(module=mod_name(tail[0]), module_description=mod_desc(mods[tail[0]]), how=f'folder name = last part of nf-core module {mod_name(tail[0])}')
    for v in vs:
        grp = sorted([m for m in mods if m.startswith(v + '_') and m in u], key=lambda m: -u[m])
        if grp:
            names = ', '.join(mod_name(m) for m in grp[:3]) + (f' and {len(grp) - 3} more' if len(grp) > 3 else '')
            d = (f"Probably outputs of the {v} steps; this pipeline's tasks used the nf-core module{'s' if len(grp) > 1 else ''} {names}"
                 + (f" ({mod_name(grp[0])}: {sentences(mod_desc(mods[grp[0]]))[0].rstrip('.')})." if len(grp) == 1 and mods.get(grp[0]) else '.'))
            return dict(module=', '.join(mod_name(m) for m in grp), module_description=d, how=f'folder name = tool of nf-core modules used by {p}')
    return None

# ---------------------------------------------------------------- docs matching
def pack(r, conf, basis, how, desc, files, **kw):
    return dict(confidence=conf, match_basis=basis, match_how=how, doc_section=sec_title(r), doc_anchor=r['anchor'],
                doc_description=desc, doc_files=files, doc_url=r['url'], **kw)

def docs_match(p, v, child):
    """Sample-independent part of the match, cached per (pipeline, doc version, folder name)."""
    recs = idx.get((p, v))
    if recs is None: return dict(confidence='no doc page')
    x = norm(child)
    if not x: return dict(confidence='none')
    is_x = lambda first: norm(first) == x
    P = [r for r in recs if x in r['_pf']]
    npath = len(P)
    # 1. sections documenting files in this folder (or the folder itself), at most 3 top-level folders per section
    cands, deep = [], []
    for r in P:
        ents = folder_ents(r, is_x)
        files_direct = [e for e in ents if e[0] and '/' not in e[0] and not e[0].endswith('/')]
        explicit = any(e[0] == '' for e in ents)
        fdesc = next((d for rel, d in ents if rel == '' and d), None)
        only = sum(1 for q in P if q['_npf'] <= 3) == 1
        listed_only = x not in r['_boxed'] and any(x in q['_boxed'] for q in P if q is not r)  # mentioned in a plain list
        if r['_npf'] <= 3 and not listed_only and (files_direct or (explicit and (fdesc or only))):
            files = files_summary(ents)
            text = best_text(r, files, fdesc)
            title_hit = r['_tn'] == x or r['_an'] == x
            cands.append(((text is None, x not in r['_boxed'], not files_direct, not title_hit, r['_npf'], -len(files_direct), r['level'], r['sec_order']),
                          'exact-path', r, text, files))
        elif fdesc:  # index section listing many folders, each with its own line of text
            t = summarize([sentence_case(y) for y in fdesc.split('\n')], maxlen=350)
            if t: cands.append(((False, True, True, True, 99, 0, r['level'], r['sec_order']), 'folder-list', r, t, files_summary(ents)))
        elif r['_npf'] <= 3 and not listed_only:
            deep.append(r)
        elif x in r['_boxed'] and files_direct:  # a box shared by many folders, with lines for files in this one
            files = files_summary(ents)
            if files and not files.endswith('(no per-file descriptions)'):
                cands.append(((False, False, False, True, 98, 0, r['level'], r['sec_order']), 'shared-section', r, files + '.', files))
    cands.sort(key=lambda c: c[0])
    best = next((c for c in cands if c[3]), None)
    if best:
        _, basis, r, text, files = best
        how = {'exact-path': 'section documents this folder', 'folder-list': 'index section lists this folder with a description',
               'shared-section': 'section shared by several folders lists files of this one'}[basis]
        return pack(r, 'medium' if basis == 'shared-section' else 'high', basis, how, text, files, n_sections_with_path=npath)
    # 2. heading with the folder's name
    H = [r for r in recs if r['level'] <= 4 and (r['_tn'] == x or r['_an'] == x)]
    Hp = [r for r in H if prose(r)]
    if Hp:
        r = Hp[0]
        files = files_summary(folder_ents(r, is_x))
        return pack(r, 'high' if deep or cands else 'medium', 'section-title', 'heading has the folder name', best_text(r, files),
                    files, n_sections_with_path=npath)
    # 3. only subfolders are documented: one section -> its text; several -> list the subfolders
    if deep:
        subs = {}
        for sct in deep:
            for rel, _ in folder_ents(sct, is_x):
                k = rel.split('/')[0]
                if k and rel != k: subs.setdefault(k, sct)
        owners = list(dict.fromkeys(id(v) for v in subs.values()))
        if len(owners) == 1:
            r = next(iter(subs.values()))
            files = files_summary(folder_ents(r, is_x))
            text = best_text(r, files)
            if text:
                return pack(r, 'high', 'exact-path', 'section documents this folder (its subfolders)', text, files, n_sections_with_path=npath)
        if subs:
            groups = {}
            for k, sc in subs.items(): groups.setdefault(sc['title'], []).append(k)
            items = []
            for t_, ks in groups.items():
                lab = ', '.join(ph_label(k) for k in ks)
                items.append(lab if len(ks) == 1 and norm(t_) == norm(ks[0]) else f"{lab} ({t_})")
            more = f" and {len(items) - 4} more" if len(items) > 4 else ''
            text = (f"Holds {items[0]}." if len(subs) == 1 else f"Holds {len(subs)} documented subfolders: {', '.join(items[:4])}{more}.")
            first = next(iter(subs.values()))
            h2s = {h2_of(recs, sc)['sec_order'] for sc in subs.values()}
            rep_ = h2_of(recs, first) if len(h2s) == 1 else first
            out = pack(rep_, 'medium', 'subfolders', 'docs describe its subfolders', text, None, n_sections_with_path=npath)
            if len(h2s) > 1: out['doc_section'] = None  # no single section covers it; the link goes to the first one
            return out
    # 3b. heading with the folder's name but no prose: its subsections
    for r in H:
        t, how = from_children(recs, r)
        if t: return pack(r, 'medium', 'section-title', 'heading has the folder name; ' + how, t, None, n_sections_with_path=npath)
    if cands:  # documented, but no usable text at all
        _, basis, r, _, _ = cands[0]
        return pack(r, 'low', basis, 'section documents this folder (no usable text)', None, None, n_sections_with_path=npath)
    # 4. <ALIGNER>/ placeholder
    if child.lower() in ALIGNERS:
        key = lambda first: bool(ALIGN_PH.match(first))
        A = [r for r in recs if r['_npf'] <= 3 and any(ALIGN_PH.match(f) for f in r['_pf_raw'])]
        A.sort(key=lambda r: (not any(e[0] and '/' not in e[0].rstrip('/') for e in folder_ents(r, key)), r['sec_order']))
        for r in A:
            files = files_summary(folder_ents(r, key))
            text = best_text(r, files)
            if text: return pack(r, 'medium', 'aligner-placeholder', 'docs use an <ALIGNER>/ folder', text, files, n_sections_with_path=npath)
    return None

def weak_match(p, v, child):
    recs = idx.get((p, v)) or []
    x = norm(child)
    def word_hit(title):
        w = [norm(t) for t in re.split(r'[\s/_\-&(),:]+', re.sub(r'^(Illumina|Nanopore|ONT|PacBio):\s*', '', title or '')) if norm(t)]
        if w and w[0].startswith(x): return True
        return any(''.join(w[:j]) == x for j in range(1, min(len(w), 4) + 1))  # the title starts with the name
    T = [r for r in recs if (len(x) >= 4 or (len(x) == 3 and child.isalpha())) and r['level'] <= 4 and word_hit(r['title'])]
    for r in T:
        if prose(r): return pack(r, 'low', 'title-partial', 'heading contains the folder name', prose(r), None)
        t, how = from_children(recs, r)
        if t: return pack(r, 'low', 'title-partial', 'heading contains the folder name; ' + how, t, None)
    if len(child) >= 3:
        found = []
        for r in recs:
            if r['_npf'] > 3: continue
            ents = []
            for pth, d in r['_ent']:
                comps = pth.rstrip('/').split('/')
                if child.lower() in [c.lower() for c in comps[1:]]:
                    i = [c.lower() for c in comps].index(child.lower(), 1)
                    ents.append(('/'.join(comps[i + 1:]) + ('/' if pth.endswith('/') and len(comps) > i + 1 else ''), d))
            if ents: found.append((-len(ents), r['sec_order'], r, ents))
        for _, _, r, ents in sorted(found, key=lambda t: t[:2]):
            files = files_summary(ents)
            fdesc = next((d for rel, d in ents if rel == '' and d), None)
            fd = summarize([sentence_case(y) for y in fdesc.split('\n')]) if fdesc else None
            text = fd or (files + '.' if files and not files.endswith('(no per-file descriptions)') else None)  # not the section's prose
            if text: return pack(r, 'low', 'path-component', 'name is a subfolder in a documented path', text, files)
    return None

def sample_match(p, v, child, outdir):
    recs = idx.get((p, v)) or []
    tags = run_tags.get(outdir)
    level = None
    if tags and child in tags: level = 'run'
    elif not tags and child in pipe_tags.get(p, set()): level = 'pipeline'
    fc = bool(FLOWCELL.match(child)) and re.search(r'\d', child) and re.search(r'[A-Z]', child)
    if not level and not fc: return None
    SP = [r for r in recs if r['_npf'] <= 3 and any(SAMPLE_PH.match(f) for f in r['_pf_raw'])]
    if fc and not level: SP = [r for r in SP if any(SAMPLE_PH.match(f) and re.search(r'(?i)flowcell|run', f) for f in r['_pf_raw'])]
    if not SP: return None
    top = min(SP, key=lambda r: (r['level'], r['sec_order']))
    ph = next(f for f in top['_pf_raw'] if SAMPLE_PH.match(f))
    what = 'flowcell' if (fc and not level) or re.search(r'(?i)flowcell', ph) else 'sample'
    files = files_summary(folder_ents(top, lambda f: f == ph))
    text = f"Results for {what} {child}; the docs describe this per-{what} folder as {ph}/ (section {top['title']})."
    src = 'in this run\'s task tags or MultiQC samples' if level == 'run' else (
          'in task tags of other runs of the pipeline' if level == 'pipeline' else 'looks like a flowcell ID')
    return pack(top, 'medium' if level == 'run' or (fc and not level) else 'low', 'sample-placeholder',
                f'per-{what} folder ({src}); docs use {ph}/', text, files)

od = con.sql("select pipeline, outdir, outdir_child, doc_version from od_children").df()
cache, res = {}, []
for r in od.itertuples():
    base = dict(pipeline=r.pipeline, outdir=r.outdir, outdir_child=r.outdir_child, doc_version=r.doc_version)
    if r.outdir_child == '(root file)':
        res.append(dict(base, confidence='n/a (files at outdir root)')); continue
    if not isinstance(r.doc_version, str):
        m = dict(confidence='not an nf-core pipeline / no doc')
    else:
        k = (r.pipeline, r.doc_version, r.outdir_child)
        if k not in cache: cache[k] = docs_match(*k)
        m = cache[k]
        if m is None:
            m = sample_match(r.pipeline, r.doc_version, r.outdir_child, r.outdir)
            if m is None:
                kw = ('weak',) + k
                if kw not in cache: cache[kw] = weak_match(*k)
                m = cache[kw]
            m = m or dict(confidence='none')
    if m.get('confidence') in ('none', 'no doc page', 'not an nf-core pipeline / no doc'):
        mm = module_match(r.pipeline, r.outdir_child)
        if mm:
            m = dict(m, confidence='module', match_basis='module', match_how=mm['how'], module=mm['module'],
                     module_description=mm['module_description'])
    res.append(dict(base, **m))
mt = pd.DataFrame(res)
for c in ['match_basis', 'match_how', 'doc_section', 'doc_anchor', 'doc_description', 'doc_files', 'doc_url', 'module', 'module_description']:
    if c not in mt: mt[c] = None
mt['match_basis'] = mt['match_basis'].fillna('none')
mt['n_sections_with_path'] = mt.get('n_sections_with_path', pd.Series(dtype=float))
to_parquet(mt, os.path.join(HERE, 'outdir_doc_match_by_version.parquet'))
con.sql(f"create or replace table od_match as select * from read_parquet('{HERE}/outdir_doc_match_by_version.parquet')")
con.sql("""create or replace table od_children_m as select o.*, m.confidence, m.match_how, m.doc_section, m.doc_anchor, m.doc_description, m.doc_url,
     m.doc_files, m.match_basis, m.module, m.module_description
  from od_children o left join od_match m on m.pipeline=o.pipeline and m.outdir=o.outdir and m.outdir_child=o.outdir_child""")
assert con.execute("select count(*) from od_children_m").fetchall() == con.execute("select count(*) from od_children").fetchall()
con.sql(f"copy od_children_m to '{HERE}/outdir_children_matched.parquet' (format parquet)")
# per pipeline x output dir summary (description from the byte-heaviest matched version)
con.sql("""create or replace table outdir_table as
 with best as (
   select *, row_number() over (partition by pipeline, outdir_child order by
        case confidence when 'high' then 0 when 'medium' then 1 when 'low' then 2 else 3 end, b desc) rn
   from (select pipeline, outdir_child, confidence, doc_section, doc_description, doc_url, doc_version, sum(bytes) b
         from od_children_m group by pipeline, outdir_child, confidence, doc_section, doc_description, doc_url, doc_version))
 select o.pipeline, o.outdir_child output_dir, sum(o.bytes) bytes, sum(o.objects) objects, count(*) folders,
   count(distinct o.runfolder) run_folders, b.doc_version best_doc_version, b.doc_section, b.doc_description, b.confidence, b.doc_url,
   round(100.0*sum(o.bytes) filter (where o.confidence in ('high','medium','low'))/nullif(sum(o.bytes),0),1) pct_bytes_matched_across_versions
 from od_children_m o join best b on b.pipeline=o.pipeline and b.outdir_child=o.outdir_child and b.rn=1
 group by o.pipeline, o.outdir_child, b.doc_version, b.doc_section, b.doc_description, b.confidence, b.doc_url order by bytes desc""")
con.sql(f"copy outdir_table to '{HERE}/outdir_doc_table.csv' (header)")
q = lambda s: print(con.sql(s))
q("""select coalesce(confidence,'(null)') confidence, count(*) rows_, round(sum(bytes)/1e12,3) tb, round(100*sum(bytes)/(select sum(bytes) from od_children_m),1) pct_bytes
     from od_children_m group by 1 order by tb desc""")
q("""select match_basis, confidence, count(*) n, count(doc_description) with_desc, count(doc_files) with_files
     from od_children_m where outdir_child <> '(root file)' group by all order by n desc""")
q("""select round(100*sum(bytes) filter (where confidence in ('high','medium','low') and doc_description is not null)/sum(bytes),1) pct_bytes_with_desc,
            round(100*sum(bytes) filter (where confidence='high' and doc_description is not null)/sum(bytes),1) pct_bytes_high_desc,
            round(100*sum(bytes) filter (where confidence in ('high','medium') and doc_description is not null)/sum(bytes),1) pct_hm
     from od_children_m""")
q("select count(*), count(distinct pipeline) from outdir_table")
con.close()
