"""Build the nf-core showcase registration set.

python3 -I build_items.py WORK OUTDIR
Reads WORK/catalog/b.duckdb (nf-co.re catalog joins), WORK/harvest/meta.duckdb (listing and the
runs' parsed files), data/reviewed-folders.json (review of non-standard folders), WORK/build/errors.tsv,
WORK/ext/pipelines.json. Writes OUTDIR/items.json: one item per path, sorted, the storage root
first (the empty path). revise.py corrects them and load.py loads them.
No bucket reads. Copies no parameter value other than genome, aligner, tools, input and config_profile_description.

Tags are inherited in Varve and used to group storage totals, so every tag key here has a small,
stable set of values. Per-path facts are attributes. docs/taxonomy.md lists both.
"""
import collections
import datetime as dt
import json
import math
import os
import re
import sys

import duckdb

S, OUT = sys.argv[1], sys.argv[2]
c = duckdb.connect(f"{S}/harvest/meta.duckdb", read_only=True)
c.execute(f"attach '{S}/catalog/b.duckdb' as b (read_only)")


def rows(sql):
    cur = c.execute(sql)
    names = [d[0] for d in cur.description]
    return [dict(zip(names, r)) for r in cur.fetchall()]


def has_table(name):
    return bool(c.execute("select 1 from information_schema.tables where table_name = ?", [name]).fetchall())


items = collections.OrderedDict()
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))  # -I leaves the script's folder off the path
import scan  # noqa: E402  the one list of credential patterns


class _Credentials:
    """The scan's credential patterns, behind the `search` this file calls."""

    @staticmethod
    def search(text):
        return scan.is_credential(text)


BAD = _Credentials()
ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def item(path):
    return items.setdefault(path, {"path": path, "tags": {}, "attributes": {}})


def clean(v):
    if v is None:
        return None
    if isinstance(v, float) and math.isnan(v):
        return None
    if isinstance(v, str):
        v = ANSI.sub("", v).strip()
        if not v or v.lower() in ("null", "none", "nan") or BAD.search(v):
            return None
        return v[:4000]
    return v


def tag(path, k, v):
    v = clean(v)
    if v is not None:
        item(path)["tags"][k] = str(v)


def attr(path, k, v):
    v = clean(v)
    if v is None:
        return
    if isinstance(v, dt.datetime):
        # A time with a zone is written in UTC. One without is the launcher's local time as Nextflow printed it: no zone is added.
        v = v.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if v.tzinfo else v.strftime("%Y-%m-%dT%H:%M:%S")
    elif isinstance(v, dt.date):
        v = v.isoformat()
    elif isinstance(v, bool):
        pass
    elif isinstance(v, float):
        v = round(v, 3)
    elif isinstance(v, int):
        v = int(v)
    item(path)["attributes"][k] = v


# Where a description's words come from, recorded as the attribute description.source:
#   nf-core-docs       the pipeline's output docs page (nf-co.re), quoted and trimmed
#   nf-core-catalog  nf-co.re's pipeline or module description, with facts added
#   facts              a fixed sentence filled with facts from the listing and the runs' files
#   ai-review          written by an AI review of the folder's files (non-standard folders)
#   hand-written       written for this showcase
def desc(path, text, src="facts"):
    text = clean(text)
    if text:
        text = re.sub(r"\s+", " ", text)
        text = re.sub(r"\s+([.,;:)])(?=\s|$)", r"\1", text).replace("`", "")
        text = re.sub(r"(?<!\.)\.{2,}(?!\.)", ".", text)
        item(path)["description"] = text[:900]
        item(path)["attributes"]["description.source"] = src


def human(n):
    """Binary units, as the Varve UI shows them."""
    if n is None:
        return None
    n = float(n)
    for u in ["B", "KiB", "MiB", "GiB", "TiB"]:
        if abs(n) < 1024 or u == "TiB":
            return f"{n:.0f} {u}" if u == "B" else f"{n:.1f} {u}"
        n /= 1024


def dur(s):
    if s is None or (isinstance(s, float) and math.isnan(s)):
        return None
    s = int(s)
    return f"{s // 3600}h {s % 3600 // 60}m" if s >= 3600 else f"{s // 60}m {s % 60}s" if s >= 60 else f"{s}s"


def day(t):
    return str(t)[:10] if t is not None else None


def nfminor(v):
    m = re.match(r"(\d+)\.(\d+)", str(v or ""))
    return f"{int(m.group(1))}.{int(m.group(2)):02d}" if m else None


def sentence(text, limit):
    """Cut text at a word boundary and close it with a full stop or an ellipsis."""
    t = re.sub(r"\s+", " ", (text or "")).strip().replace("`", "")
    if len(t) > limit:
        t = t[:limit].rsplit(" ", 1)[0].rstrip(" ,;:-") + "…"
    elif t and t[-1] not in ".!?…":
        t = t.rstrip(" ,;:-") + "."
    return t


def plural(n, word):
    s = f"{n:,}" if isinstance(n, int) else str(n)
    return f"{s} {word}" if n == 1 else f"{s} {word}es" if word.endswith(("ch", "sh", "s", "x")) else f"{s} {word}s"


def span_words(a, b):
    a, b = day(a), day(b)
    return f"on {a}" if a == b else f"from {a} to {b}"


# ------------------------------------------------------------------ classification helpers
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def launch_ts(r):
    if r["launch_ts"] is not None:
        return r["launch_ts"]
    try:
        # Nextflow prints English month names whatever the locale; strptime's %b would follow the locale.
        day_, month, rest = str(r["started"]).strip().split("-", 2)
        year, clock = rest.split(" ")
        hour, minute, second = clock.split(":")
        return dt.datetime(int(year), MONTHS.index(month) + 1, int(day_), int(hour), int(minute), int(second))
    except (TypeError, ValueError):
        return None


def run_sort_key(r):
    t = launch_ts(r)
    return (t is None, str(t))


PROFILE_TEST = re.compile(r"^(test.*|fullsize|standard|.*_full.*)$")


def test_profile(profile):
    parts = [p.strip() for p in str(profile or "").split(",") if p.strip()]
    for p in parts:
        if PROFILE_TEST.match(p):
            return p
    return parts[0] if parts else None


def test_size(profile):
    p = test_profile(profile)
    if not p:
        return None
    if "full" in p or p == "fullsize":
        return "full"
    if p.startswith("test"):
        return "small"
    return None


def compute_kind(*texts):
    t = " ".join(str(x or "") for x in texts).lower()
    if re.search(r"(^|[/_,-])gpu", t):
        return "gpu"
    if re.search(r"arm64|(^|[/_,-])arm($|[/_,-])|docker_arm|graviton", t):
        return "arm64"
    return None


FAILURE = [  # (class, pattern over the error message), first match wins
    ("out-of-memory", r"OutOfMemory|exceeds available memory|Cannot allocate memory|oom.kill"),
    ("canceled", r"^SIGTERM|aborted|cancel"),
    ("spot-reclaimed", r"Host EC2 .*terminated|Spot"),
    ("timeout", r"duration exceeded timeout"),
    ("container-setup", r"CannotPullContainer|Wave (invalid|provisioning)|CannotInspectContainer|DockerTimeout"),
    ("pipeline-code", r"Missing process or function|Script compilation|cannot be cast|NullObject|Not a valid path value"
                      r"|Unexpected path for Fusion|Module file size|No such (property|variable)|Unknown method"
                      r"|No signature of method|MissingMethodException|MissingPropertyException|groovy"),
    ("parameter-validation", r"invalid input values|Set missing parameters|parameter"),
    ("missing-output", r"Missing output file"),
    ("input-staging", r"Can't stage file|NoSuchFileException|DirectoryNotEmptyException|FileAlreadyExists|does not exist"),
    ("cloud-config", r"AWS Batch|JobQueue|job definition|resourceRequirement|Task failed to start$"),
    ("tool-error", r"Essential container in task exited|exit status|exited with"),
]
FAILURE_WORDS = {
    "out-of-memory": "ran out of memory", "canceled": "the run was canceled",
    "spot-reclaimed": "the cloud instance was reclaimed", "timeout": "a job hit its time limit",
    "container-setup": "a container could not be pulled or built", "pipeline-code": "the pipeline code failed",
    "parameter-validation": "the parameters did not validate", "missing-output": "a step did not write an expected output",
    "input-staging": "a file could not be staged", "cloud-config": "AWS Batch refused the job",
    "tool-error": "a tool exited with an error", "other": "see the error message",
}


def failure_class(exit_code, msg):
    e = str(exit_code or "").strip()
    if e == "137":
        return "out-of-memory"
    if e in ("143", "130"):
        return "spot-reclaimed" if re.search(r"terminated", msg or "") else "canceled"
    for name, pat in FAILURE:
        if msg and re.search(pat, msg, re.I):
            return name
    return "tool-error" if e not in ("", "null", "0") else "other"


def task_failure(r, oom):
    if oom:
        return "out-of-memory"
    e = r["exitcode"]
    if r["folder_status"] == "failed":
        return {137: "out-of-memory", 143: "canceled", 130: "canceled", 140: "timeout"}.get(e, "tool-error")
    if r["folder_status"] == "started-no-exit":
        return "interrupted"
    return None


DATA_KIND = {"single-cell": "matrices", "mass-spec": "spectra", "ml-intermediate": "model-files", "hic": "contact-maps",
             "other": "unclassified"}
FORMAT = {"Textual format": "text", "Binary format": "binary", "GZIP format": "gzip", "ZIP format": "zip",
          "Tabix index file format": "tabix-index", "Data index format": "index", "ENCODE narrow peak format": "narrowpeak",
          "GenBank format": "genbank", "GFA 1": "gfa"}


def fmt(label):
    if not label:
        return None
    return FORMAT.get(label, re.sub(r"[^a-z0-9.-]+", "-", label.lower()).strip("-"))


UTILITY = {"cat", "find", "untar", "gunzip", "gzip", "md5sum", "gawk", "sed", "tar", "unzip", "wget", "curl", "awk",
           "coreutils", "pigz", "csvtk", "jq", "yq", "rename", "ln", "cp", "mv", "split", "paste", "python", "r-base",
           "perl", "bash"}
TOOL_PREFIX = {"bwamem1": "bwa", "bwamem2": "bwa-mem2", "bwa": "bwa", "redux": "hmftools", "esvee": "hmftools",
               "amber": "hmftools", "cobalt": "hmftools", "purple": "hmftools", "sage": "hmftools", "linx": "hmftools",
               "lilac": "hmftools", "orange": "hmftools", "isofox": "hmftools", "virusbreakend": "gridss",
               "gridss": "gridss", "scanpy": "scanpy", "star": "star", "samtools": "samtools", "picard": "picard",
               "gatk": "gatk4", "gatk4": "gatk4", "fastqc": "fastqc", "multiqc": "multiqc", "bcftools": "bcftools",
               "minimap2": "minimap2", "kraken2": "kraken2", "bowtie2": "bowtie2", "hisat2": "hisat2",
               "salmon": "salmon", "kallisto": "kallisto", "cellranger": "cellranger", "alphafold2": "alphafold2",
               "colabfold": "colabfold", "esmfold": "esmfold", "boltz": "boltz", "megahit": "megahit",
               "spades": "spades", "metaspades": "spades", "prokka": "prokka", "bakta": "bakta", "checkm": "checkm",
               "checkm2": "checkm2", "busco": "busco", "quast": "quast", "flye": "flye", "hifiasm": "hifiasm",
               "medaka": "medaka", "deepvariant": "deepvariant", "parabricks": "parabricks", "fastp": "fastp",
               "trimgalore": "trimgalore", "cutadapt": "cutadapt", "bismark": "bismark", "bwameth": "bwameth",
               "methyldackel": "methyldackel", "qualimap": "qualimap", "mosdepth": "mosdepth", "seqkit": "seqkit",
               "bedtools": "bedtools", "deeptools": "deeptools", "macs2": "macs2", "macs3": "macs3",
               "homer": "homer", "diamond": "diamond", "blast": "blast", "mmseqs": "mmseqs2", "hmmer": "hmmer",
               "interproscan": "interproscan", "featurecounts": "featurecounts", "rsem": "rsem", "stringtie": "stringtie",
               "ensemblvep": "ensemblvep", "vep": "ensemblvep", "snpeff": "snpeff", "tabix": "htslib",
               "bgzip": "htslib", "nanoplot": "nanoplot", "porechop": "porechop", "pycoqc": "pycoqc",
               "sourmash": "sourmash", "metaphlan": "metaphlan", "kaiju": "kaiju", "centrifuge": "centrifuge",
               "mzmine": "mzmine", "openms": "openms", "comet": "comet", "msgf": "msgfplus", "sirius": "sirius",
               "pyprophet": "pyprophet", "diann": "diann", "cnvkit": "cnvkit", "manta": "manta", "strelka": "strelka",
               "tiddit": "tiddit", "ascat": "ascat", "freebayes": "freebayes", "mutect2": "gatk4",
               "haplotypecaller": "gatk4", "glnexus": "glnexus", "whatshap": "whatshap", "sniffles": "sniffles",
               "clair3": "clair3", "pbmm2": "pbmm2", "isoseq": "isoseq", "lima": "lima", "ccs": "pbccs",
               "umitools": "umitools", "umi": "umitools", "fgbio": "fgbio", "rustqc": "rustqc", "nacho": "nacho"}
# program names seen in task scripts -> the tool (package) they belong to
SCRIPT_TOOL = {"gatk": "gatk4", "run_deepvariant": "deepvariant", "configurestrelkagermlineworkflow": "strelka",
               "configurestrelkasomaticworkflow": "strelka", "configmanta": "manta", "bedgraphtobigwig": "ucsc",
               "bedclip": "ucsc", "infer_experiment": "rseqc", "read_duplication": "rseqc", "bam_stat": "rseqc",
               "junction_annotation": "rseqc", "read_distribution": "rseqc", "junction_saturation": "rseqc",
               "inner_distance": "rseqc", "tin": "rseqc", "computematrix": "deeptools", "plotprofile": "deeptools",
               "plotheatmap": "deeptools", "plotfingerprint": "deeptools", "last-train": "last", "lastal": "last",
               "vep": "ensemblvep", "siriussearch": "sirius", "bowtie": "bowtie", "bowtie2": "bowtie2",
               "assembly-scan": "assemblyscan", "7za": "utility", "grep": "utility"}


def norm_tool(t):
    if not t:
        return None
    t = t.strip().lower()
    if t in UTILITY:
        return "utility"
    if t == "custom":
        return None
    return t


def tool_from_module(mod):
    if not mod:
        return None
    parts = mod.split("_")
    for i in range(len(parts), 0, -1):
        p = "_".join(parts[:i])
        if p in TOOL_PREFIX:
            return TOOL_PREFIX[p]
    return "utility" if parts[0] in UTILITY else None


LICENSE = [(r"^gpl[ -]?v?3(\.0)?(-or-later|\+)?$", "GPL-3.0-or-later"), (r"^gpl[ -]?v?2(\.0)?(-or-later|\+)?$", "GPL-2.0-or-later"),
           (r"^mit$", "MIT"), (r"^bsd[- ]?3[- ]?clause$", "BSD-3-Clause"), (r"^bsd[- ]?2[- ]?clause$", "BSD-2-Clause"),
           (r"^apache[- ]?(license[- ])?2(\.0)?$", "Apache-2.0"), (r"^lgpl[ -]?v?3(\.0)?$", "LGPL-3.0"),
           (r"^lgpl[ -]?v?2\.1$", "LGPL-2.1"), (r"^agpl[ -]?v?3(\.0)?$", "AGPL-3.0"), (r"^mpl[ -]?2(\.0)?$", "MPL-2.0")]


def license_name(v):
    if not v:
        return None
    s = str(v).strip().strip("[]'\" ")
    for pat, spdx in LICENSE:
        if re.match(pat, s, re.I):
            return spdx
    return s


# ------------------------------------------------------------------ catalog: pipelines and releases
pmeta = {r["pipeline"]: r for r in rows("select * from b.pmeta")}


def pname(p):
    return f"nf-core/{p}" if p in pmeta else f"{p}/"


latest_release, release_order = {}, collections.defaultdict(list)
for w in json.load(open(f"{S}/ext/pipelines.json"))["remote_workflows"]:
    rels = [r for r in w.get("releases", []) if r.get("tag_name") != "dev" and r.get("published_at")]
    rels.sort(key=lambda r: r["published_at"])
    release_order[w["name"]] = [r["tag_name"] for r in rels]
    if rels:
        latest_release[w["name"]] = rels[-1]["tag_name"]

# ------------------------------------------------------------------ root, areas
desc("", "nf-core's AWS megatests bucket. Every nf-core pipeline release, and many development commits, is "
         "tested on full-size data on AWS Batch through Seqera Platform. Published outputs land under "
         "<pipeline>/results-<commit>/, Nextflow's work folders under work/<pipeline>/work-<commit>/ (deleted after "
         "about 30 days), and Nextflow's cloud cache under .cache/. Public and read anonymously. The descriptions, "
         "tags and attributes here were derived from object names, nf-co.re's catalog and docs, and the runs' own "
         "report files; each description says where its words come from (attribute description.source).",
     "hand-written")
attr("", "source", "s3://nf-core-awsmegatests (eu-west-1)")
attr("", "derived.from", "inventory 2026-12-06; nf-co.re pipelines.json, components.json, docs/output; "
                         "pipeline_info, task metadata files and Nextflow's cloud cache")
attr("", "derived.code", "github.com/varveio/varve-examples showcases/nf-core-megatests")

tops = {r["t"]: r for r in rows(r"""select split_part(key,'/',1) t, count(*) n, sum(size) b, max(last_modified) l
                                   from inv where key like '%/%' and split_part(key,'/',1) <> '' group by 1""")}
tag("work/", "area", "work")
tag("work/", "folder.kind", "work-area")
desc("work/", "Nextflow work folders (workDir) of the megatest runs: one folder per task with its .command.* files "
              "and outputs, and stage-<session>/ folders of inputs copied in from elsewhere. Every object here in the listing "
              "was written within the month before it (the oldest on 2026-11-05), so objects here appear to be removed "
              "after about 30 days.", "hand-written")
tag(".cache/", "area", "nextflow-cache")
tag(".cache/", "folder.kind", "nextflow-cache")
desc(".cache/", "Nextflow's cloud cache (NXF_CLOUDCACHE_PATH): for each run session, an index.<run name> file and one "
                "record per task, which Nextflow reads to resume a run. Each record holds the task's status, "
                "resources, script and inputs.", "hand-written")

# ------------------------------------------------------------------ pipelines
work_pipes = {r["p"] for r in rows("select distinct regexp_extract(dir, '^work/([^/]+)/work-', 1) p from tfolder") if r["p"]}
for p in sorted(tops):
    if p in ("work", ".cache") or p not in pmeta:
        continue
    path = f"{p}/"
    m = pmeta[p]
    tag(path, "nf-core.pipeline", p)
    tag(path, "folder.kind", "pipeline")
    tag(path, "area", "results")
    text = re.sub(r"\s*\.\s*$", "", (m["description"] or "nf-core pipeline").strip())
    note = " Archived on nf-co.re." if m["archived"] else ""
    if m["archived"]:
        tag(path, "nf-core.archived", "true")
    n_rel = len(release_order.get(p, []))
    desc(path, f"{pname(p)}: {text}.{note} This folder holds the outputs of nf-core's AWS test runs of the pipeline, "
               f"one results-<commit>/ folder per tested commit" + (f" ({plural(n_rel, 'release')} on nf-co.re)." if n_rel else "."),
         "nf-core-catalog")
    attr(path, "nf-core.homepage", m["homepage"])
    attr(path, "nf-core.topics", m["topics"])
    attr(path, "nf-core.releases", m["n_releases"])
    attr(path, "nf-core.latest-release", latest_release.get(p))
for p in sorted(work_pipes):
    path = f"work/{p}/"
    if p in pmeta:
        tag(path, "nf-core.pipeline", p)
    tag(path, "folder.kind", "work-pipeline")
    desc(path, f"Nextflow work folders of {pname(p)} test runs, one work-<commit>/ per tested commit.")

# ------------------------------------------------------------------ runs
rel = {f"{r['pipeline']}/{r['runfolder']}/": r for r in rows("select * from b.release_folders")}
other_tag = {f"{r['pipeline']}/{r['runfolder']}/": r["other_pipeline_tag"] for r in rows("select * from b.runs_rel where other_pipeline_tag is not null")}
runs = rows("select * from run")
run_by_id = {r["run_id"]: r for r in runs}
by_rf = collections.defaultdict(list)
by_dir = collections.defaultdict(list)
for r in runs:
    by_rf[r["results_folder"]].append(r)
    by_dir[r["run_dir"]].append(r)
for v in list(by_rf.values()) + list(by_dir.values()):
    v.sort(key=run_sort_key)

errors = {}
for line in open(f"{S}/build/errors.tsv"):
    k, ex, proc, msg = (line.rstrip("\n").split("\t") + ["", "", "", ""])[:4]
    msg = re.split(r"\(\[", ANSI.sub("", msg))[0].strip()
    errors[k] = (ex if ex not in ("null", "") else None, proc or None, None if re.fullmatch(r"/?(None|null)?", msg) else msg)


def run_error(r):
    return errors.get(r["report_key"] or "") or (None, None, None)


def outcome(rs):
    """succeeded, failed (no run succeeded), failed-latest (an earlier one did), no-report."""
    st = [r["status"] for r in rs if r["status"]]
    if not st:
        return "no-report"
    if st[-1] == "succeeded":
        return "succeeded"
    return "failed-latest" if "succeeded" in st else "failed"


def ref_of(p, name):
    """release / dev / commit label of a results-<x> or work-<x> name."""
    x = re.sub(r"^(results|work)-", "", name)
    rf = f"{p}/results-{x}/"
    if rf in rel:
        return "release", rel[rf]["tag_name"], rf
    if x == "dev" or x.startswith("dev"):
        return "dev", "dev", rf
    if re.fullmatch(r"test-[0-9a-f]{40}", x):
        return "test-profile", x[5:12], rf
    if re.match(r"[0-9a-f]{40}", x):
        return "commit", x[:7], rf
    return "other", x, rf


def ref_words(p, kind, label):
    if kind == "release":
        return f"{pname(p)} {label}"
    if kind == "dev":
        return f"{pname(p)} dev branch"
    if kind in ("commit", "test-profile"):
        return f"{pname(p)} at commit {label}"
    return pname(p) if label in (None, "?") else f"{pname(p)} ({label})"


def test_words(size):
    return {"full": "full-size test", "small": "small test"}.get(size, "test")


# ------------------------------------------------------------------ results folders
for r in rows("select * from rfolder"):
    path, p, folder = r["rf"], r["pipeline"], r["folder"]
    tag(path, "area", "results")
    tag(path, "folder.kind", "results-folder")
    if p in pmeta:
        tag(path, "nf-core.pipeline", p)
    sha = re.search(r"([0-9a-f]{40})", folder)
    if sha:
        attr(path, "git.commit", sha.group(1))
    kind, label, _ = ref_of(p, folder)
    tag(path, "nf-core.ref", kind)
    rr = rel.get(path)
    if rr:
        tag(path, "nf-core.release", f"{p}@{rr['tag_name']}")
        attr(path, "nf-core.version", rr["tag_name"])
        tag(path, "nf-core.release-status", "latest" if latest_release.get(p) == rr["tag_name"] else "superseded")
        attr(path, "nf-core.release-date", day(rr["published_at"]))
        attr(path, "nf-core.release-url", rr["release_url"])
        attr(path, "nf-core.docs-url", rr["output_doc_url"])
        attr(path, "nextflow.requirement", (rr["nextflow_version"] or "").lstrip("!") or None)
        attr(path, "nf-core.modules", rr["n_modules"])
        if rr["plugins"]:
            attr(path, "nextflow.plugins", rr["plugins"])
    if r["last_write"] is not None:
        tag(path, "written.year", str(r["last_write"])[:4])
    attr(path, "written.first", day(r["first_write"]))
    attr(path, "written.last", day(r["last_write"]))
    rs = by_rf.get(path, [])
    attr(path, "nextflow.runs", len(rs))
    if rs:
        attr(path, "nextflow.runs-failed", sum(1 for x in rs if x["status"] == "failed"))
    sizes = {test_size(x["profile"]) for x in rs} - {None}
    size = sizes.pop() if len(sizes) == 1 else None
    if rr:
        newer = latest_release.get(p)
        head = f"Results of {pname(p)} {rr['tag_name']} (released {day(rr['published_at'])}; " + \
               (f"superseded by {newer})" if newer and newer != rr["tag_name"] else "the latest release)")
    elif kind == "dev":
        head = f"Results of {pname(p)}'s dev branch, where every dev-branch test run writes"
    elif kind in ("commit", "test-profile"):
        head = f"Results of {pname(p)} at commit {label}, which is not a release commit"
    else:
        head = f"Results folder of {pname(p)} with a non-standard name ({folder})"
    head += f", from {test_words(size)} runs." if size else ", from test runs."
    if rs:
        last = rs[-1]
        when = day(launch_ts(last))
        if len(rs) == 1:
            head += f" One run, which {last['status'] or 'left no report'}" + (f" on {when}." if when else ".")
        else:
            st = collections.Counter(x["status"] or "no report" for x in rs)
            head += f" {len(rs)} runs (" + ", ".join(f"{n} {s}" for s, n in sorted(st.items())) + \
                    f"); the latest {last['status'] or 'left no report'}" + (f" on {when}." if when else ".")
    else:
        head += " No run report was saved here."
    if r["objects"] == r["pi_objects"] and r["objects"]:
        head += " It holds only run records (pipeline_info); no outputs were published."
    if path in other_tag:
        attr(path, "note", f"The folder name is a release commit of {other_tag[path]}, not of {p}: an outdir set by mistake (inferred).")
        head += f" Its name is a release commit of {other_tag[path]}, not of {p}."
    desc(path, head)

# ------------------------------------------------------------------ run outdirs
failed_run_task = {}  # task folder that failed a run -> that run's outdir
params = {r["run_id"]: r for r in rows("select * from run_param_wide")}
co2 = {r["run_id"]: r for r in rows("select * from run_co2")}
sheet = {r["run_dir"]: r for r in rows("select run_dir, max(samples) samples from sheet group by 1")}
mqc_samples = {r["run_dir"]: r["samples"] for r in rows("select run_dir, max(samples) samples from mqc_general_stats group by 1")}
software = collections.defaultdict(set)
for r in rows("select distinct run_dir, tool, version from versions where tool is not null"):
    software[r["run_dir"]].add(f"{r['tool']} {r['version']}")
pi_kinds = collections.defaultdict(collections.Counter)
for r in rows("select run_dir, kind, count(*) n from pi_file group by all"):
    pi_kinds[r["run_dir"]][r["kind"]] += r["n"]
PI_WORDS = [("execution_report", "execution reports"), ("execution_trace", "traces"), ("execution_timeline", "timelines"),
            ("pipeline_dag", "DAGs"), ("params_json", "params files"), ("software_versions", "software versions"),
            ("samplesheet_valid", "the validated sample sheet"), ("bco_manifest", "a BioCompute Object"),
            ("co2_summary", "a CO2 footprint")]


def num(v):
    m = re.match(r"\s*([0-9.]+)", str(v or ""))
    return float(m.group(1)) if m else None


for rd, rs in by_dir.items():
    if not rd:
        continue
    path, last = rd, rs[-1]
    rf = last["results_folder"] or ""
    p = last["top"]
    is_rf = path == rf
    if not is_rf:
        tag(path, "folder.kind", "results-variant")
        rest = path[len(rf):].strip("/") if rf and path.startswith(rf) else ""
        if rest and "/" not in rest:
            tag(path, "nextflow.variant", rest)
    oc = outcome(rs)
    tag(path, "nextflow.run-outcome", oc)
    tp = test_profile(last["profile"])
    tag(path, "nextflow.profile", tp)
    attr(path, "nextflow.profile-full", last["profile"])
    size = test_size(last["profile"])
    tag(path, "nf-core.test-size", size)
    tag(path, "compute", compute_kind(path, last["profile"]))
    tag(path, "nextflow.version", nfminor(last["nextflow"]))
    if last["fusion"] is not None:
        tag(path, "seqera.fusion", str(last["fusion"]).strip().lower())
    attr(path, "nextflow.latest-status", last["status"] or "no-report")
    attr(path, "nextflow.run-name", last["run_name"])
    attr(path, "nextflow.session", last["session"])
    attr(path, "nextflow.started", launch_ts(last))
    attr(path, "nextflow.duration-s", last["duration_s"])
    attr(path, "nextflow.cpu-hours", last["cpu_hours"])
    attr(path, "nextflow.tasks-succeeded", last["n_succeeded"])
    attr(path, "nextflow.tasks-cached", last["n_cached"])
    attr(path, "nextflow.tasks-failed", last["n_failed"])
    attr(path, "nextflow.version-full", last["nextflow"])
    attr(path, "nextflow.commit", last["commit"])
    attr(path, "git.revision", last["revision"])
    attr(path, "nextflow.work-dir", last["work_dir"])
    attr(path, "nextflow.resumed", bool(last["resumed"]) if last["resumed"] is not None else None)
    attr(path, "nextflow.retries", last["n_retries"] if last["n_retries"] else None)
    attr(path, "seqera.fusion-version", last["fusion_version"])
    if last["commit"] and p and "/" in rf:
        rk, rl, _ = ref_of(p, "results-" + last["commit"])
        if rk == "release" and ref_of(p, rf.split("/")[1])[0] != "release":
            attr(path, "nf-core.release-tested", f"{p}@{rl}")
    attr(path, "nf-core.workflow-description", last["wf_description"])
    if len(rs) > 1 and not is_rf:
        attr(path, "nextflow.runs", len(rs))
        attr(path, "nextflow.runs-failed", sum(1 for x in rs if x["status"] == "failed"))
    pr = params.get(last["run_id"])
    if pr:
        for k in ("genome", "aligner"):
            tag(path, f"params.{k}", pr.get(k))
        attr(path, "params.tools", pr.get("tools"))
        attr(path, "params.input", pr.get("input"))
        attr(path, "params.profile-description", pr.get("config_profile_description"))
    if last["run_id"] in co2:
        attr(path, "co2e-g", num(co2[last["run_id"]]["co2e"]))
        attr(path, "energy-wh", num(co2[last["run_id"]]["energy"]))
    if rd in sheet and sheet[rd]["samples"]:
        attr(path, "samples", sheet[rd]["samples"])
    elif mqc_samples.get(rd):
        attr(path, "samples", mqc_samples[rd])
    if software.get(rd):
        sw = sorted(software[rd], key=lambda x: (x.lower(), x))
        attr(path, "nextflow.software", "; ".join(sw)[:2000])
        attr(path, "nextflow.software-count", len(sw))
    ex, proc, msg = run_error(last)
    fc = None
    if last["status"] == "failed":
        fc = failure_class(ex, msg)
        tag(path, "nextflow.failure", fc)
        attr(path, "error.exit-code", int(ex) if ex and re.fullmatch(r"-?\d+", ex) else None)
        attr(path, "error.process", proc)
        attr(path, "error.message", msg)
        ewd = last["err_workdir"] or ""
        if ewd.startswith("s3://nf-core-awsmegatests/"):
            td = ewd[len("s3://nf-core-awsmegatests/"):].rstrip("/") + "/"
            attr(path, "error.task-dir", td)
            failed_run_task[td] = path
    # description
    kind, label, _ = ref_of(p, rf.split("/")[1]) if "/" in rf else ("other", "?", None)
    who = ref_words(p, kind, label)
    var = item(path)["tags"].get("nextflow.variant")
    when = day(launch_ts(last))
    counts = [(n, w) for n, w in ((last["n_succeeded"], "succeeded"), (last["n_cached"], "cached"), (last["n_failed"], "failed")) if n]
    tasks = (f"{plural(counts[0][0], 'task')} {counts[0][1]}" + "".join(f", {n} {w}" for n, w in counts[1:])) if counts else ""
    inner = "; ".join(x for x in (tasks, f"{last['cpu_hours']} CPU hours" if last["cpu_hours"] else None) if x)
    facts = (dur(last["duration_s"]) or "") + (f" ({inner})" if inner and last["duration_s"] else inner)
    if is_rf:
        text = item(path).get("description", f"Results of {who}.")
    else:
        text = f"Results of {who}" + (f", variant {var}" if var else "") + f", {test_words(size)}" + (f" (profile {tp})" if tp else "") + "."
        if last["status"]:
            text += f" Latest run {last['run_name']} {last['status']}" + (f" on {when}" if when else "") + "."
        else:
            text += " No execution report was saved for the latest run; its outcome is unknown."
        if len(rs) > 1:
            text += f" {len(rs)} runs wrote here; {sum(1 for x in rs if x['status'] == 'succeeded')} succeeded."
    if last["status"] and facts:
        text += (" It took " if len(rs) == 1 else " The latest run took ") + facts + "."
    if fc:
        step = (proc or "").split(":")[-1].strip() if proc else None
        step = re.sub(r"\s*\((null|None)?\)$", "", step) if step else step
        if fc == "other" and msg:
            text += f" It failed{' in ' + step if step else ''}: {sentence(msg, 160)}"
        else:
            text += f" It failed{' in ' + step if step else ''}: {FAILURE_WORDS.get(fc, fc)}" + (f" ({sentence(msg, 140).rstrip('.')})." if msg else ".")
    if last["nextflow"]:
        text += f" Nextflow {last['nextflow']}" + (", Fusion" if str(last["fusion"]).strip() == "true" else "") + "."
    desc(path, text)
    pi = f"{rd}pipeline_info/"
    tag(pi, "folder.kind", "pipeline-info")
    tag(pi, "data.kind", "run-provenance")
    present = [w for k, w in PI_WORDS if pi_kinds[rd][k]]
    first = day(launch_ts(rs[0]))
    span = f" ({first} to {when})" if first and when and first != when else (f" ({when})" if when else "")
    listing = ""
    if present:
        listing = ": " + (", ".join(present[:-1]) + " and " + present[-1] if len(present) > 1 else present[0])
    desc(pi, f"Nextflow's records of {plural(len(rs), 'launch')} of {who}{span}{listing}.")

# ------------------------------------------------------------------ output folders (nf-core docs)
edam_label = {r["edam_id"]: r["label"] for r in rows("select edam_id,label from b.edam_lab")}
kinds = {r["outdir"].rstrip("/") + "/" + r["outdir_child"] + "/": (r["data_kind"], r["edam"]) for r in rows("""
  with k as (select o.outdir, o.outdir_child, d.data_kind, d.edam_format edam, sum(o.size) b
             from b.obj o join b.objkind ok using(key) join b.kind_def d on d.kind=ok.kind
             where o.outdir_child is not null and d.data_kind not in ('nextflow-infra')
             group by all)
  select outdir, outdir_child, first(data_kind order by b desc, data_kind, edam) data_kind,
         first(edam order by b desc, data_kind, edam) edam from k group by all""")}
od_cols = {r[0] for r in c.execute("describe b.od_children_m").fetchall()}
od_stats = {r["d"]: r for r in rows("""select rtrim(outdir, '/') || '/' || outdir_child || '/' d,
                                             count(*) filter (where not ends_with(key, '/')) n, sum(size) b,
                                             count(*) filter (where ends_with(key, '/')) markers
                                      from b.obj where outdir_child is not null group by 1""")}


def set_data(path, dk, edam):
    if dk:
        tag(path, "data.kind", DATA_KIND.get(dk, dk))
    if edam:
        label = edam_label.get(edam, edam)
        tag(path, "data.format", fmt(label))
        if str(edam).startswith("format_"):
            attr(path, "edam.format-id", edam)


def tidy_doc(section, text):
    t = re.sub(r"\s+", " ", (text or "")).strip()
    t = t.replace("[template] Per-sample/group results folder; nf-core docs describe it as",
                  "A per-sample or per-group folder; the docs describe it as").replace("[template] ", "")
    title = (section or "").split(">")[-1].strip()
    if title and t.lower().startswith(title.lower()):
        rest = t[len(title):].strip(" :-")
        if rest[:1].isupper():
            t = rest
    return title, t


for r in rows("select * from b.od_children_m"):
    if not r["outdir_child"] or r["outdir_child"].startswith("(") or r["confidence"] == "n/a (files at outdir root)" \
            or r["outdir_child"] == "pipeline_info":
        continue
    path = r["outdir"].rstrip("/") + "/" + r["outdir_child"] + "/"
    if path in by_dir:
        continue
    p = r["pipeline"]
    tag(path, "folder.kind", "output")
    dk = kinds.get(path)
    if dk:
        set_data(path, dk[0], dk[1])
    st = od_stats.get(path)
    if st and st["n"]:
        size_words = f" {plural(st['n'], 'file')}, {human(st['b'])}." if st["b"] else f" {plural(st['n'], 'empty file')}."
    elif st:
        size_words = f" No files are left in it, only {plural(st['markers'], 'empty folder marker')}."
        tag(path, "folder.contents", "markers-only")
    else:
        size_words = ""
    text = r["doc_description"] if r["confidence"] in ("high", "medium", "low") else None
    files = r.get("doc_files") if "doc_files" in od_cols else None
    if text or files:
        title, t = tidy_doc(r["doc_section"], text) if text else ((r["doc_section"] or "").split(">")[-1].strip(), "")
        if files and len(t) < 40:
            t = (t + " " if t else "") + "Files: " + files
        lead = f"{title} output of {pname(p)}: " if title and title.lower() not in t.lower()[:len(title) + 20] else f"Output of {pname(p)}: "
        desc(path, lead + sentence(t, 420) + size_words + f" (from the {r['doc_version']} output docs)", "nf-core-docs")
        attr(path, "nf-core.docs-url", r["doc_url"])
        attr(path, "nf-core.docs-version", r["doc_version"])
        attr(path, "nf-core.docs-match", r["confidence"])
        if "match_basis" in od_cols:
            attr(path, "nf-core.docs-match-basis", r["match_basis"])
        attr(path, "nf-core.docs-version-basis", r["doc_basis"])
    elif r["confidence"] == "module" and r.get("module"):
        md = sentence(r.get("module_description") or "", 300)
        desc(path, f"Probably output of the nf-core module {r['module']}" + (f": {md}" if md else ".") + size_words +
             f" The {r['doc_version'] or 'available'} output docs do not describe this folder; matched by its name.",
             "nf-core-catalog")
        attr(path, "nf-core.docs-match", "module")
        attr(path, "module.nf-core-equivalent", r["module"])
        if "match_basis" in od_cols:
            attr(path, "nf-core.docs-match-basis", r["match_basis"])
    else:
        what = f" Mostly {edam_label.get(dk[1], dk[1])} files." if dk and dk[1] else ""
        desc(path, f"Output folder {r['outdir_child']}/ of {pname(p)}; the {r['doc_version'] or 'available'} output docs "
                   f"do not describe it.{what}{size_words}")

# ------------------------------------------------------------------ work folders, stage folders
work_dirs_of_runs = collections.defaultdict(list)
for r in runs:
    w = re.sub(r"^(s3://nf-core-awsmegatests/|/fusion/s3/nf-core-awsmegatests/)", "", str(r["work_dir"] or "")).rstrip("/") + "/"
    work_dirs_of_runs[w].append(r)
for r in rows("""select root, any_value(pipeline) p, count(*) n, sum(bytes) b, min(first_write) f, max(last_write) l
                 from tfolder where kind='task' group by 1"""):
    path = r["root"]
    tag(path, "folder.kind", "work-folder")
    attr(path, "task-folders", r["n"])
    m = re.match(r"work/([^/]+)/work-([^/]+)/(.*)$", path)
    if not m:
        desc(path, f"Nextflow work folder outside the usual work/<pipeline>/work-<commit>/ layout: {plural(r['n'], 'task folder')}, "
                   f"{human(r['b'])}, written {span_words(r['f'], r['l'])}.")
        continue
    p, x, var = m.group(1), m.group(2), m.group(3).strip("/")
    kind, label, rf = ref_of(p, "work-" + x)
    parent = f"work/{p}/work-{x}/"
    tag(parent, "folder.kind", "work-folder")
    tag(parent, "nf-core.ref", kind)
    if p in pmeta:
        tag(parent, "nf-core.pipeline", p)
    if kind == "release":
        tag(parent, "nf-core.release", f"{p}@{label}")
        tag(parent, "nf-core.release-status", "latest" if latest_release.get(p) == label else "superseded")
    if rf in items:
        attr(parent, "nextflow.results-folder", rf)
    linked = work_dirs_of_runs.get(path) or work_dirs_of_runs.get(parent)
    pub = ""
    if rf in items:
        pub = f" Published outputs are in {rf}" if linked else f" Published outputs are probably in {rf}"
    who = ref_words(p, kind, label)
    if var:
        leaf = var.split("/")[-1]
        tag(path, "folder.kind", "work-variant")
        tag(path, "nextflow.variant", leaf)
        if PROFILE_TEST.match(leaf):
            tag(path, "nextflow.profile", leaf)
            tag(path, "nf-core.test-size", test_size(leaf))
        tag(path, "compute", compute_kind(var))
        if not item(parent).get("description"):
            desc(parent, f"Nextflow work folder of test runs of {who}, one subfolder per test variant.{pub}")
    desc(path, (f"Variant {var} of the " if var else "The ") + f"Nextflow work folder of test runs of {who}: "
               f"{plural(r['n'], 'task folder')}, {human(r['b'])}, written {span_words(r['f'], r['l'])}.{pub}")

session_run = collections.defaultdict(list)
for r in rows("select * from session_run"):
    session_run[r["session"]].append(r)


def session_words(s):
    rs = [run_by_id[x["run_id"]] for x in session_run.get(s, []) if x["run_id"] in run_by_id]
    if not rs:
        return None, None
    r = sorted(rs, key=run_sort_key)[-1]
    rf = r["results_folder"] or ""
    kind, label, _ = ref_of(r["top"], rf.split("/")[1]) if "/" in rf else ("other", "?", None)
    return r, f"run {r['run_name']} of {ref_words(r['top'], kind, label)}" + (f" on {day(launch_ts(r))}" if launch_ts(r) else "")


for r in rows("""select regexp_extract(dir, '^(.*?stage-[^/]+/)', 1) dir, any_value(stage_session) stage_session,
                       sum(objects) objects, sum(bytes) bytes from tfolder where kind='stage' group by 1"""):
    path = r["dir"]
    tag(path, "folder.kind", "staged-inputs")
    attr(path, "nextflow.session", r["stage_session"])
    run, words = session_words(r["stage_session"])
    if run:
        attr(path, "nextflow.run-name", run["run_name"])
    desc(path, f"Input files that Nextflow copied in from remote locations for {words or 'session ' + str(r['stage_session'])}: "
               f"{plural(r['objects'], 'object')}, {human(r['bytes'])}.")

# ------------------------------------------------------------------ tasks
mods = {r["module"]: r for r in rows("select * from b.module_map")}
mod_names = sorted(mods, key=len, reverse=True)
tkind = {r["task_dir"].rstrip("/") + "/": (r["dk"], r["edam"]) for r in rows("""
  with k as (select o.task_dir, d.data_kind, d.edam_format edam, sum(o.size) b
             from b.obj o join b.objkind ok using(key) join b.kind_def d on d.kind=ok.kind
             where o.task_dir is not null and d.data_kind not in ('nextflow-infra','scratch-temp','logs') and o.size >= 400
             group by all)
  select task_dir, first(data_kind order by b desc, data_kind, edam) dk, first(edam order by b desc, data_kind, edam) edam
  from k group by all""")}
inferred = {r["task_dir"].rstrip("/") + "/": r for r in rows("select * from b.task_mod where confidence in ('high','medium')")}
oom = {r["dir"]: r["k"] for r in rows("""select dir, try_cast("cgroup.memory_oom_kills" as bigint) k from task_fusion
                                         where try_cast("cgroup.memory_oom_kills" as bigint) > 0""")}
links = {r["dir"]: r for r in rows("select * from task_link")}
fusion = {r["dir"]: r for r in rows("""select dir, try_cast("cgroup.memory_peak" as bigint) mem, try_cast("proc.realtime" as bigint) ms
                                       from task_fusion""")}
script_tool = {r["dir"]: r for r in rows("select * from task_tool")} if has_table("task_tool") else {}
task_err = {r["dir"]: r for r in rows("select * from task_error")} if has_table("task_error") else {}
task_vers = collections.defaultdict(list)
for r in rows("select distinct dir, tool, version from task_versions where tool is not null order by dir, tool, version"):
    task_vers[r["dir"]].append(f"{r['tool']} {r['version']}")
lineage = collections.defaultdict(set)
if has_table("task_inputs"):
    for r in rows("select dir, upstream_dir from task_inputs"):
        lineage[r["dir"]].add(r["upstream_dir"])


def nfcore_alias(mod):
    """A pipeline-local module named after an nf-core module plus a suffix (bedtools_genomecov_fw)."""
    for name in mod_names:
        if mod.startswith(name + "_") and len(name) >= 5:
            return name
    return None


EXIT_WORDS = {143: "killed (exit 143: the run was stopped or its cloud instance was reclaimed)",
              137: "killed (exit 137: out of memory, or killed by the system)",
              130: "interrupted (exit 130)", 140: "stopped at its time limit (exit 140)"}
STATUS_WORDS = {"succeeded": "Succeeded", "started-no-exit": "Started but wrote no exit code (killed, or the run was stopped)",
                "submitted-not-started": "Submitted but never started", "no-command-files": "Has no Nextflow command files",
                "exitcode-unreadable": "Its exit code file is unreadable"}
for r in rows("select * from task"):
    path = r["dir"]
    status = r["folder_status"]
    if status == "no-command-files" and "/stage/" in path:
        tag(path, "folder.kind", "staged-inputs")
        desc(path, f"Input files that Nextflow copied in for a run (old layout): {plural(r['objects'], 'object')}, {human(r['bytes'])}.")
        continue
    tag(path, "folder.kind", "task")
    tag(path, "nextflow.task-status", status)
    mod = (r["module"] or "").lower() or None
    basis = "command.run" if mod else None
    if not mod and path in inferred:
        mod, basis = inferred[path]["module"], "inferred from file names"
    mm = mods.get(mod) if mod else None
    alias = nfcore_alias(mod) if mod and not mm else None
    if alias:
        mm = mods[alias]
    if mod:
        tag(path, "module", mod)
        tag(path, "module.source", "nf-core/modules" if mods.get(mod) else "pipeline-local")
        if basis != "command.run":
            attr(path, "module.basis", basis)
        if alias:
            attr(path, "module.nf-core-equivalent", alias)
    tool = None
    if mm:
        attr(path, "module.url", mm["module_url"])
        attr(path, "tool.homepage", mm["tool_homepage"])
        attr(path, "tool.doi", mm["tool_doi"])
        attr(path, "tool.license", license_name(mm["tool_license"]))
        t0 = re.sub(r"[^a-z0-9]", "", (mm["tools"] or "").split(",")[0].lower())
        if mm["biotools"] and t0 and t0[:4] in re.sub(r"[^a-z0-9]", "", mm["biotools"].lower()):
            attr(path, "biotools.id", mm["biotools"])
        if mm["tools"]:
            tool = norm_tool(mm["tools"].split(",")[0])
    if not tool and mod:
        tool = tool_from_module(mod)
    stt = script_tool.get(path)
    if not tool and stt and stt.get("tool"):
        tool = norm_tool(SCRIPT_TOOL.get(stt["tool"], stt["tool"]))
        if tool:
            attr(path, "tool.basis", "the task's script")
    if stt:
        attr(path, "task.script-language", stt.get("lang"))
    tag(path, "tool", tool)
    tk = tkind.get(path)
    if tk:
        set_data(path, tk[0], tk[1])
    # the run(s) this task belongs to
    ln = links.get(path) or {}
    run_ids = sorted(set((ln.get("runs_via_cache") or []) + (ln.get("runs_via_trace") or [])))
    trs = [run_by_id[x] for x in run_ids if x in run_by_id]
    link_basis = "cache or trace"
    m = re.match(r"work/([^/]+)/work-([^/]+)/", path)
    if not trs and m:
        trs = [x for x in by_rf.get(f"{m.group(1)}/results-{m.group(2)}/", [])]
        link_basis = "folder names (work-<x> and results-<x>)"
    if trs:
        attr(path, "nextflow.run-link-basis", link_basis)
        st_runs = {x["status"] for x in trs}
        tag(path, "nextflow.run-outcome", "succeeded" if "succeeded" in st_runs else "failed" if "failed" in st_runs else "no-report")
        lr = sorted(trs, key=run_sort_key)[-1]
        attr(path, "nextflow.run-name", lr["run_name"])
        attr(path, "nextflow.results-folder", lr["run_dir"])
        tag(path, "nf-core.test-size", test_size(lr["profile"]))
    elif m and f"{m.group(1)}/results-{m.group(2)}/" in items:
        tag(path, "nextflow.run-outcome", "no-report")
        attr(path, "nextflow.results-folder", f"{m.group(1)}/results-{m.group(2)}/")
        attr(path, "nextflow.run-link-basis", "folder names; the results folder has no run report")
    else:
        tag(path, "nextflow.run-outcome", "unlinked")
    if r["cache_run_names"] is not None and len(r["cache_run_names"]):
        attr(path, "nextflow.run-names", ", ".join(sorted(r["cache_run_names"])))
    is_oom = path in oom
    fc = task_failure(r, is_oom)
    tag(path, "nextflow.failure", fc)
    attr(path, "nextflow.process", r["process"])
    attr(path, "nextflow.task-tag", r["tag"])
    attr(path, "task.container", r["container"])
    attr(path, "task.exit-code", r["exitcode"])
    fu = fusion.get(path) or {}
    realtime_ms = r["realtime_ms"] if r["realtime_ms"] is not None else fu.get("ms")
    attr(path, "task.realtime-s", round(realtime_ms / 1000, 1) if realtime_ms is not None else None)
    attr(path, "task.peak-rss-bytes", r["peak_rss"])
    if r["peak_rss"] is None and fu.get("mem"):
        attr(path, "task.cgroup-peak-bytes", fu["mem"])
    attr(path, "task.cpu-pct", r["cpu_pct"])
    attr(path, "task.read-bytes", r["read_bytes"])
    attr(path, "task.write-bytes", r["write_bytes"])
    attr(path, "task.cpu-model", r["cpu_model"])
    if is_oom:
        attr(path, "task.oom-kills", oom[path])
    if task_vers.get(path):
        attr(path, "task.software", "; ".join(task_vers[path])[:1000])
    if stt:
        attr(path, "task.command", stt.get("command"))
    te = task_err.get(path)
    if te and fc:
        attr(path, "task.error", te.get("line"))
    if lineage.get(path):
        attr(path, "task.inputs-from", len(lineage[path]))
    # description: step, sample, pipeline, what the tool does, outcome
    step = (mod or (r["process"] or "").split(":")[-1].lower() or "").replace("_", " ").strip() or None
    whose = ""
    if m:
        k, lab, _ = ref_of(m.group(1), "work-" + m.group(2))
        whose = f" of {ref_words(m.group(1), k, lab)}"
    mdesc = (mm or {}).get("description")
    if mdesc:
        mdesc = re.split(r"(?<=[a-z0-9)])\. ", mdesc.strip())[0].rstrip(".").replace("for RNA-Se ", "for RNA-Seq ")
    head = (f"Nextflow task {step}" if step else "Nextflow task") + (f" on {r['tag']}" if r["tag"] else "") + whose + "."
    if mdesc:
        head += f" {mdesc[0].upper() + mdesc[1:]}."
    elif tool and tool != "utility":
        head += f" Runs {tool}."
    if status == "failed":
        out = EXIT_WORDS.get(r["exitcode"], f"failed with exit code {r['exitcode']}")
        out = out[0].upper() + out[1:]
    else:
        out = STATUS_WORDS.get(status, status or "Unknown status")
    if realtime_ms:
        out += f" after {dur(realtime_ms / 1000)}"
    if r["peak_rss"]:
        out += f", peak memory {human(r['peak_rss'])}"
    elif fu.get("mem"):
        out += f", container peak memory {human(fu['mem'])}"
    if is_oom:
        out += ", out-of-memory kill recorded"
    if te and fc and te.get("line"):
        out += f". Last error line: {sentence(te['line'], 160)}"
    if not out.endswith((".", "…")):
        out += "."
    desc(path, head + " " + out, "nf-core-catalog" if mdesc else "facts")

# ------------------------------------------------------------------ cache sessions
for r in rows("select session, list(run_name order by run_name) names, sum(n_records) n from cache_index group by 1"):
    path = f".cache/{r['session']}/"
    tag(path, "folder.kind", "cache-session")
    attr(path, "nextflow.session", r["session"])
    attr(path, "nextflow.run-names", ", ".join(sorted(r["names"])))
    run, words = session_words(r["session"])
    if run and run["top"] in pmeta:
        tag(path, "nf-core.pipeline", run["top"])
        attr(path, "nextflow.results-folder", run["run_dir"])
    desc(path, f"Nextflow's resume cache of {words or 'run ' + ', '.join(r['names'])}: {plural(r['n'], 'task record')}.")

# ------------------------------------------------------------------ reviewed folders outside the standard layout
KMAP = {"work-directory": "work-folder", "platform-test": "platform-test", "benchmark": "benchmark", "staged-inputs": "staged-inputs",
        "pipeline-input-data": "test-inputs", "reference-data": "reference-data", "ad-hoc-run": "ad-hoc-run",
        "run-named-outdir": "ad-hoc-run", "misdirected-outdir": "ad-hoc-run", "old-layout": "misc",
        "named-deleteme": "misc", "old-pipeline-name": "misc", "studios-checkpoint": "platform-test",
        "folder-marker": "misc", "publication-artifact": "misc",
        "licensed-software": "misc", "infra-test": "platform-test", "reference-result": "benchmark"}
AREA = {"platform-test": "platform-test", "benchmark": "benchmark", "test-inputs": "test-inputs",
        "reference-data": "reference-data", "ad-hoc-run": "other", "misc": "other", "work-folder": "work",
        "staged-inputs": "work"}
DATA = {"test-inputs": "reads", "reference-data": "reference-database"}
reviewed_folders = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "data", "reviewed-folders.json")))
keys = {r["key"] for r in rows("select key from b.inv where key in (select unnest(?))".replace("?", "['" + "','".join(
    i["key"].replace("'", "''") for i in reviewed_folders) + "']"))}
for i in reviewed_folders:
    k = i["key"]
    if not k.endswith("/") and k not in keys:
        continue
    raw_kinds = re.findall(r"kind:([a-z-]+)", i["tags"])
    ks = [KMAP[x] for x in raw_kinds if x in KMAP]
    if not ks:
        continue
    tag(k, "folder.kind", ks[0])
    attr(k, "folder.note", raw_kinds[0])
    if "/" not in k.rstrip("/"):
        tag(k, "area", AREA.get(ks[0], "other"))
    elif ks[0] in ("test-inputs", "reference-data", "benchmark", "platform-test"):
        tag(k, "area", AREA[ks[0]])
    if ks[0] in DATA:
        tag(k, "data.kind", DATA[ks[0]])
    pipes = [x for x in re.findall(r"pipeline:([a-z0-9_.-]+)", i["tags"]) if x in pmeta]
    if pipes and "/" not in k.rstrip("/"):
        tag(k, "nf-core.pipeline", pipes[0])
    desc(k, i["desc"], "ai-review")
    conf = re.split(r"[;(]", i["conf"])[0].strip().lower()
    attr(k, "derived.confidence", "high" if conf.startswith("high") else "medium" if conf.startswith("medium") else "low" if conf else None)

# every remaining top-level prefix gets an area
for p, r in tops.items():
    path = f"{p}/"
    if p in ("work", ".cache"):
        continue
    it = item(path)
    if "area" not in it["tags"]:
        tag(path, "area", "results" if p in pmeta else "other")
    if "folder.kind" not in it["tags"]:
        tag(path, "folder.kind", "pipeline" if p in pmeta else "misc")
    if not it.get("description"):
        desc(path, f"Top-level folder {p}/, not a pipeline listed on nf-co.re: {plural(r['n'], 'object')}, {human(r['b'])}, "
                   f"last written {day(r['l'])}.")

# ------------------------------------------------------------------ tasks whose failure stopped a run
for td, outdir in sorted(failed_run_task.items()):
    if items.get(td, {}).get("tags", {}).get("folder.kind") == "task":
        attr(td, "task.failed-run", outdir)
        d = item(td).get("description")
        if d:
            desc(td, d + f" Its failure stopped the run whose outputs are in {outdir}.",
                 item(td)["attributes"].get("description.source", "facts"))

# ------------------------------------------------------------------ tools of output folders
# An output folder named after a tool that tasks ran (fastqc/, salmon/, star_salmon/) gets that tool,
# so grouping by tool covers results as well as work.
OUT_TOOL_ALIAS = {"star_salmon": "star", "star_rsem": "star", "trim_galore": "trimgalore", "bwamem2": "bwamem2",
                  "bwa-mem2": "bwamem2", "bwa_mem2": "bwamem2", "hisat2_index": "hisat2", "salmon_quant": "salmon",
                  "kallisto_quant": "kallisto", "picard_metrics": "picard"}
known_tools = {it["tags"]["tool"] for it in items.values() if it["tags"].get("folder.kind") == "task" and it["tags"].get("tool")}
known_tools.discard("utility")
for path, it in list(items.items()):
    if it["tags"].get("folder.kind") != "output" or it["tags"].get("tool"):
        continue
    name = path.rstrip("/").rsplit("/", 1)[-1].lower()
    t = OUT_TOOL_ALIAS.get(name, name)
    if t in known_tools:
        tag(path, "tool", t)
        attr(path, "tool.basis", "the folder's name")

# ------------------------------------------------------------------ file headers (BAM, CRAM, VCF)
# One file per output folder, read by harvest/file_headers.py: reference genome, samples, programs.
FMT_WORD = {"bam": "BAM", "cram": "CRAM", "vcf": "VCF"}
hdr = collections.defaultdict(list)
if has_table("file_header"):
    for r in rows("select * from file_header order by key"):
        folder = next((a for a in ("/".join(r["key"].split("/")[:j]) + "/" for j in range(r["key"].count("/"), 0, -1))
                       if a in items), None)
        if folder:
            hdr[folder].append(r)
for path, rs in sorted(hdr.items()):
    rs.sort(key=lambda r: ("bam cram vcf".split().index(r["fmt"]), r["key"]))
    g = next((r for r in rs if r["genome"]), None)
    if g:
        tag(path, "data.genome", g["genome"])
        attr(path, "data.genome-basis", f"{g['genome_basis']}, in the header of {g['key'].rsplit('/', 1)[-1]}")
    elif any(r["n_contigs"] and r["n_contigs"] > 5000 for r in rs):
        tag(path, "data.genome", "transcriptome")
    attr(path, "data.header-files", "; ".join(r["key"].rsplit("/", 1)[-1] for r in rs))
    samples = sorted({x for r in rs for x in (r["samples"] or "").split(";") if x})
    if samples:
        attr(path, "data.samples", ", ".join(samples[:20]) + (f" and {len(samples) - 20} more" if len(samples) > 20 else ""))
    progs = next((r["programs"] for r in rs if r["programs"]), None)
    if progs:
        attr(path, "data.programs", progs.replace(";", ", "))
    caller = next((r["caller"] for r in rs if r["caller"]), None)
    if caller:
        attr(path, "data.caller", caller)
    ref = next((r["reference"] for r in rs if r["reference"]), None)
    if ref:
        attr(path, "data.reference-file", ref)
    d = item(path).get("description")
    if d and g:
        made = f", made by {', '.join(progs.split(';')[:3])}" if progs else (f", called by {caller.split()[0]}" if caller else "")
        desc(path, d + f" Its {FMT_WORD[g['fmt']]} file headers name the {g['genome']} reference{made}.",
             item(path)["attributes"].get("description.source", "facts"))

# ------------------------------------------------------------------ write
for it in items.values():
    for k in ("tags", "attributes"):
        if not it[k]:
            del it[k]
    for k in list(it.get("tags", {})) + list(it.get("attributes", {})):
        assert re.match(r"^[a-z0-9][a-z0-9._-]*$", k) and len(k) <= 128 and not k.startswith("varve."), k
blob = json.dumps(list(items.values()))
assert not BAD.search(blob), "secret-like text in output"
os.makedirs(OUT, exist_ok=True)
lst = sorted(items.values(), key=lambda i: i["path"])  # stable output; the storage root is the item with the empty path
with open(f"{OUT}/items.json", "w", encoding="utf-8") as out:
    json.dump(lst, out, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
cnt = collections.Counter(i.get("tags", {}).get("folder.kind", "-") for i in lst)
print(len(lst), "items;", sum(1 for i in lst if i.get("description")), "with descriptions")
print(cnt.most_common())
