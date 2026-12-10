"""Pull the error block out of cached execution reports. python3 -I report_errors.py RAW OUT.tsv"""
import html, os, re, sys
raw, out = sys.argv[1], sys.argv[2]
def text(s): return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s))).strip()
listed_path = os.environ.get("SHOWCASE_LISTED_KEYS")
listed = {line.rstrip("\n") for line in open(listed_path)} if listed_path and os.path.exists(listed_path) else None
with open(out, "w") as o:
    for line in open(os.path.join(raw, "index.tsv")):
        p = line.rstrip("\n").split("\t")
        if len(p) < 4 or p[0] != "execution_report" or p[3] != "ok": continue
        if listed is not None and p[1] not in listed: continue
        h = open(os.path.join(raw, p[2]), "rb").read().decode("utf-8", "replace")
        m = re.search(r'alert-danger.*?was: <code>([^<]*)</code>.*?<pre[^>]*>(.*?)</pre>', h, re.S)
        if not m: continue
        raw_err = html.unescape(m.group(2))
        proc = re.search(r"Error executing process > '([^']+)'", raw_err)
        first = next((l.strip() for l in raw_err.splitlines() if l.strip()), "")
        cause = re.search(r"Caused by:\s*\n\s*(.+)", raw_err)
        msg = (cause.group(1) if cause else first)[:300]
        if "hooks.slack" in msg or "hook_url" in msg: msg = "(withheld)"
        o.write("\t".join([p[1], text(m.group(1))[:20], proc.group(1) if proc else "", msg.replace("\t", " ")]) + "\n")
