"""Parse cached nf-co.re docs/output HTML into sections: doc_sections.parquet
columns: pipeline, doc_version, sec_order, level, anchor, title, parent_title, h2_title,
  paths       JSON list of documented paths (folders end in '/'), from "Output files" lists, "Output directory:" lines and
              folder lists ("<code>x/</code>: text"); path_desc is the per-path description (same order, '' if none);
              path_src has one letter per path: d = from an "Output files" box or "Output directory:" line, l = a plain list
  path_first  comma list of the first path components (lower case)
  paras       JSON list of the section's own paragraphs, as clean text (no parent or child text)
  description up to two clean sentences from paras (docs_text.summarize), or None when no paragraph is usable
  tree_names, mentions, url
"""
import gzip, os, re, glob, json, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # -I leaves the script's folder off the path
from bs4 import BeautifulSoup, NavigableString, Tag
import pandas as pd
from docs_text import to_parquet, clean_text, summarize
HERE = os.environ.get("SHOWCASE_CATALOG") or os.path.dirname(os.path.abspath(__file__))  # where this stage keeps its tables
CACHE = os.path.join(HERE, 'cache', 'docs_output')
HEAD = ['h1', 'h2', 'h3', 'h4', 'h5']


def norm_path(p):
    p = p.strip().strip('`').strip()
    p = re.sub(r'^(\./|results/|\$\{?params\.outdir\}?/|<outdir>/|outdir/|\{outdir\}/)', '', p, flags=re.I)
    return p


def text(el):
    return clean_text(el.get_text('') if isinstance(el, Tag) else str(el))


def li_own_desc(li, code):
    """Text of this list item without its nested lists and without its leading <code> path; separators removed.
    Paragraphs of a <details> inside the item are kept as separate lines."""
    parts, extra = [], []
    lead = ''.join(x.get_text('') if isinstance(x, Tag) else str(x) for x in code.previous_siblings
                   if getattr(x, 'name', None) not in ('ul', 'ol', 'details')) if code.parent is li else ''
    if lead.strip(): code = None  # the path is mid-sentence: keep it in the text
    for t in li.contents:
        if getattr(t, 'name', None) in ('ul', 'ol'): continue
        if t is code: continue
        if getattr(t, 'name', None) == 'details':
            extra += [clean_text(pp.get_text('')) for pp in t.find_all('p', recursive=False)]
            continue
        if code is not None and isinstance(t, Tag) and t.find(lambda x: x is code) is not None:  # <p><code>x/</code> text</p>
            parts.append(''.join(y.get_text('') if isinstance(y, Tag) else str(y) for y in t.contents if y is not code))
            continue
        parts.append(t.get_text('') if isinstance(t, Tag) else str(t))
    d = clean_text(''.join(parts))
    d = re.sub(r'^[\s:\-–—,]+', '', d)
    if not d and extra:
        return '\n'.join(x for x in extra if x)[:800]
    if not d:  # old style: "<code>.html</code>" followed by a nested list of plain sentences
        sub = li.find(['ul', 'ol'])
        if sub is not None:
            items = [x for x in sub.find_all('li', recursive=False) if x.find('code') is None]
            if items: d = clean_text(items[0].get_text(''))
    return d[:400]


def is_path(s):
    s = s.strip()
    return bool(s) and ' ' not in s and ',' not in s and not s.startswith('-') and len(s) < 200 and not s.startswith('http')


def list_paths(lst, base=''):
    """(path, desc) for every <li><code>…</code> in a (possibly nested) list; nested items get their parents' paths."""
    out = []
    for li in lst.find_all('li'):
        c = li.find('code')
        if c is None or c.find_parent('li') is not li: continue
        chain = [c.get_text()]
        par = li.find_parent('li')
        while par is not None and lst in par.parents:
            pc = par.find('code')
            if pc is not None and pc.find_parent('li') is par:
                pp_, cc_ = norm_path(pc.get_text()).strip('/').lower(), norm_path(chain[0]).strip('/').lower()
                if not (pp_ and cc_.startswith(pp_ + '/')): chain.insert(0, pc.get_text())
            par = par.find_parent('li')
        if not all(is_path(x) for x in chain): continue
        full = '/'.join(norm_path(x).strip('/') for x in chain if norm_path(x).strip('/'))
        if not full: continue
        if base and not full.lower().startswith(base.lower() + '/') and full.lower() != base.lower(): full = base + '/' + full
        d = li_own_desc(li, c)
        folderish = len(chain) == 1 and '.' not in full and '*' not in full and re.match(r'(?i)(this|the|it)? ?(directory|folder|contains)', d)
        sub = li.find(['ul', 'ol'])
        has_kids = sub is not None and sub.find('code') is not None  # an item with nested path items is a folder
        if chain[-1].strip().endswith('/') or full.lower() == base.lower() or folderish or has_kids: full = full.rstrip('/') + '/'
        out.append((full, d, len(chain)))
    # flat-list quirk: "<li>x/</li><li>*.tsv: …</li>" at one level means the files are inside x/
    tops = [e for e in out if e[2] == 1]
    dirs = [e for e in tops if e[0].endswith('/') and e[0].count('/') == 1]
    if len(dirs) == 1 and len(tops) > 1 and all('/' not in e[0] for e in tops if e is not dirs[0]):
        out = [(dirs[0][0] + e[0], e[1], 2) if (e[2] == 1 and e is not dirs[0]) else e for e in out]
    return [(pth, d) for pth, d, _ in out]


rows = []
for fn in sorted(glob.glob(os.path.join(CACHE, '*.html.gz'))):
    base_name = os.path.basename(fn)[:-8]
    pipeline, version = base_name.split('__', 1)
    soup = BeautifulSoup(gzip.open(fn).read().decode('utf-8', 'replace'), 'html.parser')
    heads = [h for h in soup.find_all(HEAD) if h.get('id') and h.find('a', href='#' + h.get('id'))]
    if not heads: continue
    stack = {}
    for order, h in enumerate(heads):
        lvl = int(h.name[1]); title = text(h)
        stack[lvl] = title
        for k in list(stack):
            if k > lvl: del stack[k]
        ent, paras, mentions, tree, dparas = [], [], [], [], []
        cur_dir = ''  # set by an "Output directory: x" line; lists that follow describe files in it
        for sib in h.next_siblings:
            if isinstance(sib, NavigableString): continue
            if sib.name in HEAD and sib.get('id'): break
            if sib.name == 'details':
                base = ''
                for pp in sib.find_all('p'):
                    if 'directory' in pp.get_text().lower() and pp.find('code') is not None:
                        base = norm_path(pp.find('code').get_text()).strip('/')
                        if base: ent.append((base + '/', '', 'd'))
                        break
                for lst in sib.find_all(['ul', 'ol']):
                    if lst.find_parent(['ul', 'ol']) is not None: continue
                    ent += [e + ('d',) for e in list_paths(lst, base)]
                for pp in sib.find_all('p'):  # prose inside the "Output files" box
                    if pp.find_parent(['li', 'summary']) is not None: continue
                    tx = text(pp)
                    if tx and len(tx) > 20 and not re.match(r'(?i)\W*output (directory|folder|files?)\b', tx): dparas.append(tx)
            elif sib.name == 'p':
                tx = text(sib)
                if re.match(r'(?i)\W*output (directory|folder|files?)\b', tx):
                    c = sib.find('code'); dtx = c.get_text() if c is not None else tx.split(':', 1)[-1]
                    b = norm_path(dtx.strip()).strip('/')
                    if b and ' ' not in b:
                        ent.append((b + '/', '', 'd')); cur_dir = b
                elif tx and not tx.startswith('!') and len(tx) > 20 and sib.find('img') is None:
                    paras.append(tx)
            elif sib.name in ('ul', 'ol'):
                ent += [e + ('d' if cur_dir else 'l',) for e in list_paths(sib, cur_dir)]
                if cur_dir:
                    plain = [clean_text(li.get_text('')) for li in sib.find_all('li', recursive=False) if li.find('code') is None]
                    plain = [x for x in plain if len(x) > 15]
                    if plain: ent.append((cur_dir + '/', '\n'.join(plain), 'd'))
            if sib.name == 'pre' or (hasattr(sib, 'find_all') and sib.find('pre') is not None):
                pres = [sib] if sib.name == 'pre' else sib.find_all('pre')
                for pre in pres:
                    for line in pre.get_text().splitlines():
                        m = re.match(r'^([\s│├└─|`+\-]*)([A-Za-z0-9_.<>{}\-]+)/?\s*$', line)
                        if m and ('─' in m.group(1) or '|' in m.group(1) or '`' in m.group(1)): tree.append(m.group(2))
            for c in sib.find_all('code') if hasattr(sib, 'find_all') else []:
                mentions.append(c.get_text())
        # keep the first description seen for each path
        seen, paths, pdesc, psrc = {}, [], [], []
        for p, d, src in ent:
            if p in seen:
                if d and not pdesc[seen[p]]: pdesc[seen[p]] = d
                if src == 'd': psrc[seen[p]] = 'd'
                continue
            seen[p] = len(paths); paths.append(p); pdesc.append(d); psrc.append(src)
        firsts = sorted({p.split('/')[0].lower() for p in paths if p and '/' in p})
        rows.append(dict(pipeline=pipeline, doc_version=version, sec_order=order, level=lvl, anchor=h.get('id'), title=title,
                         h2_title=stack.get(2), parent_title=stack.get(lvl - 1),
                         paths=json.dumps(paths), path_desc=json.dumps(pdesc), path_src=''.join(psrc), path_first=','.join(firsts),
                         paras=json.dumps((paras + dparas)[:8]), description=summarize(paras + dparas),
                         tree_names=','.join(sorted(set(t.lower() for t in tree)))[:5000],
                         mentions=json.dumps(sorted(set(m.strip() for m in mentions if '/' in m))[:200]),
                         url=f'https://nf-co.re/{pipeline}/{version}/docs/output#{h.get("id")}'))
df = pd.DataFrame(rows)
to_parquet(df, os.path.join(HERE, 'doc_sections.parquet'))
print(len(df), 'sections', df.groupby(['pipeline', 'doc_version']).ngroups, 'pages',
      round((df.path_first != '').mean(), 3), 'with paths', round(df.description.notna().mean(), 3), 'with clean prose')
