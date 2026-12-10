import duckdb
def to_parquet(df, path):
    c = duckdb.connect()
    c.register('df_', df)
    c.sql(f"copy (select * from df_) to '{path}' (format parquet)")
    c.close()
def read_parquet(path):
    return duckdb.connect().sql(f"select * from read_parquet('{path}')").df()


# ---- plain-text helpers for nf-co.re docs text (used by docs_sections.py and docs_matching.py)
import re as _re

def clean_text(t):
    """Whitespace, markdown leftovers and spacing before punctuation, for text taken from docs HTML."""
    t = (t or '').replace(' ', ' ')
    t = _re.sub(r'!?\[([^\]]+)\]\(\s*[^)]*\)', r'\1', t)            # markdown links/images left in the HTML
    t = t.replace('`', '')
    t = _re.sub(r'(\{outdir\}|\$\{?params\.outdir\}?|<outdir>|\$outdir)/', '', t)
    t = _re.sub(r'\*\*([^*]+)\*\*', r'\1', t)
    t = _re.sub(r'\s+', ' ', t).strip()
    t = _re.sub(r'\s+([,.;:!?])(?=\s|$|[)\]])', r'\1', t)
    t = _re.sub(r'\s+([)\]])', r'\1', t)
    t = _re.sub(r'([(\[])\s+', r'\1', t)
    t = _re.sub(r'\.\s*\.(?!\.)', '.', t)
    return t

_ABBR = r'(?:e\.g|i\.e|etc|vs|cf|al|approx|Fig|fig|No|ca|resp|incl|esp|Inc|Ltd|v|ver|Dr|St|Mr|Ms)'

def sentences(t):
    """Split at '. ' / '? ' / '! ' followed by a capital letter (not after e.g./i.e./etc., not inside 'Trim Galore! ')."""
    out, start = [], 0
    for m in _re.finditer(r'[.?!]["\')\]]?\s+(?=["(\[]?[A-Z0-9])', t):
        end = m.start() + 1
        head = t[start:end]
        if _re.search(r'(?:^|[\s(])' + _ABBR + r'\.$', head) or _re.search(r'\b[A-Z]\.$', head):
            continue
        if head.endswith('!') and _re.search(r'(?i)galore!$|yahoo!$', head):
            continue
        out.append(t[start:m.end()].strip()); start = m.end()
    if t[start:].strip(): out.append(t[start:].strip())
    return out

BAD_OPEN = _re.compile(r'(?i)^(if|as|see|note|nb|n\.b\.|optionally|optional|only|this section|in this section|please|for (more|further|details|a detailed|full|information)|'
                       r'here|below|above|the following|these are the|you can|you will|when|unless|similarly|additionally|alternatively|'
                       r'also|in addition|however|otherwise|then|problem|solution|documentation|more information|further|tip|warning|'
                       r'it |they |its |their |click|to |an example|example)\b')
BOILER = _re.compile(r'(?i)(all paths are relative|the pipeline is built using|output of nf-core/\S+ (primarily )?(consists|provides)|'
                     r'this document describes|brief summary of where|directories listed below|the directories that are|'
                     r'created in the output directory|output directory specified|are (created|placed) in the (top-level )?(results|output) directory|'
                     r'will be created in|default directory structure|overview of the results|as follows$|pipeline overview|'
                     r'have been run through the pipeline|^the pipeline (consists|is composed)|steps:?$|^output files$|\b(is|are) (only )?(generated|created|produced|run|saved|output|present) (when|if|only)\b)')

def good_sentence(s):
    s = s.strip()
    if len(s) < 25 or s.endswith(':') or s.endswith(',') or not _re.match(r'"?[A-Za-z0-9]', s): return False
    if _re.fullmatch(r'[\w\-./+ ]+(, ?[\w\-./+ ]+)+( and [\w\-./+ ]+)?\.?', s) and len(s.split()) <= 10: return False  # bare list of names
    if BAD_OPEN.match(s) or BOILER.search(s): return False
    if _re.search(r'(?i)\b(below|following|above)\b\s*[.:]?$', s): return False
    if s.count('(') != s.count(')'): return False
    return _re.search(r'[.!?)]$', s) is not None or len(s.split()) >= 4

COND = _re.compile(r'(?i)^(?:optionally|by default|if|when|unless)\b[^,]{0,140}?(?:--[\w-]+|\b(?:is|are) (?:specified|set|provided|enabled|'
                   r'used|present|supplied|selected|run|requested|true|activated|chosen|given)\b)[^,]*,\s*|^optionally,?\s+')

def strip_condition(s):
    """'If --tools fastp is present, fastp will filter ...' -> 'fastp will filter ...' (None if nothing usable remains)."""
    m = COND.match(s)
    if not m: return s
    rest = s[m.end():]
    if _re.match(r'(?i)(you|your|the user|this|these|it|they|then|a |an )\b', rest): return None
    return rest[:1].upper() + rest[1:] if _re.match(r'[a-z]+ ', rest) and not _re.match(r'[a-z]+[A-Z0-9]', rest) and \
        rest.split(' ', 1)[0] not in ('fastp', 'bcftools', 'samtools', 'snpeff', 'odgi', 'ganon', 'mosdepth', 'featureCounts') else rest

def summarize(paras, maxlen=350, max_sent=2):
    """Up to two clean sentences from the first paragraph whose opening sentence is usable; None if none is.
    Only the first three paragraphs are tried: later ones are usually caveats, tips or plot notes."""
    for p in paras[:3]:
        p = _re.sub(r'(?i)^(description|summary|overview|purpose)\s*:\s*', '', clean_text(p))
        ss = sentences(p)
        if ss: ss[0] = strip_condition(ss[0]) or ''
        if not ss or not good_sentence(ss[0]): continue
        if len(ss[0]) > maxlen + 50: continue
        out = [ss[0]]
        for s in ss[1:max_sent]:
            if good_sentence(s) and not _re.match(r'(?i)(this|these|it|they)\b.*\b(plot|graph|figure|image|screenshot)\b', s) \
               and len(' '.join(out + [s])) <= maxlen:
                out.append(s)
            break
        t = ' '.join(out)
        if not t.endswith(('.', '!', '?')): t += '.'
        return t
    return None
