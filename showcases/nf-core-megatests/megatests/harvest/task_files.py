"""Parse task-folder files and the Nextflow cloud cache into DuckDB.

Usage: python3 -I task_files.py RAW_DIR META_DB
Tables (dir = task folder key prefix ending in '/'):
  task_run(dir, name, process, module, tag, container, nxf_chdir, fusion_path, n_outputs, outputs)
  task_trace(dir, + every key of .command.trace as columns)
  task_exit(dir, exitcode)
  task_fusion(dir, flattened fields of .fusion/trace.json)  + task_fusion_kv(dir, path, value)
  task_versions(dir, process, tool, version)
  cache_index(key, session, run_name, n_records, flag_cached, trailing)  + cache_index_rec(session, run_name, pos, hash, cached)
  cache_entry(key, session, hash, + decoded TraceRecord fields, ctx, refcount, error)
  fusion_metrics(key, metric, n)    command_env(key, text)
  task_script(dir, bytes, text): .command.sh    task_err(dir, file, text): tail of .command.err/.log
Downloaded files are untrusted data: parsed only, never executed.
"""
import collections
import gzip
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import duckdb  # noqa: E402
from raw_files import iter_raw, write_table  # noqa: E402
from cloud_cache import Reader, decode_context, decode_entry, decode_index  # noqa: E402

raw, db = sys.argv[1], sys.argv[2]
T = collections.defaultdict(list)


def tdir(key):
    m = re.match(r"^(.*?/[0-9a-f]{2}/[0-9a-f]{30}/)", key)
    return m.group(1) if m else key.rsplit("/", 1)[0] + "/"


def command_run(key, data):
    h = data.decode("utf-8", "replace")
    name = (re.search(r"""^### name: ['"](.*)['"]$""", h, re.M)
            or re.search(r"^# NEXTFLOW TASK: (.*)$", h, re.M))  # pre-2022 header
    cont = re.search(r"""^### container: ['"](.*)['"]$""", h, re.M)
    chdir = re.search(r"^NXF_CHDIR=(\S+)", h, re.M)
    outs = re.findall(r"""^### - ['"](.*)['"]$""", h, re.M)
    full = name.group(1) if name else None
    m = re.match(r"(.+?)(?: \((.*)\))?$", full or "")
    proc = m.group(1) if m and full else None
    T["task_run"].append((tdir(key), full, proc, proc.rsplit(":", 1)[-1] if proc else None, m.group(2) if m and full else None,
                          cont.group(1) if cont else None, chdir.group(1) if chdir else None,
                          bool(chdir and chdir.group(1).startswith("/fusion/")), len(outs), "; ".join(outs)[:1000],
                          "### ..." in h))


TRACE_FIELDS = ["realtime", "%cpu", "cpu_model", "rchar", "wchar", "syscr", "syscw", "read_bytes", "write_bytes",
                "%mem", "vmem", "rss", "peak_vmem", "peak_rss", "vol_ctxt", "inv_ctxt", "nextflow.trace"]


def command_trace(key, data):
    kv = {}
    lines = data.decode("utf-8", "replace").splitlines()
    for line in lines:
        k, sep, v = line.partition("=")
        if sep:
            kv[k.strip()] = v.strip()
    version = lines[0].strip() if lines else None
    for k in kv:
        if k not in TRACE_FIELDS:
            T["task_trace_extra"].append((tdir(key), k, kv[k]))
    T["task_trace"].append((tdir(key), version, *[kv.get(f) for f in TRACE_FIELDS[:-1]]))


def exitcode(key, data):
    s = data.decode("utf-8", "replace").strip()
    T["task_exit"].append((tdir(key), s, int(s) if re.fullmatch(r"-?\d+", s) else None))


def flatten(o, path=""):
    if isinstance(o, dict):
        for k, v in o.items():
            yield from flatten(v, f"{path}.{k}" if path else k)
    elif isinstance(o, list):
        yield path, json.dumps(o)[:500]
    else:
        yield path, o


def fusion_trace(key, data):
    try:
        d = json.loads(data)
    except ValueError:
        T["parse_error"].append((key, "fusion_trace", "json"))
        return
    for p, v in flatten(d):
        T["task_fusion_kv"].append((tdir(key), p, None if v is None else str(v)))


def task_versions(key, data):
    try:
        import yaml
        d = yaml.safe_load(data.decode("utf-8", "replace"))
    except Exception:  # noqa: BLE001
        T["parse_error"].append((key, "task_versions", "yaml"))
        return
    if isinstance(d, dict):
        for proc, tools in d.items():
            if isinstance(tools, dict):
                for tool, ver in tools.items():
                    T["task_versions"].append((tdir(key), str(proc), str(tool), str(ver)))


def cache_index(key, data):
    sess, base = key.split("/")[1], key.split("/")[2]
    recs, rem = decode_index(data)
    T["cache_index"].append((key, sess, base[len("index."):], len(recs), sum(1 for _, c in recs if c), rem, len(data)))
    for i, (h, c) in enumerate(recs):
        T["cache_index_rec"].append((sess, base[len("index."):], i, h, c))


ENTRY_FIELDS = ["task_id", "status", "hash", "name", "exit", "submit", "start", "complete", "process", "tag",
                "module", "container", "attempt", "workdir", "queue", "cpus", "memory", "disk", "time",
                "duration", "realtime", "%cpu", "%mem", "rchar", "wchar", "read_bytes", "write_bytes", "rss",
                "peak_rss", "vmem", "peak_vmem", "cpu_model", "native_id", "error_action", "scratch",
                "accelerator", "accelerator_type", "syscr", "syscw", "vol_ctxt", "inv_ctxt", "exit_status"]


def cache_entry(key, data, sess=None, h=None):
    if sess is None:
        sess, h = key.split("/")[1], key.split("/")[2]
    tr, ctx, ref, err = decode_entry(data)
    tr = tr or {}
    try:
        top = Reader(data).obj()
        cbytes = top[1] if isinstance(top, list) and len(top) > 1 else None
    except Exception:  # noqa: BLE001
        cbytes = None
    if isinstance(cbytes, (bytes, bytearray)):
        items, cerr = decode_context(cbytes)
        T["cache_ctx_status"].append((key, sess, h, len(items), cerr))
        for name, val in items:
            T["cache_ctx"].append((key, sess, h, name, val[:400]))
            for up in re.findall(r"s3://nf-core-awsmegatests/(\S*?/[0-9a-f]{2}/[0-9a-f]{30}/)", val):
                T["cache_lineage"].append((sess, h, name, up))
    for k in tr:
        if k not in ENTRY_FIELDS and k not in ("script", "env"):
            T["cache_entry_extra"].append((key, k, str(tr[k])[:200]))
    vals = []
    for f in ENTRY_FIELDS:
        v = tr.get(f)
        vals.append(json.dumps(v) if isinstance(v, (list, dict)) else v)
    T["cache_entry"].append((key, sess, h, len(data), ctx, ref, err, len(tr), *vals,
                             (tr.get("script") or "")[:300], "script" in tr, "env" in tr))


def fusion_metrics(key, data):
    try:
        s = gzip.decompress(data).decode("utf-8", "replace")
    except Exception:  # noqa: BLE001
        return
    c = collections.Counter()
    for line in s.splitlines():
        try:
            d = json.loads(line)
        except ValueError:
            continue
        c[d.get("metric") or ("header:" + ",".join(sorted(d)))] += 1
    for m, n in c.items():
        T["fusion_metrics"].append((key, m, n))


def leveldb_log(key, data):
    """Old local-cache layout (.nextflow/cache/<uuid>/db/*.log): LevelDB log records
    (32 KiB blocks, 7-byte headers) holding WriteBatches of put(taskHash, kryoEntry)."""
    out, i, buf = [], 0, b""
    while i + 7 <= len(data):
        block_left = 32768 - (i % 32768)
        if block_left < 7:
            i += block_left
            continue
        ln = data[i + 4] | (data[i + 5] << 8)
        typ = data[i + 6]
        payload = data[i + 7:i + 7 + ln]
        i += 7 + ln
        if typ in (1, 2):
            buf = payload
        else:
            buf += payload
        if typ in (1, 4) and buf:
            out.append(buf)
            buf = b""
    for batch in out:
        j, n = 12, int.from_bytes(batch[8:12], "little")
        for _ in range(n):
            if j >= len(batch):
                break
            tag = batch[j]; j += 1

            def vi():
                nonlocal j
                r, sh = 0, 0
                while True:
                    c = batch[j]; j += 1
                    r |= (c & 0x7F) << sh; sh += 7
                    if not c & 0x80:
                        return r
            kl = vi(); k = batch[j:j + kl]; j += kl
            if tag == 1:
                vl = vi(); v = batch[j:j + vl]; j += vl
                cache_entry(f"{key}#{k.hex()}", v, sess=key.split("/")[3], h=k.hex())


def command_sh(key, data):
    T["task_script"].append((tdir(key), len(data), data.decode("utf-8", "replace")))


def command_err_tail(key, data):
    T["task_err"].append((tdir(key), key.rsplit("/", 1)[1], data.decode("utf-8", "replace")))


PARSE = {"command_run": command_run, "command_sh": command_sh, "command_err_tail": command_err_tail, "command_trace": command_trace, "exitcode": exitcode,
         "fusion_trace_json": fusion_trace, "task_versions": task_versions, "cache_index": cache_index,
         "cache_entry": cache_entry, "fusion_metrics": fusion_metrics,
         "command_env": lambda k, d: T["command_env"].append((k, d.decode("utf-8", "replace")[:500])),
         "nextflow_dir_cache": lambda k, d: (T["nextflow_dir_cache"].append(
             (k, len(d), "; ".join(x.decode() for x in re.findall(rb"[ -~]{6,}", d)[:60]))),
             leveldb_log(k, d) if k.endswith(".log") else None,
             cache_index(k.replace("hlatyping//.nextflow/cache", ".cache"), d) if "/index." in k else None)}
for kind, key, data in iter_raw(raw, set(PARSE)):
    try:
        PARSE[kind](key, data)
    except Exception as e:  # noqa: BLE001
        T["parse_error"].append((key, kind, repr(e)[:300]))

V, I, B, D = "VARCHAR", "INTEGER", "BIGINT", "DOUBLE"
# pivot fusion kv into wide table later in SQL
SCHEMA = {
    "task_run": [("dir", V), ("name", V), ("process", V), ("module", V), ("tag", V), ("container", V),
                 ("nxf_chdir", V), ("fusion_path", "BOOLEAN"), ("n_outputs", I), ("outputs", V), ("header_complete", "BOOLEAN")],
    "task_trace": [("dir", V), ("trace_version", V), ("realtime_ms", B), ("cpu_pct", D), ("cpu_model", V),
                   ("rchar", B), ("wchar", B), ("syscr", B), ("syscw", B), ("read_bytes", B), ("write_bytes", B),
                   ("mem_pct", D), ("vmem_kb", B), ("rss_kb", B), ("peak_vmem_kb", B), ("peak_rss_kb", B),
                   ("vol_ctxt", B), ("inv_ctxt", B)],
    "task_trace_extra": [("dir", V), ("field", V), ("value", V)],
    "task_exit": [("dir", V), ("raw", V), ("exitcode", I)],
    "task_fusion_kv": [("dir", V), ("path", V), ("value", V)],
    "task_versions": [("dir", V), ("process", V), ("tool", V), ("version", V)],
    "cache_index": [("key", V), ("session", V), ("run_name", V), ("n_records", I), ("n_cached_flag", I),
                    ("trailing_bytes", I), ("bytes", I)],
    "cache_index_rec": [("session", V), ("run_name", V), ("pos", I), ("hash", V), ("cached", I)],
    "cache_entry": [("key", V), ("session", V), ("hash", V), ("bytes", I), ("context", V), ("refcount", I),
                    ("error", V), ("n_fields", I)] + [(f.replace("%", "pct_"), V) for f in ENTRY_FIELDS] +
                   [("script_head", V), ("has_script", "BOOLEAN"), ("has_env", "BOOLEAN")],
    "cache_entry_extra": [("key", V), ("field", V), ("value", V)],
    "cache_ctx_status": [("key", V), ("session", V), ("hash", V), ("n_vars", I), ("error", V)],
    "cache_ctx": [("key", V), ("session", V), ("hash", V), ("var", V), ("value", V)],
    "cache_lineage": [("session", V), ("hash", V), ("var", V), ("upstream_dir", V)],
    "fusion_metrics": [("key", V), ("metric", V), ("n", I)],
    "command_env": [("key", V), ("text", V)],
    "nextflow_dir_cache": [("key", V), ("bytes", I), ("strings", V)],
    "task_script": [("dir", V), ("bytes", I), ("text", V)],
    "task_err": [("dir", V), ("file", V), ("text", V)],
    "parse_error": [("key", V), ("kind", V), ("error", V)],
}
con = duckdb.connect(db)
for t, cols in SCHEMA.items():
    out = "task_parse_error" if t == "parse_error" else t
    n = write_table(con, out, T.get(t, []), cols)
    print(f"{out}: {n}", file=sys.stderr)
