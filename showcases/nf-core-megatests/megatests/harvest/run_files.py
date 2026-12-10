"""Parse run-level files (results/.../pipeline_info and friends) into DuckDB.

Usage: python3 -I run_files.py RAW_DIR META_DB
Tables (key = S3 key of the source file, run_dir = folder holding pipeline_info/):
  report_kv, report, params, trace_task, trace_cols, dag, dag_process, timeline,
  versions, sheet, bco, bco_kv, co2_summary, co2_task, mqc_general_stats,
  mqc_sources, mqc_versions, mqc_citations, mqc_log, mqc_data, misc_kv
Downloaded files are untrusted data: parsed only, never executed.
"""
import collections
import csv
import io
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import duckdb  # noqa: E402
from raw_files import iter_raw, nbytes, pct, run_dir, seconds, text, write_table  # noqa: E402

raw, db = sys.argv[1], sys.argv[2]
T = collections.defaultdict(list)


def dec(data):
    return data.decode("utf-8", "replace")


# ---------------------------------------------------------------- reports
BANNER = re.compile(r'<div class="alert alert-(?:success|warning|danger)[^"]*"[^>]*>\s*(?:<h4[^>]*>\s*)?Workflow execution completed (unsuccessfully|successfully)')


def report(key, data):
    h = dec(data)
    kv = collections.OrderedDict()
    for dt, dd in re.findall(r"<dt[^>]*>(.*?)</dt>\s*<dd[^>]*>(.*?)</dd>", h, re.S):
        k = text(dt)
        if k and k not in kv:
            kv[k] = text(dd)
    for k, v in kv.items():
        T["report_kv"].append((key, k, v[:2000]))
    name = re.search(r'<span class="navbar-text">\s*\[([^\]]+)\]', h) or re.search(r"<samp>\[([^\]]+)\]</samp>", h)
    # The outcome is the first words of Nextflow's banner (the alert box), not a phrase found anywhere:
    # a failed run's error box can quote a tool that printed "completed successfully".
    banner = BANNER.search(h)
    status = ("failed" if banner.group(1) == "unsuccessfully" else "succeeded") if banner else ("truncated" if len(h) < 3000 else "unknown")
    counts = {}
    for n, what in re.findall(r'title="(\d+) tasks? (succeeded|were cached|failed and were ignored|reported and error and were ignored|failed)"', h):
        counts[{"succeeded": "ok", "were cached": "cached", "failed": "failed"}.get(what, "ignored")] = int(n)
    retries = re.search(r"(\d+) failed \((\d+) retries\)", h)
    err_exit, err_msg, err_proc, err_workdir = None, None, None, None
    m = re.search(r'alert-danger.*?was: <code>([^<]*)</code>.*?<pre[^>]*>(.*?)</pre>', h, re.S)
    if m:
        err_exit = m.group(1)
        err_msg = text(m.group(2).replace("\n", " \\n "))[:4000]
        raw_err = m.group(2)
        p = re.search(r"Error executing process > '([^']+)'", raw_err)
        err_proc = p.group(1) if p else None
        w = re.search(r"Work dir:\s*\n?\s*(\S+)", raw_err)
        err_workdir = w.group(1) if w else None
    cmd = kv.get("Nextflow command", "")
    repo = kv.get("Workflow repository", "")
    commit = re.search(r"commit hash ([0-9a-f]{40})", repo)
    revision = re.search(r"revision (\S+?)(?: \(|$)", repo)
    times = re.search(r"(\d+-\w+-\d+ [\d:]+) - (\d+-\w+-\d+ [\d:]+)", kv.get("Run times", ""))
    dur = re.search(r"duration: (.*?)\)?$", kv.get("Run times", ""))
    nfv = re.search(r"version ([0-9][^ ,]*)(?:, build (\d+))?(?: \(([^)]*)\))?", kv.get("Nextflow version", ""))
    cpu_txt = kv.get("CPU-Hours", "")
    cpu = re.match(r"\s*([0-9.]+)", cpu_txt)
    fus = kv.get("Fusion enabled", "")
    outdir = re.search(r"--outdir[ =]['\"]?([^'\" ]+)", cmd)
    wflag = re.search(r"(?:^| )-w(?:ork-dir)? ['\"]?([^'\" ]+)", cmd)
    T["report"].append((
        key, run_dir(key), name.group(1) if name else None, status,
        counts.get("ok"), counts.get("cached"), counts.get("ignored"), counts.get("failed"),
        int(retries.group(2)) if retries else None,
        times.group(1) if times else None, times.group(2) if times else None,
        seconds(dur.group(1)) if dur else None, cmd[:4000],
        float(cpu.group(1)) if cpu else (0.0 if "few seconds" in cpu_txt else None),
        kv.get("Launch directory"), kv.get("Work directory"), kv.get("Project directory"),
        kv.get("Script name"), kv.get("Script ID"), kv.get("Workflow session"),
        repo.split(",")[0] or None, revision.group(1) if revision else None, commit.group(1) if commit else None,
        kv.get("Workflow profile"), kv.get("Workflow container"), kv.get("Container engine"),
        nfv.group(1) if nfv else None, nfv.group(2) if nfv and nfv.group(2) else None,
        nfv.group(3) if nfv and nfv.group(3) else None,
        (kv.get("Wave enabled") or "").strip() or None, fus.split(",")[0].strip() if fus else None,
        (re.search(r"version (\S+)", fus).group(1) if re.search(r"version (\S+)", fus) else None),
        "-with-tower" in cmd or "seqera.io" in cmd, "api.cloud.seqera.io" in cmd or "tower.nf" in cmd,
        " -resume" in cmd or "(resumed run)" in h,
        kv.get("Workflow name"), kv.get("Workflow version"), kv.get("Workflow description"),
        outdir.group(1) if outdir else None, wflag.group(1) if wflag else None,
        err_exit, err_proc, err_workdir, err_msg, len(data),
    ))


REPORT_COLS = [("key", "VARCHAR"), ("run_dir", "VARCHAR"), ("run_name", "VARCHAR"), ("status", "VARCHAR"),
               ("n_succeeded", "INTEGER"), ("n_cached", "INTEGER"), ("n_ignored", "INTEGER"), ("n_failed", "INTEGER"),
               ("n_retries", "INTEGER"), ("started", "VARCHAR"), ("ended", "VARCHAR"), ("duration_s", "DOUBLE"),
               ("command", "VARCHAR"), ("cpu_hours", "DOUBLE"), ("launch_dir", "VARCHAR"), ("work_dir", "VARCHAR"),
               ("project_dir", "VARCHAR"), ("script_name", "VARCHAR"), ("script_id", "VARCHAR"), ("session", "VARCHAR"),
               ("repository", "VARCHAR"), ("revision", "VARCHAR"), ("commit", "VARCHAR"), ("profile", "VARCHAR"),
               ("workflow_container", "VARCHAR"), ("container_engine", "VARCHAR"), ("nextflow", "VARCHAR"),
               ("nextflow_build", "VARCHAR"), ("nextflow_date", "VARCHAR"), ("wave", "VARCHAR"), ("fusion", "VARCHAR"),
               ("fusion_version", "VARCHAR"), ("tower", "BOOLEAN"), ("seqera_launch", "BOOLEAN"), ("resumed", "BOOLEAN"),
               ("wf_name", "VARCHAR"), ("wf_version", "VARCHAR"), ("wf_description", "VARCHAR"),
               ("cmd_outdir", "VARCHAR"), ("cmd_workdir", "VARCHAR"),
               ("err_exit", "VARCHAR"), ("err_process", "VARCHAR"), ("err_workdir", "VARCHAR"), ("error", "VARCHAR"),
               ("bytes_read", "BIGINT")]


# ---------------------------------------------------------------- params
#: The parameters run_task_tables.py reads. Of these the items copy genome, aligner, tools, input and
#: config_profile_description; outdir joins a params file to its run's folder.
KEPT_PARAMS = {"aligner", "config_profile_description", "config_profile_name", "genome", "igenomes_base", "input", "multiqc_title", "outdir",
               "publish_dir_mode", "tools", "trace_report_suffix"}


def params(key, data):
    try:
        d = json.loads(data)
    except ValueError:
        T["parse_error"].append((key, "params", "json"))
        return
    if not isinstance(d, dict):
        return
    for k, v in d.items():
        if k in KEPT_PARAMS:  # nothing else of a params file enters the tables: other values can be credentials
            T["params"].append((key, run_dir(key), k, v if isinstance(v, str) else json.dumps(v)))


# ---------------------------------------------------------------- traces
def trace(key, data):
    s = dec(data)
    if s.lstrip().startswith("<"):
        T["parse_error"].append((key, "execution_trace", "html instead of tsv"))
        return
    lines = s.splitlines()
    if not lines:
        return
    head = lines[0].split("\t")
    T["trace_cols"].append((key, run_dir(key), "\t".join(head), len(lines) - 1))
    col = {c: i for i, c in enumerate(head)}
    for line in lines[1:]:
        f = line.split("\t")

        def g(c):
            i = col.get(c)
            return f[i] if i is not None and i < len(f) else None

        name = g("name") or ""
        m = re.match(r"(.+?)(?: \((.*)\))?$", name)
        proc = g("process") or (m.group(1) if m else name)
        tag = g("tag") or (m.group(2) if m else None)
        T["trace_task"].append((
            key, run_dir(key), g("task_id"), g("hash"), g("native_id"), proc, proc.rsplit(":", 1)[-1] if proc else None,
            tag, g("status"), g("exit"), g("submit"), seconds(g("duration")), seconds(g("realtime")), pct(g("%cpu")),
            nbytes(g("peak_rss")), nbytes(g("peak_vmem")), nbytes(g("rchar")), nbytes(g("wchar")),
            g("cpus"), nbytes(g("memory")), g("attempt"), g("container"), g("workdir"), nbytes(g("read_bytes")), nbytes(g("write_bytes"))))


TRACE_COLS = [("key", "VARCHAR"), ("run_dir", "VARCHAR"), ("task_id", "INTEGER"), ("hash", "VARCHAR"),
              ("native_id", "VARCHAR"), ("process", "VARCHAR"), ("module", "VARCHAR"), ("tag", "VARCHAR"),
              ("status", "VARCHAR"), ("exit", "VARCHAR"), ("submit", "VARCHAR"), ("duration_s", "DOUBLE"),
              ("realtime_s", "DOUBLE"), ("cpu_pct", "DOUBLE"), ("peak_rss", "BIGINT"), ("peak_vmem", "BIGINT"),
              ("rchar", "BIGINT"), ("wchar", "BIGINT"), ("cpus", "INTEGER"), ("memory", "BIGINT"), ("attempt", "INTEGER"),
              ("container", "VARCHAR"), ("workdir", "VARCHAR"), ("read_bytes", "BIGINT"), ("write_bytes", "BIGINT")]


# ---------------------------------------------------------------- dag
def dag(key, data):
    s = dec(data)
    procs = []
    fmt = None
    if "flowchart" in s:
        fmt = "mermaid"
        procs = re.findall(r'^\s*v\d+\(\["([^"]+)"\]\)', s, re.M)
        subs = re.findall(r'^\s*subgraph "?([^"\n]+)"?', s, re.M)
    elif "cytoscape" in s.lower():
        fmt = "cytoscape"
        procs = re.findall(r"label: '([^']+)'}, classes: 'PROCESS'", s)
        subs = []
    elif s.lstrip().startswith("digraph"):
        fmt = "dot"
        nodes = dict(re.findall(r'^(p\d+) \[(.*?)\];', s, re.M))
        procs = [re.search(r'label="([^"]*)"', v).group(1) for v in nodes.values()
                 if "shape=" not in v and re.search(r'label="([^"]+)"', v)]
        subs = []
    else:
        fmt = "other"
        subs = []
    T["dag"].append((key, run_dir(key), fmt, len(procs), len(set(procs)), len(subs), len(data)))
    for p in dict.fromkeys(procs):
        T["dag_process"].append((key, run_dir(key), p, p.rsplit(":", 1)[-1]))


def timeline(key, data):
    s = dec(data)
    m = re.search(r'"elapsed"\s*:\s*"([^"]+)"', s)
    b = re.search(r'"beginningMillis"\s*:\s*(\d+)', s)
    e = re.search(r'"endingMillis"\s*:\s*(\d+)', s)
    n = len(re.findall(r'"label"\s*:', s))
    T["timeline"].append((key, run_dir(key), m.group(1) if m else None, b.group(1) if b else None,
                          e.group(1) if e else None, n))


# ---------------------------------------------------------------- versions
def versions(key, data, table="versions"):
    s = dec(data)
    base = key.rsplit("/", 1)[-1]
    if base.endswith((".csv", ".tsv")):
        delim = "," if base.endswith(".csv") else "\t"
        for row in csv.reader(io.StringIO(s), delimiter=delim):
            if len(row) >= 2 and row[0].lower() not in ("software", "tool", "name"):
                T[table].append((key, run_dir(key), None, row[0].strip(), row[1].strip()))
        return
    try:
        import yaml
        d = yaml.safe_load(s)
    except Exception:  # noqa: BLE001
        d = None
    if isinstance(d, dict):
        for proc, tools in d.items():
            if isinstance(tools, dict):
                for tool, ver in tools.items():
                    T[table].append((key, run_dir(key), str(proc), str(tool), str(ver)))
            else:
                T[table].append((key, run_dir(key), None, str(proc), str(tools)))
    else:
        T["parse_error"].append((key, table, "yaml"))


# ---------------------------------------------------------------- sample sheet
def sheet(key, data):
    s = dec(data)
    delim = "\t" if key.endswith(".tsv") else ","
    r = list(csv.reader(io.StringIO(s), delimiter=delim))
    if not r:
        return
    head, body = r[0], [x for x in r[1:] if x]
    samples = {row[0] for row in body}
    hosts, exts = collections.Counter(), collections.Counter()
    for row in body:
        for c in row:
            m = re.match(r"(s3|gs|az|https?|ftp)://([^/]+)", c)
            if m:
                hosts[f"{m.group(1)}://{m.group(2)}"] += 1
            e = re.search(r"\.(fastq\.gz|fq\.gz|bam|cram|vcf\.gz|fasta|fa|fastq|bed|tsv|csv|txt|h5ad|tiff?|raw|mzML|fast5|pod5)$", c)
            if e:
                exts[e.group(1)] += 1
    T["sheet"].append((key, run_dir(key), len(body), ",".join(head), len(head), len(samples),
                       "; ".join(f"{h} ({n})" for h, n in hosts.most_common(5)),
                       "; ".join(f"{h} ({n})" for h, n in exts.most_common(5)), len(data) >= 1048576))


# ---------------------------------------------------------------- BCO
def bco(key, data):
    try:
        b = json.loads(data)
    except ValueError:
        T["parse_error"].append((key, "bco", "json"))
        return
    p = b.get("provenance_domain") or {}
    e = b.get("execution_domain") or {}
    io_ = b.get("io_domain") or {}
    desc = b.get("description_domain") or {}
    contributors = [c.get("name") for c in p.get("contributors") or [] if isinstance(c, dict)]
    sw = {s.get("name"): s.get("version") for s in e.get("software_prerequisites") or [] if isinstance(s, dict)}
    T["bco"].append((key, run_dir(key), b.get("object_id"), b.get("spec_version"), b.get("etag"), p.get("name"),
                     p.get("version"), p.get("created"), p.get("modified"), "; ".join(filter(None, contributors)),
                     json.dumps(p.get("license")), "; ".join(map(str, desc.get("keywords") or [])),
                     json.dumps(e.get("script"))[:500], e.get("script_driver"), json.dumps(sw),
                     len(io_.get("input_subdomain") or []), len(io_.get("output_subdomain") or []),
                     len(b.get("parametric_domain") or []), json.dumps(b.get("usability_domain"))[:1000]))

    def walk(o, path, depth):
        if depth > 3:
            return
        if isinstance(o, dict):
            for k, v in o.items():
                walk(v, f"{path}.{k}" if path else k, depth + 1)
        elif isinstance(o, list):
            T["bco_kv"].append((key, path, f"[list of {len(o)}]", json.dumps(o[:1])[:300]))
        else:
            T["bco_kv"].append((key, path, str(o)[:300], None))
    walk(b, "", 0)


# ---------------------------------------------------------------- co2
def co2_summary(key, data):
    s = dec(data)

    def f(rx):
        m = re.search(rx, s, re.M)
        return m.group(1).strip() if m else None
    T["co2_summary"].append((key, run_dir(key), f(r"CO2e emissions: (.+)$"), f(r"Energy consumption: (.+)$"),
                             f(r"CO2e emissions \(market\): (.+)$"), f(r"plugin version: (\S+)"), f(r"^\s+ci: (.+)$"),
                             f(r"location: (.+)$"), f(r"machineType: (.+)$"), f(r"pue: (.+)$"),
                             f(r"powerdrawMem: (.+)$"), f(r"(\S+ km) travelled by car"), "including cached" in s))


def co2_amount(v, unit_map):
    m = re.match(r"\s*([0-9.eE+-]+)\s*(\S+)", v or "")
    if not m:
        return None
    return float(m.group(1)) * unit_map.get(m.group(2), float("nan"))


EN = {"pWh": 1e-12, "nWh": 1e-9, "uWh": 1e-6, "mWh": 1e-3, "Wh": 1, "kWh": 1e3, "MWh": 1e6}
CO = {"pg": 1e-12, "ng": 1e-9, "ug": 1e-6, "mg": 1e-3, "g": 1, "kg": 1e3, "t": 1e6, "Mg": 1e6}


def co2_trace(key, data):
    rows = list(csv.DictReader(io.StringIO(dec(data)), delimiter="\t"))
    for r in rows:
        name = r.get("name") or ""
        m = re.match(r"(.+?)(?: \((.*)\))?$", name)
        T["co2_task"].append((key, run_dir(key), r.get("task_id"), r.get("status"), m.group(1) if m else name,
                              m.group(2) if m else None, co2_amount(r.get("energy_consumption"), EN),
                              co2_amount(r.get("CO2e"), CO), r.get("carbon_intensity"), r.get("cpu_model"),
                              r.get("powerdraw_cpu"), r.get("cpus")))


# ---------------------------------------------------------------- MultiQC
def mqc_tsv(key, data):
    return list(csv.reader(io.StringIO(dec(data)), delimiter="\t"))


def mqc_general_stats(key, data):
    r = mqc_tsv(key, data)
    if not r:
        return
    cols = r[0][1:]
    tools = sorted({re.split(r"[-_ ]", c, maxsplit=1)[0] for c in cols})
    T["mqc_general_stats"].append((key, run_dir(key), len(r) - 1, len(cols), "; ".join(cols)[:3000], "; ".join(tools)))


def mqc_sources(key, data):
    s = dec(data)
    if key.endswith((".yaml", ".yml")):
        return T["mqc_misc"].append((key, "sources_yaml", len(s)))
    for row in mqc_tsv(key, data)[1:]:
        if len(row) >= 4:
            T["mqc_sources"].append((key, run_dir(key), row[0], row[1], row[2], row[3][:300]))


def mqc_versions(key, data):
    for row in mqc_tsv(key, data)[1:]:
        if len(row) >= 2:
            T["mqc_versions"].append((key, row[0], row[1]))


def mqc_citations(key, data):
    for line in dec(data).splitlines():
        if line.strip() and not line.startswith("#"):
            T["mqc_citations"].append((key, line.split("\t")[0].strip()))


def mqc_log(key, data):
    s = dec(data)
    v = re.search(r"This is MultiQC v?(\S+)", s) or re.search(r"MultiQC v?([0-9][^\s]*)", s)
    mods = re.findall(r"\|\s+([A-Za-z0-9_\-]+)\s+\| Found (\d+)", s)
    srch = re.search(r"Search path\s*:\s*(\S+)", s)
    T["mqc_log"].append((key, v.group(1) if v else None, len(mods), "; ".join(f"{m}:{n}" for m, n in mods)[:3000],
                         srch.group(1) if srch else None))


def mqc_data_tail(key, data):
    s = dec(data)
    def f(k):
        m = re.search(r'"%s":\s*("(?:[^"\\]|\\.)*"|null|\[[^\]]*\])' % k, s)
        if not m:
            return None
        try:
            v = json.loads(m.group(1))
        except ValueError:
            return m.group(1)
        return json.dumps(v) if isinstance(v, list) else v
    comment = f("config_report_comment") or ""
    pipe = re.search(r"github\.com/(nf-core/[A-Za-z0-9_-]+)", comment)
    T["mqc_data"].append((key, f("config_version"), f("config_short_version"), f("config_creation_date"),
                          f("config_analysis_dir_abs"), f("config_title"), f("config_subtitle"),
                          pipe.group(1) if pipe else None, f("config_git_hash")))


# ---------------------------------------------------------------- misc small files
def misc(key, data, kind):
    s = dec(data)
    if kind in ("output_index", "ro_crate", "fusion_doctor", "studios_md"):
        try:
            d = json.loads(s)
        except ValueError:
            return T["misc_kv"].append((key, kind, "parse_error", s[:200]))
        if kind == "output_index":
            T["misc_kv"].append((key, kind, "entries", str(len(d) if isinstance(d, list) else 0)))
            for e in d if isinstance(d, list) else []:
                T["misc_kv"].append((key, kind, "entry", json.dumps(e)[:400]))
        elif kind == "ro_crate":
            for ent in d.get("@graph", []):
                t = ent.get("@type")
                T["misc_kv"].append((key, kind, f"{ent.get('@id')}|{t}",
                                     json.dumps({k: v for k, v in ent.items() if k in ("name", "description", "version", "dateCreated", "startTime", "endTime", "creator", "license", "programmingLanguage", "actionStatus", "instrument", "agent", "url")})[:600]))
        else:
            T["misc_kv"].append((key, kind, "json", json.dumps(d)[:2000]))
    else:
        T["misc_kv"].append((key, kind, "text", s[:4000]))


PARSE = {
    "execution_report": report, "params_json": params, "execution_trace": trace, "pipeline_dag": dag,
    "execution_timeline": timeline, "software_versions": versions, "samplesheet_valid": sheet,
    "bco_manifest": bco, "co2_summary": co2_summary, "co2_trace": co2_trace,
    "multiqc_general_stats": mqc_general_stats, "multiqc_sources": mqc_sources,
    "multiqc_software_versions": mqc_versions, "multiqc_citations": mqc_citations, "multiqc_log": mqc_log,
    "multiqc_data_json": mqc_data_tail,
}
MISC = {"output_index", "ro_crate", "fusion_doctor", "studios_md", "nextflow_config", "pipeline_info_other",
        "launch_samplesheet", "co2_report"}
def mqc_data_head(key, data):
    s = dec(data)
    cmd = re.search(r'"report_multiqc_command":\s*"((?:[^"\\]|\\.)*)"', s)
    ver = re.search(r'"config_version":\s*"([^"]+)"', s)
    dirs = sorted(set(re.findall(r"nf-core-awsmegatests/(\S*?/[0-9a-f]{2}/[0-9a-f]{30}/)", s)))
    T["mqc_data_head"].append((key, cmd.group(1) if cmd else None, ver.group(1) if ver else None, "; ".join(dirs[:5]), len(dirs)))


head_dir = os.path.join(os.path.dirname(os.path.abspath(raw)), "raw_head")
if os.path.exists(os.path.join(head_dir, "index.tsv")):
    for kind, key, data in iter_raw(head_dir, {"multiqc_data_json_head"}):
        mqc_data_head(key, data)
for kind, key, data in iter_raw(raw, set(PARSE) | MISC):
    try:
        if kind in PARSE:
            PARSE[kind](key, data)
        elif kind == "co2_report":
            s = dec(data)
            T["misc_kv"].append((key, kind, "title", (re.search(r"<title>(.*?)</title>", s, re.S) or [None, None])[1]))
            T["misc_kv"].append((key, kind, "text_head", text(s[:200000])[:3000]))
        else:
            misc(key, data, kind)
    except Exception as e:  # noqa: BLE001
        T["parse_error"].append((key, kind, repr(e)[:300]))

V = "VARCHAR"
SCHEMA = {
    "report_kv": [("key", V), ("field", V), ("value", V)],
    "report": REPORT_COLS,
    "params": [("key", V), ("run_dir", V), ("param", V), ("value", V)],
    "trace_cols": [("key", V), ("run_dir", V), ("header", V), ("rows", "INTEGER")],
    "trace_task": TRACE_COLS,
    "dag": [("key", V), ("run_dir", V), ("format", V), ("n_process_nodes", "INTEGER"), ("n_processes", "INTEGER"),
            ("n_subworkflows", "INTEGER"), ("bytes", "BIGINT")],
    "dag_process": [("key", V), ("run_dir", V), ("process", V), ("module", V)],
    "timeline": [("key", V), ("run_dir", V), ("elapsed", V), ("begin_ms", "BIGINT"), ("end_ms", "BIGINT"), ("n_labels", "INTEGER")],
    "versions": [("key", V), ("run_dir", V), ("process", V), ("tool", V), ("version", V)],
    "sheet": [("key", V), ("run_dir", V), ("rows", "INTEGER"), ("columns", V), ("n_columns", "INTEGER"),
              ("samples", "INTEGER"), ("input_hosts", V), ("file_types", V), ("truncated", "BOOLEAN")],
    "bco": [("key", V), ("run_dir", V), ("object_id", V), ("spec_version", V), ("etag", V), ("name", V), ("version", V),
            ("created", V), ("modified", V), ("contributors", V), ("license", V), ("keywords", V), ("script", V),
            ("script_driver", V), ("software", V), ("n_inputs", "INTEGER"), ("n_outputs", "INTEGER"),
            ("n_params", "INTEGER"), ("usability", V)],
    "bco_kv": [("key", V), ("path", V), ("value", V), ("example", V)],
    "co2_summary": [("key", V), ("run_dir", V), ("co2e", V), ("energy", V), ("co2e_market", V), ("plugin_version", V),
                    ("ci", V), ("location", V), ("machine_type", V), ("pue", V), ("powerdraw_mem", V), ("car", V),
                    ("incl_cached", "BOOLEAN")],
    "co2_task": [("key", V), ("run_dir", V), ("task_id", "INTEGER"), ("status", V), ("process", V), ("tag", V),
                 ("energy_wh", "DOUBLE"), ("co2e_g", "DOUBLE"), ("carbon_intensity", V), ("cpu_model", V),
                 ("powerdraw_cpu", V), ("cpus", V)],
    "mqc_general_stats": [("key", V), ("run_dir", V), ("samples", "INTEGER"), ("n_cols", "INTEGER"), ("columns", V), ("tools", V)],
    "mqc_sources": [("key", V), ("run_dir", V), ("module", V), ("section", V), ("sample", V), ("source", V)],
    "mqc_versions": [("key", V), ("software", V), ("version", V)],
    "mqc_citations": [("key", V), ("module", V)],
    "mqc_log": [("key", V), ("version", V), ("n_modules", "INTEGER"), ("modules", V), ("search_path", V)],
    "mqc_data": [("key", V), ("version", V), ("short_version", V), ("creation_date", V), ("analysis_dir_abs", V),
                 ("title", V), ("subtitle", V), ("pipeline", V), ("git_hash", V)],
    "mqc_data_head": [("key", V), ("multiqc_command", V), ("version", V), ("task_dirs", V), ("n_task_dirs", "INTEGER")],
    "mqc_misc": [("key", V), ("what", V), ("n", "INTEGER")],
    "misc_kv": [("key", V), ("kind", V), ("field", V), ("value", V)],
    "parse_error": [("key", V), ("kind", V), ("error", V)],
}
con = duckdb.connect(db)
for t, cols in SCHEMA.items():
    n = write_table(con, t, T.get(t, []), cols)
    print(f"{t}: {n}", file=sys.stderr)
