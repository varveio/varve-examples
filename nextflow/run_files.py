"""Read the files Nextflow writes about a run and turn them into Varve registration items.

Nextflow leaves a small record of each run beside its results, by convention in
``<outdir>/pipeline_info/``: an execution report (HTML), an execution trace (TSV), and, in
nf-core pipelines, the run's parameters (JSON) and software versions (YAML). This module parses
those files and builds, for the folder that holds them, one item for ``varve register -f``:
a description, tags and typed attributes of the latest recorded run.

Everything here is standard library only and reads local files only. The files are data: they
are parsed, never executed. Parameter values are copied only for an allow-list of names, and any
value shaped like a credential is dropped (see ``SECRET``).

The key names follow docs/conventions.md.
"""
from __future__ import annotations

import datetime as dt
import functools
import html
import json
import os
import re
from dataclasses import dataclass, field
from typing import Iterable

# ---------------------------------------------------------------------------- units

_SECONDS = {"ms": 0.001, "s": 1, "m": 60, "h": 3600, "d": 86400}
_BYTES = {
    "B": 1,
    "KB": 1 << 10, "KiB": 1 << 10,
    "MB": 1 << 20, "MiB": 1 << 20,
    "GB": 1 << 30, "GiB": 1 << 30,
    "TB": 1 << 40, "TiB": 1 << 40,
    "PB": 1 << 50, "PiB": 1 << 50,
}


def seconds(text: str | None) -> float | None:
    """Read a Nextflow duration: ``1h 2m 3s``, ``80ms``, or raw milliseconds. ``-`` is None."""
    if text is None:
        return None
    text = text.strip()
    if not text or text == "-":
        return None
    if re.fullmatch(r"[0-9]+", text):
        return int(text) / 1000.0
    parts = re.findall(r"([0-9]+(?:\.[0-9]+)?)\s*(ms|s|m|h|d)\b", text)
    if not parts or re.sub(r"[0-9]+(?:\.[0-9]+)?\s*(?:ms|s|m|h|d)\b|\s", "", text):
        return None  # something in the text is not a duration: do not guess
    return sum(float(number) * _SECONDS[unit] for number, unit in parts)


def nbytes(text: str | None) -> int | None:
    """Read a Nextflow size: ``1.2 GB``, ``2.5 GiB``, ``512 B``, or raw bytes. ``-`` is None."""
    if text is None:
        return None
    text = text.strip()
    if not text or text == "-":
        return None
    if re.fullmatch(r"[0-9]+", text):
        return int(text)
    match = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)\s*(B|Ki?B|Mi?B|Gi?B|Ti?B|Pi?B)", text)
    return int(float(match.group(1)) * _BYTES[match.group(2)]) if match else None


def percent(text: str | None) -> float | None:
    """Read ``93.5%`` as 93.5."""
    if text is None:
        return None
    try:
        return float(text.strip().rstrip("%"))
    except ValueError:
        return None


def plain_text(markup: str) -> str:
    """HTML to one line of text: tags removed, entities decoded, whitespace folded."""
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", markup))).strip()


def duration_words(total: float | None) -> str | None:
    """Seconds as ``19h 13m``, ``4m 5s`` or ``42s``."""
    if total is None:
        return None
    whole = int(total)
    if whole >= 3600:
        return f"{whole // 3600}h {whole % 3600 // 60}m"
    if whole >= 60:
        return f"{whole // 60}m {whole % 60}s"
    return f"{whole}s"


def local_time(text: str | None) -> str | None:
    """A report's ``05-Dec-2025 18:27:22`` as ``2025-12-05T18:27:22``, with no zone.

    The report prints the launcher's local time and states no time zone or offset, so none is
    added: the value is a local time whose zone is unknown, not a UTC instant.
    """
    if not text:
        return None
    months = {name: number for number, name in enumerate(
        ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"], 1)}
    match = re.fullmatch(r"(\d{1,2})-(\w{3})-(\d{4}) (\d{2}):(\d{2}):(\d{2})", text.strip())
    if not match or match.group(2) not in months:
        return None
    day, month, year, hour, minute, second = match.groups()
    return f"{year}-{months[month]:02d}-{int(day):02d}T{hour}:{minute}:{second}"


# ---------------------------------------------------------------------------- secrets

#: Text that must never reach a record: webhook addresses, tokens, keys, signed URLs.
SECRET = re.compile(
    r"hooks\.slack\.com|hook_url|webhook|xox[abprs]-|AKIA[0-9A-Z]{12}|ASIA[0-9A-Z]{12}"
    r"|gh[pousr]_[A-Za-z0-9]{20}|github_pat_|-----BEGIN|X-Amz-Signature|X-Amz-Credential"
    r"|[?&](?:sig|token|access_token|api[_-]?key)=|eyJ[A-Za-z0-9_-]{20,}\.eyJ",
    re.I,
)

#: Parameter names never copied, even when asked for: their values are credentials or personal.
SECRET_NAME = re.compile(r"hook|token|secret|passw|credential|api[_-]?key|auth|e-?mail", re.I)

#: The only parameter names whose values are copied, unless the caller names others.
DEFAULT_PARAMS = ("input", "genome", "aligner", "tools")


def safe(value: object) -> bool:
    """Whether a value is free of anything shaped like a credential."""
    return not (isinstance(value, str) and SECRET.search(value))


# ---------------------------------------------------------------------------- execution report


BANNER = re.compile(r'<div class="alert alert-(?:success|warning|danger)[^"]*"[^>]*>\s*(?:<h4[^>]*>\s*)?Workflow execution completed (unsuccessfully|successfully)')


def parse_report(markup: str) -> dict:
    """Parse a Nextflow execution report (``-with-report``), or the head of one.

    The summary sits in the first part of the file, before the embedded task data, so the first
    256 KiB is enough. Returns a dict whose keys are absent or None for what the report does not
    say. ``status`` is ``succeeded``, ``failed``, ``truncated`` (too short to tell) or ``unknown``.
    """
    pairs: dict[str, str] = {}
    for term, definition in re.findall(r"<dt[^>]*>(.*?)</dt>\s*<dd[^>]*>(.*?)</dd>", markup, re.S):
        key = plain_text(term)
        if key and key not in pairs:
            pairs[key] = plain_text(definition)

    name = (re.search(r'<span class="navbar-text">\s*\[([^\]]+)\]', markup)
            or re.search(r"<samp>\[([^\]]+)\]</samp>", markup))
    # The outcome is the first words of Nextflow's own banner, the alert box under the title:
    # "completed successfully!", "completed successfully. One or more tasks reported errors"
    # (ignored failures) or, in a heading, "completed unsuccessfully!". Text elsewhere in the
    # page, such as a tool's output quoted in the error box, is escaped and cannot form the box.
    banner = BANNER.search(markup)
    if banner:
        status = "failed" if banner.group(1) == "unsuccessfully" else "succeeded"
    else:
        status = "truncated" if len(markup) < 3000 else "unknown"

    counts: dict[str, int] = {}
    labels = {"succeeded": "succeeded", "were cached": "cached", "failed": "failed"}
    for number, what in re.findall(
            r'title="(\d+) tasks? (succeeded|were cached|failed and were ignored'
            r'|reported and error and were ignored|failed)"', markup):
        counts[labels.get(what, "ignored")] = int(number)
    retries = re.search(r"(\d+) failed \((\d+) retries\)", markup)

    error: dict[str, str | None] = {}
    alert = re.search(r"alert-danger.*?was: <code>([^<]*)</code>.*?<pre[^>]*>(.*?)</pre>", markup, re.S)
    if alert:
        body = alert.group(2)
        process = re.search(r"Error executing process > '([^']+)'", body)
        work = re.search(r"Work dir:\s*\n?\s*(\S+)", body)
        error = {
            "exit": alert.group(1),
            "text": plain_text(body.replace("\n", " \\n "))[:4000],
            "process": process.group(1) if process else None,
            "task_dir": work.group(1) if work else None,
            "cause": error_cause(html.unescape(body)),
        }

    command = pairs.get("Nextflow command", "")
    repository = pairs.get("Workflow repository", "")
    commit = re.search(r"commit hash ([0-9a-f]{40})", repository)
    revision = re.search(r"revision (\S+?)(?: \(|$)", repository)
    times = re.search(r"(\d+-\w+-\d+ [\d:]+) - (\d+-\w+-\d+ [\d:]+)", pairs.get("Run times", ""))
    duration = re.search(r"duration: (.*?)\)?$", pairs.get("Run times", ""))
    version = re.search(r"version ([0-9][^ ,]*)(?:, build (\d+))?(?: \(([^)]*)\))?", pairs.get("Nextflow version", ""))
    cpu_text = pairs.get("CPU-Hours", "")
    cpu = re.match(r"\s*([0-9.]+)", cpu_text)
    fusion = pairs.get("Fusion enabled", "")
    fusion_version = re.search(r"version (\S+)", fusion)
    outdir = re.search(r"--outdir[ =]['\"]?([^'\" ]+)", command)
    work_flag = re.search(r"(?:^| )-w(?:ork-dir)? ['\"]?([^'\" ]+)", command)

    return {
        "pairs": pairs,
        "run_name": name.group(1) if name else None,
        "status": status,
        "tasks_succeeded": counts.get("succeeded"),
        "tasks_cached": counts.get("cached"),
        "tasks_ignored": counts.get("ignored"),
        "tasks_failed": counts.get("failed"),
        "retries": int(retries.group(2)) if retries else None,
        "started": times.group(1) if times else None,
        "ended": times.group(2) if times else None,
        "duration_s": seconds(duration.group(1)) if duration else None,
        "command": command[:4000],
        "cpu_hours": float(cpu.group(1)) if cpu else (0.0 if "few seconds" in cpu_text else None),
        "launch_dir": pairs.get("Launch directory"),
        "work_dir": pairs.get("Work directory"),
        "project_dir": pairs.get("Project directory"),
        "script_name": pairs.get("Script name"),
        "script_id": pairs.get("Script ID"),
        "session": pairs.get("Workflow session"),
        "repository": repository.split(",")[0] or None,
        "revision": revision.group(1) if revision else None,
        "commit": commit.group(1) if commit else None,
        "profile": pairs.get("Workflow profile"),
        "workflow_container": pairs.get("Workflow container"),
        "container_engine": pairs.get("Container engine"),
        "nextflow": version.group(1) if version else None,
        "nextflow_build": version.group(2) if version and version.group(2) else None,
        "nextflow_date": version.group(3) if version and version.group(3) else None,
        "wave": (pairs.get("Wave enabled") or "").strip() or None,
        "fusion": fusion.split(",")[0].strip() if fusion else None,
        "fusion_version": fusion_version.group(1) if fusion_version else None,
        "tower": "-with-tower" in command or "seqera.io" in command,
        "seqera_launch": "api.cloud.seqera.io" in command or "tower.nf" in command,
        "resumed": " -resume" in command or "(resumed run)" in markup,
        "workflow_name": pairs.get("Workflow name"),
        "workflow_version": pairs.get("Workflow version"),
        "workflow_description": pairs.get("Workflow description"),
        "command_outdir": outdir.group(1) if outdir else None,
        "command_work_dir": work_flag.group(1) if work_flag else None,
        "error_exit": error.get("exit"),
        "error_process": error.get("process"),
        "error_task_dir": error.get("task_dir"),
        "error_text": error.get("text"),
        "error_cause": error.get("cause"),
    }


def error_cause(message: str) -> str | None:
    """The ``Caused by:`` paragraph of Nextflow's error message, as one line; else its first line."""
    cause = re.search(r"Caused by:\s*\n(.*?)(?:\n\s*\n|\Z)", message, re.S)
    text = cause.group(1) if cause else message.strip().split("\n", 1)[0]
    text = re.sub(r"\s+", " ", text).strip()
    return text[:500] or None


# ---------------------------------------------------------------------------- execution trace


def parse_trace(text: str) -> list[dict]:
    """Parse a Nextflow execution trace (``-with-trace``): one dict per task row.

    Columns vary with ``trace.fields``; a column the file lacks is None. Durations are seconds
    and sizes bytes. Raises ValueError for a file that is HTML, which some runs leave instead.
    """
    if text.lstrip().startswith("<"):
        raise ValueError("html instead of tsv")
    lines = text.splitlines()
    if not lines:
        return []
    header = lines[0].split("\t")
    column = {name: index for index, name in enumerate(header)}
    if "status" not in column or not ({"name", "process"} & column.keys()):
        raise ValueError("not a trace: no status column, or neither name nor process")
    tasks = []
    def value(cells: list[str], name: str) -> str | None:
        index = column.get(name)
        return cells[index] if index is not None and index < len(cells) else None

    for line in lines[1:]:
        if not line.strip():
            continue
        cell = functools.partial(value, line.split("\t"))
        name = cell("name") or ""
        match = re.match(r"(.+?)(?: \((.*)\))?$", name)
        process = cell("process") or (match.group(1) if match else name)
        tasks.append({
            "task_id": cell("task_id"),
            "hash": cell("hash"),
            "native_id": cell("native_id"),
            "process": process,
            "module": process.rsplit(":", 1)[-1] if process else None,
            "tag": cell("tag") or (match.group(2) if match else None),
            "status": cell("status"),
            "exit": cell("exit"),
            "submit": cell("submit"),
            "duration_s": seconds(cell("duration")),
            "realtime_s": seconds(cell("realtime")),
            "cpu_pct": percent(cell("%cpu")),
            "peak_rss": nbytes(cell("peak_rss")),
            "peak_vmem": nbytes(cell("peak_vmem")),
            "rchar": nbytes(cell("rchar")),
            "wchar": nbytes(cell("wchar")),
            "cpus": cell("cpus"),
            "memory": nbytes(cell("memory")),
            "attempt": cell("attempt"),
            "container": cell("container"),
            "workdir": cell("workdir"),
            "read_bytes": nbytes(cell("read_bytes")),
            "write_bytes": nbytes(cell("write_bytes")),
        })
    return tasks


def trace_header(text: str) -> list[str]:
    """The column names of a trace file."""
    lines = text.splitlines()
    return lines[0].split("\t") if lines else []


# ---------------------------------------------------------------------------- params and versions


def parse_params(text: str, allow: Iterable[str] = DEFAULT_PARAMS) -> dict[str, str]:
    """Read a run's parameter file and keep only the allow-listed names.

    Parameter files routinely hold credentials (webhook addresses, tokens), so nothing outside
    ``allow`` is returned; a name that says it holds a credential or an address (``hook_url``,
    ``email``) is refused even when allowed, and so is a value that looks like a credential.
    Values that are not text are kept as JSON. Raises ValueError for a file that is not JSON.
    """
    data = json.loads(text)
    if not isinstance(data, dict):
        return {}
    kept = {}
    for name in allow:
        value = data.get(name)
        if value is None or value == "" or SECRET_NAME.search(name):
            continue
        value = value if isinstance(value, str) else json.dumps(value)
        if safe(value):
            kept[name] = value
    return kept


def parse_versions(text: str) -> list[tuple[str | None, str, str]]:
    """Read an nf-core software versions file as ``(process, tool, version)`` rows.

    The file is two-level YAML, ``process:`` then indented ``tool: version``, or one level of
    ``tool: version``. This reads that shape only, which is all the file ever is, so no YAML
    library is needed.
    """
    rows: list[tuple[str | None, str, str]] = []
    process: str | None = None
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indented = line[0] in " \t"
        pair = _split_yaml_mapping(stripped)
        if pair is None:
            continue
        key, value = pair
        if not indented and not value:
            process = key
        elif indented and process is not None:
            rows.append((process, key, value))
        else:
            process = None
            rows.append((None, key, value))
    return rows


def _scan_quoted(text: str) -> tuple[str, str] | None:
    """Read one YAML single- or double-quoted scalar from the start of ``text``."""
    quote = text[0]
    chars: list[str] = []
    i = 1
    while i < len(text):
        ch = text[i]
        if quote == '"' and ch == "\\" and i + 1 < len(text):
            nxt = text[i + 1]
            chars.append({"n": "\n", "t": "\t", "r": "\r", '"': '"', "\\": "\\"}.get(nxt, nxt))
            i += 2
        elif quote == "'" and ch == "'" and i + 1 < len(text) and text[i + 1] == "'":
            chars.append("'")
            i += 2
        elif ch == quote:
            return "".join(chars), text[i + 1 :]
        else:
            chars.append(ch)
            i += 1
    return None


def _split_yaml_mapping(stripped: str) -> tuple[str, str] | None:
    """Split one ``key: value`` YAML line, preserving colons in quoted or qualified keys."""
    if stripped[0] in "'\"":
        parsed = _scan_quoted(stripped)
        if parsed is None:
            return None
        key, rest = parsed
        rest = rest.lstrip(" \t")
        if not rest.startswith(":"):
            return None
        raw_value = rest[1:]
    else:
        sep = -1
        for i, ch in enumerate(stripped):
            if ch == ":" and (i + 1 == len(stripped) or stripped[i + 1] in " \t"):
                sep = i
                break
        if sep < 0:
            return None
        key = stripped[:sep].strip()
        raw_value = stripped[sep + 1 :]
    return key, _yaml_value(raw_value)


def _yaml_value(raw: str) -> str:
    value = raw.strip()
    if not value or value.startswith("#"):
        return ""
    if value[0] in "'\"":
        parsed = _scan_quoted(value)
        if parsed is not None:
            scalar, rest = parsed
            rest = rest.lstrip(" \t")
            if not rest or rest.startswith("#"):
                return scalar
    return re.split(r"[ \t]+#", value, maxsplit=1)[0].strip()


def software_list(rows: Iterable[tuple[str | None, str, str]]) -> list[str]:
    """Distinct ``tool version`` strings, sorted without regard to case."""
    return sorted({f"{tool} {version}".strip() for _, tool, version in rows if tool and version}, key=str.lower)


# ---------------------------------------------------------------------------- failure classes

#: (class, pattern over the error message); the first match wins.
FAILURE_CLASSES = [
    ("out-of-memory", r"OutOfMemory|exceeds available memory|Cannot allocate memory|oom.kill|exit status.{0,20}\b137\b"),
    ("canceled", r"^SIGTERM|aborted|cancel"),
    ("spot-reclaimed", r"Host EC2 .*terminated|Spot"),
    ("timeout", r"duration exceeded timeout|exceeded.*time limit|TIMEOUT"),
    ("container-setup", r"CannotPullContainer|CannotInspectContainer|DockerTimeout|manifest unknown"),
    ("missing-output", r"Missing output file"),
    ("parameter-validation", r"Validation of pipeline parameters failed|Unknown (?:config|parameter)"),
    ("pipeline-code", r"Missing process or function|Script compilation|cannot be cast|No such variable|No signature of method"),
    ("tool-error", r"terminated with an error exit status|Process .* terminated"),
]


#: Keys this module writes. register_runs.py clears one it wrote before and writes no more.
#: The first three are tags an earlier form of the script wrote; listing them here removes them on a rerun.
OWN_TAGS = ("nextflow.run-outcome", "nextflow.failure", "nextflow.version", "nf-core.pipeline", "nf-core.release", "nf-core.ref")
OWN_ATTRIBUTE_PREFIXES = ("nextflow.", "error.", "params.", "nf-core.", "git.revision", "description.source", "description.digest")


def failure_class(message: str | None) -> str | None:
    """A short class for an error message, or ``other`` when none fits; None without a message."""
    if not message:
        return None
    for name, pattern in FAILURE_CLASSES:
        if re.search(pattern, message, re.I | re.M):
            return name
    return "other"


# ---------------------------------------------------------------------------- finding runs

_STAMP = re.compile(r"(\d{4})-(\d{2})-(\d{2})[_T-](\d{2})-(\d{2})-(\d{2})")


@dataclass
class RunFiles:
    """The files one launch left in a run-information folder, by kind.

    ``stamp`` is the launch's time as ``YYYY-MM-DD_HH-MM-SS``, or None when nothing states it.
    ``basis`` says where it comes from: ``file-name`` (the time stamp Nextflow puts in the
    name), ``report`` (the start time printed in a report whose name has none) or ``unknown``.
    """

    stamp: str | None
    basis: str = "file-name"
    report: str | None = None
    trace: str | None = None
    params: str | None = None


@dataclass
class RunFolder:
    """A folder whose run-information folder holds at least one report or trace.

    ``runs`` is in launch order, the latest last; launches whose time is unknown come first.
    ``order_certain`` is False when the latest cannot be told: more than one launch, and one
    of them without a time. ``versions`` is the folder's software versions file and
    ``versions_of_latest`` whether its name carries the latest launch's time stamp; a file
    without one is overwritten by each run, so it is a fact of the folder, not of a run.
    """

    path: str
    info_dir: str
    runs: list[RunFiles] = field(default_factory=list)
    versions: str | None = None
    versions_of_latest: bool = False
    order_certain: bool = True


def file_kind(name: str) -> str | None:
    """What a file in a run-information folder is, by its name: report, trace, params, versions."""
    lower = name.lower()
    if lower.endswith(".html") and "report" in lower and "co2" not in lower:
        return "report"
    if lower.endswith((".txt", ".tsv")) and "trace" in lower and "co2" not in lower:
        return "trace"
    if lower.endswith(".json") and lower.startswith("params"):
        return "params"
    if lower.endswith((".yml", ".yaml")) and "version" in lower:
        return "versions"
    return None


def file_stamp(name: str) -> str | None:
    """The launch time in a run file's name, as a sortable string, if the name has a valid one."""
    match = _STAMP.search(os.path.basename(name))
    if not match:
        return None
    year, month, day, hour, minute, second = (int(part) for part in match.groups())
    try:
        dt.datetime(year, month, day, hour, minute, second)
    except ValueError:
        return None
    return f"{year:04d}-{month:02d}-{day:02d}_{hour:02d}-{minute:02d}-{second:02d}"


def _report_stamp(path: str) -> str | None:
    """The start time a report prints, in the form of a file-name stamp."""
    with open(path, "rb") as handle:
        started = parse_report(handle.read(1 << 18).decode("utf-8", "replace")).get("started")
    time = local_time(started)
    return time.replace("T", "_").replace(":", "-") if time else None


def group_launches(info: str) -> tuple[list[RunFiles], str | None, bool, bool]:
    """Group the files of one run-information folder into launches.

    A report and a trace belong to one launch when their names carry the same time stamp.
    Nothing else joins files: not their modification times, which a copy changes. Files whose
    names have no stamp are one launch only when there is at most one report and one trace of
    that kind; its time is the start the report prints, or unknown. A params file, written a
    little after the launch, joins the latest stamped launch at or before its own stamp.
    Returns the launches in order, the versions file, whether it is the latest launch's, and
    whether the order is certain.
    """
    stamped: dict[str, RunFiles] = {}
    untimed: dict[str, list[str]] = {"report": [], "trace": []}
    params: list[tuple[str | None, str]] = []
    versions: list[str] = []
    for name in sorted(os.listdir(info)):
        path = os.path.join(info, name)
        kind = file_kind(name)
        if kind is None or not os.path.isfile(path) or os.path.islink(path):
            continue
        stamp = file_stamp(name)
        if kind == "versions":
            versions.append(path)
        elif kind == "params":
            params.append((stamp, path))
        elif stamp is None:
            untimed[kind].append(path)
        else:
            run = stamped.setdefault(stamp, RunFiles(stamp))
            setattr(run, kind, getattr(run, kind) or path)

    runs = [stamped[stamp] for stamp in sorted(stamped)]
    loose: list[RunFiles] = []
    if len(untimed["report"]) <= 1 and len(untimed["trace"]) <= 1 and (untimed["report"] or untimed["trace"]):
        loose.append(RunFiles(None, "unknown", report=next(iter(untimed["report"]), None), trace=next(iter(untimed["trace"]), None)))
    else:  # several untimed files of a kind: nothing says which belong together
        loose += [RunFiles(None, "unknown", report=path) for path in untimed["report"]]
        loose += [RunFiles(None, "unknown", trace=path) for path in untimed["trace"]]
    for run in loose:
        if run.report:
            run.stamp = _report_stamp(run.report)
            run.basis = "report" if run.stamp else "unknown"
    unknown = [run for run in loose if run.stamp is None]
    runs = unknown + sorted(runs + [run for run in loose if run.stamp], key=lambda run: run.stamp or "")
    certain = len(runs) == 1 or not unknown

    for stamp, path in sorted(params, key=lambda pair: pair[0] or ""):
        earlier = [run for run in runs if run.basis == "file-name" and stamp and run.stamp <= stamp]
        if earlier:
            earlier[-1].params = path
        elif stamp is None and len(runs) == 1 and len(params) == 1:
            runs[0].params = path

    latest = runs[-1].stamp if runs and certain else None
    of_latest = [path for path in versions if latest and file_stamp(path) == latest]
    chosen = of_latest[0] if of_latest else (versions[0] if len(versions) == 1 else None)
    return runs, chosen, bool(of_latest), certain


def find_run_folders(root: str, info_dir: str = "pipeline_info") -> list[RunFolder]:
    """Find every folder under ``root`` (or ``root`` itself) that holds a run-information folder.

    Nothing is assumed about the layout above it: ``results/``, ``<pipeline>/results-<commit>/``
    and ``project/2026/run7/`` are found alike. Symlinks are not followed. The result is sorted
    by path. See group_launches for how files become launches.
    """
    root = os.path.abspath(root)
    folders = []
    for current, names, _ in os.walk(root, followlinks=False):
        names.sort()
        if info_dir not in names:
            continue
        names.remove(info_dir)  # nothing below it is a results folder
        info = os.path.join(current, info_dir)
        runs, versions, of_latest, certain = group_launches(info)
        if runs:
            relative = os.path.relpath(current, root).replace(os.sep, "/")
            folders.append(RunFolder("" if relative == "." else relative + "/", info, runs, versions, of_latest, certain))
    return sorted(folders, key=lambda folder: folder.path)


# ---------------------------------------------------------------------------- facts to an item

#: Trace statuses of a task that ended, and how.
_ENDED_WELL = {"COMPLETED", "CACHED"}
_ENDED_BADLY = {"FAILED", "ABORTED"}


def _read(path: str | None, limit: int | None = None) -> str | None:
    if not path:
        return None
    with open(path, "rb") as handle:
        return (handle.read(limit) if limit else handle.read()).decode("utf-8", "replace")


def run_facts(run: RunFiles, allow_params: Iterable[str] = DEFAULT_PARAMS) -> dict:
    """Everything the files of one launch say, as one flat dict of facts.

    ``status`` is the report's where there is a report that says. Otherwise it is read from the
    trace and marked ``status_basis=trace``: ``failed`` if a task failed or was aborted,
    ``succeeded`` only if every task completed or was cached, and ``unknown`` for a trace that
    is unreadable, empty or still has tasks that had not ended.
    """
    facts: dict = {"stamp": run.stamp, "stamp_basis": run.basis}
    report = parse_report(_read(run.report, 1 << 18) or "") if run.report else {}
    facts.update({key: value for key, value in report.items() if key != "pairs"})

    tasks: list[dict] | None = None
    if run.trace:
        try:
            tasks = parse_trace(_read(run.trace) or "")
        except ValueError:
            tasks = None
    if tasks:
        by_status: dict[str, int] = {}
        for task in tasks:
            by_status[task["status"] or "UNKNOWN"] = by_status.get(task["status"] or "UNKNOWN", 0) + 1
        facts["trace_tasks"] = len(tasks)
        if facts.get("tasks_succeeded") is None:
            facts["tasks_succeeded"] = by_status.get("COMPLETED", 0)
            facts["tasks_cached"] = by_status.get("CACHED", 0)
            facts["tasks_failed"] = sum(by_status.get(status, 0) for status in _ENDED_BADLY)
        if facts.get("cpu_hours") is None:
            used = [task["realtime_s"] * float(task["cpus"]) for task in tasks
                    if task["realtime_s"] is not None and re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", task["cpus"] or "")]
            if used:
                facts["cpu_hours"] = round(sum(used) / 3600, 1)
        failed = [task for task in tasks if task["status"] in _ENDED_BADLY]
        if failed:
            last = failed[-1]
            facts["failed_task_hash"] = last["hash"]
            facts["failed_task_exit"] = last["exit"]
            if not facts.get("error_process"):
                facts["error_process"] = (last["process"] or "") + (f" ({last['tag']})" if last["tag"] else "")
    if facts.get("status") not in ("succeeded", "failed"):
        facts["status_basis"] = "trace"
        if not tasks:
            facts["status"] = "unknown"
        elif any(status in _ENDED_BADLY for status in by_status):
            facts["status"] = "failed"
        elif all(status in _ENDED_WELL for status in by_status):
            facts["status"] = "succeeded"
        else:
            facts["status"] = "unknown"  # tasks that were running, submitted or in a state this does not know

    facts["params"] = {}
    if run.params:
        try:
            facts["params"] = parse_params(_read(run.params) or "", allow_params)
        except ValueError:
            facts["params"] = {}
    return facts


def _number(value: float) -> float | int:
    return int(value) if float(value).is_integer() else round(value, 3)


def describe(facts: dict, runs_recorded: int, order_certain: bool = True) -> str:
    """One sentence or two about the latest recorded run, filled only with what was read."""
    name = facts.get("run_name")
    status = facts.get("status") or "unknown"
    day = (local_time(facts.get("started")) or (facts.get("stamp") or "").replace("_", "T"))[:10]
    lead = "Latest recorded run" + (f" {name}" if name else "")
    if status in ("succeeded", "failed"):
        lead += f" {status}"
    if day:
        lead += f" on {day}"
    if status not in ("succeeded", "failed"):
        lead += "; its outcome is not recorded"
    parts = [lead]
    took = duration_words(facts.get("duration_s"))
    tasks = []
    if facts.get("tasks_succeeded") is not None:
        tasks.append(f"{facts['tasks_succeeded']:,} tasks succeeded")
    if facts.get("tasks_failed"):
        tasks.append(f"{facts['tasks_failed']:,} failed")
    if facts.get("tasks_cached"):
        tasks.append(f"{facts['tasks_cached']:,} cached")
    counts = [", ".join(tasks)] if tasks else []
    if facts.get("cpu_hours") is not None:
        counts.append(f"{facts['cpu_hours']:,} CPU hours")
    if took:
        parts[0] += f" after {took}"
    if counts:
        parts[0] += f" ({'; '.join(counts)})"
    text = parts[0] + "."
    if status == "failed" and (facts.get("error_process") or facts.get("error_cause")):
        process = (facts.get("error_process") or "").rsplit(":", 1)[-1]
        cause = facts.get("error_cause")
        text += " It failed" + (f" in {process}" if process else "") + (f": {cause}" if cause else "")
        text = text.rstrip(".") + "."
    if runs_recorded > 1 and order_certain:
        text += f" {runs_recorded} runs are recorded in this folder; this describes the latest."
    elif runs_recorded > 1:
        text += f" {runs_recorded} runs are recorded in this folder, and one has no time, so which is the latest is not certain."
    return text


def nf_core_identity(facts: dict, versions: Iterable[tuple[str | None, str, str]]) -> dict[str, str]:
    """Which nf-core pipeline and release a run was, from the run's own files, or {} if it was not one.

    The report's "Workflow repository" names the repository and the revision launched; the
    versions file of an nf-core pipeline has a ``nf-core/<name>: v<version>`` entry. Nothing is
    taken from folder names and nothing is fetched. Returns ``pipeline``, ``ref`` (release, dev
    or commit) and, for a release, ``version``.
    """
    name = version = revision = None
    repository = re.search(r"github\.com/nf-core/([A-Za-z0-9_.-]+?)(?:\.git)?/?$", (facts.get("repository") or "").strip())
    if repository:
        name, revision = repository.group(1), facts.get("revision")
    for _, tool, value in versions:
        entry = re.fullmatch(r"nf-core/([A-Za-z0-9_.-]+)", tool)
        if entry and (name is None or name == entry.group(1)):
            name = entry.group(1)
            released = re.fullmatch(r"v?(\d+\.\d+(?:\.\d+)?)", value)
            version = released.group(1) if released else version
            revision = revision or value
    if not name:
        return {}
    if revision and re.fullmatch(r"v?\d+\.\d+(?:\.\d+)?", revision):
        return {"pipeline": name, "ref": "release", "version": revision.lstrip("v")}
    if version and not (revision and re.fullmatch(r"[0-9a-f]{7,40}|dev|master|main", revision)):
        return {"pipeline": name, "ref": "release", "version": version}
    return {"pipeline": name, "ref": "dev" if revision in ("dev", "master", "main") or "dev" in (revision or "") else "commit"}


def folder_item(folder: RunFolder, allow_params: Iterable[str] = DEFAULT_PARAMS, nf_core: bool = False) -> dict:
    """The registration item for one results folder: its latest recorded run's facts.

    Facts of the latest run are attributes, one each: a tag flows down to every registered folder below,
    and a total by tag would add their bytes to "failed". Tags are only what is true of the folder
    and all below it (with --nf-core, the pipeline and release); a key's
    suffix says its unit (``-s`` seconds, ``-bytes``, ``-hours``), and a value that names a
    storage location (``nextflow.work-dir``, ``error.task-dir``) is one Varve can link.
    """
    facts = run_facts(folder.runs[-1], allow_params)
    tags: dict[str, str] = {}
    attributes: dict[str, object] = {}

    def attribute(key: str, value: object) -> None:
        if value is None or value == "" or not safe(value):
            return
        attributes[key] = _number(value) if isinstance(value, float) else value

    status = facts.get("status")
    # The outcome is an attribute: a tag would flow to every registered folder under this one.
    attribute("nextflow.latest-status", status)
    attribute("nextflow.status-basis", facts.get("status_basis"))
    attribute("nextflow.run-name", facts.get("run_name"))
    attribute("nextflow.session", facts.get("session"))
    attribute("nextflow.started", local_time(facts.get("started")))
    attribute("nextflow.completed", local_time(facts.get("ended")))
    attribute("nextflow.duration-s", int(facts["duration_s"]) if facts.get("duration_s") is not None else None)
    attribute("nextflow.cpu-hours", facts.get("cpu_hours"))
    attribute("nextflow.tasks-succeeded", facts.get("tasks_succeeded"))
    attribute("nextflow.tasks-failed", facts.get("tasks_failed"))
    attribute("nextflow.tasks-cached", facts.get("tasks_cached"))
    attribute("nextflow.retries", facts.get("retries") or None)
    attribute("nextflow.runs-recorded", len(folder.runs))
    attribute("nextflow.launch-time-basis", facts.get("stamp_basis") if facts.get("stamp_basis") != "file-name" else None)
    if not folder.order_certain:
        attribute("nextflow.latest-uncertain", True)
    # Both directory keys take one form: the address Nextflow printed, ending with a slash.
    attribute("nextflow.work-dir", (facts["work_dir"].rstrip("/") + "/") if facts.get("work_dir") else None)
    attribute("nextflow.version-full", facts.get("nextflow"))
    attribute("nextflow.profile-full", facts.get("profile"))
    attribute("nextflow.commit", facts.get("commit"))
    attribute("nextflow.repository", (facts.get("repository") or "").strip())
    attribute("git.revision", facts.get("revision"))
    if facts.get("resumed"):
        attribute("nextflow.resumed", True)
    if facts.get("nextflow"):
        minor = re.match(r"(\d+)\.(\d+)", facts["nextflow"])
        if minor:
            attribute("nextflow.version", f"{int(minor.group(1))}.{int(minor.group(2)):02d}")

    if status == "failed":
        message = facts.get("error_cause")
        attribute("error.process", facts.get("error_process"))
        attribute("error.message", message)
        attribute("error.task-dir", (facts["error_task_dir"].rstrip("/") + "/") if facts.get("error_task_dir") else None)
        attribute("error.task-hash", facts.get("failed_task_hash"))
        exit_code = facts.get("failed_task_exit") or facts.get("error_exit")
        if exit_code and re.fullmatch(r"-?\d+", str(exit_code)):
            attribute("error.exit-code", int(exit_code))
        failure = failure_class(" ".join(filter(None, [message, facts.get("error_text")])))
        if failure:
            # A reading of the error message, and marked as one. An attribute, as every fact of a run is.
            attribute("nextflow.failure", failure)
            attribute("nextflow.failure-basis", "message-pattern")

    for name, value in sorted(facts["params"].items()):
        attribute(f"params.{name}", value)

    versions = parse_versions(_read(folder.versions) or "") if folder.versions else []
    software = software_list(versions)
    identity = nf_core_identity(facts, versions) if nf_core else {}
    if identity:
        tags["nf-core.pipeline"] = identity["pipeline"]
        tags["nf-core.ref"] = identity["ref"]
        if identity.get("version"):
            tags["nf-core.release"] = f"{identity['pipeline']}@{identity['version']}"
            attribute("nf-core.docs-url", f"https://nf-co.re/{identity['pipeline']}/{identity['version']}/docs/output")
    if software:
        attribute("nextflow.software", "; ".join(software)[:4000])
        attribute("nextflow.software-count", len(software))
        # A versions file without the launch's time stamp is overwritten by every run.
        attribute("nextflow.software-basis", "latest-run" if folder.versions_of_latest or len(folder.runs) == 1 else "folder")

    attributes["description.source"] = "facts"
    item = {"path": folder.path, "description": describe(facts, len(folder.runs), folder.order_certain), "tags": tags, "attributes": attributes}
    if not safe(item["description"]):
        del item["description"]
    return item
