"""Facts from the second-round files: what each task ran, why failed tasks failed, where inputs came from.

Usage: python3 -I task_details.py META_DB
Needs: task_script and task_err (task_files.py, after fetch_plan_tasks.py's downloads), cache_entry and
cache_lineage (task_files.py), task (run_task_tables.py).
Creates:
  task_tool(dir, lang, tool, command)  the script's language (shell, python, r, ...), its first real
                                 command and the program it runs (shell scripts only), from .command.sh
                                 or the script kept in Nextflow's cache record
  task_error(dir, file, line)    the last error-like line of the tail of .command.err (or .command.log), which for a
                                 chain of Python exceptions is the final exception's own message, not the banner between them;
                                 none when the tail holds only progress output (most killed tasks)
  task_inputs(dir, upstream_dir) task folders whose outputs this task read, from the cache record
Scripts are data: parsed only, never executed. A command that mentions a key, token or password is
dropped.
"""
import os
import re
import sys

import duckdb

con = duckdb.connect(sys.argv[1])
SECRETISH = re.compile(r"key|token|passw|secret|hooks\.|xox[bp]-|AKIA", re.I)
SKIP = re.compile(r"^(#|if |then|else|fi$|fi |export |mkdir |cd |ln |cp |mv |rm |touch |set |echo |printf |cat <<|cat > |"
                  r"[A-Za-z_][A-Za-z0-9_]*=|trap |ulimit |source |\. |\{|\}|done|for |while |do$|local |declare |"
                  r"shopt |true$|:$|unset |gzip -cdf|zcat |gunzip -f |case |esac|function |[a-z_]+\(\) *\{?$|;;)")
WRAPPERS = {"python", "python3", "rscript", "perl", "bash", "sh", "java", "ruby", "node", "julia", "time", "nice",
            "env", "exec", "singularity", "apptainer", "docker"}


def language(script):
    first = (script or "").split("\n", 1)[0]
    if not first.startswith("#!"):
        return "shell"
    toks = first[2:].split()
    if toks and os.path.basename(toks[0]) == "env":
        toks = [t for t in toks[1:] if not t.startswith("-")]
    name = os.path.basename(toks[0]).lower() if toks else "sh"
    name = re.sub(r"[0-9.]+$", "", name)
    return {"bash": "shell", "sh": "shell", "zsh": "shell", "rscript": "r"}.get(name, name)


def first_command(script):
    body = script.split("# capture process environment")[0]
    body = re.sub(r"\\\n\s*", " ", body)
    for line in body.splitlines():
        s = line.strip()
        if not s or s.startswith("#!") or SKIP.match(s):
            continue
        s = re.sub(r"\s+", " ", s)
        return s
    return None


def tool_of(cmd):
    if not cmd:
        return None
    toks = [t for t in re.split(r"[\s|;&()]+", cmd) if t]
    i = 0
    while i < len(toks) and (toks[i].lower() in WRAPPERS or toks[i].startswith("-") or "=" in toks[i]):
        if toks[i].lower() in WRAPPERS and i + 1 < len(toks) and toks[i + 1].lower() in ("-m",):
            i += 1
        i += 1
    if i >= len(toks):
        return None
    name = os.path.basename(toks[i].strip("'\""))
    name = re.sub(r"\.(py|sh|r|pl|jar|rb|js)$", "", name, flags=re.I).lower()
    return name if re.fullmatch(r"[a-z0-9][a-z0-9._+-]{0,60}", name) else None


def fact(d, text):
    lang = language(text)
    cmd = first_command(text or "") if lang == "shell" else None
    if cmd and SECRETISH.search(cmd):
        cmd = None
    return (d, lang, tool_of(cmd), cmd[:300] if cmd else None)


rows = []
seen = set()
for d, text in con.execute("select dir, text from task_script").fetchall():
    rows.append(fact(d, text))
    seen.add(d)
# tasks whose .command.sh is gone: the script Nextflow kept in its cache record
for d, script in con.execute("""select t.dir, any_value(e.script_head) from task t join cache_entry e on e.hash = t.hash
                                where e.script_head is not null group by 1""").fetchall():
    if d in seen:
        continue
    rows.append(fact(d, script))
con.execute("create or replace table task_tool (dir varchar, lang varchar, tool varchar, command varchar)")
con.executemany("insert into task_tool values (?, ?, ?, ?)", rows)

TELLING = re.compile(r"\b(error|exception|fatal|traceback|killed|aborted|failed)\b|no such file|permission denied|"
                     r"segmentation fault|out of memory|cannot allocate|not found|^[A-Za-z_][\w.]*(?:Error|Exception): ", re.I)
NOT_TELLING = re.compile(r"warn|^\S+ \S+: [IWD] |\bINFO\b|\bDEBUG\b|ProgressMeter|Task initiated|Launching command|"
                         r"Broken pipe|could not find cuda|During handling of the above exception|The above exception was the direct cause|^[IW]\d{4} |libtpu|^parallel: This job failed:?$|\.command\.run:?$|Traceback \(most recent call last\)", re.I)
errs = {}
for d, f, text in con.execute("select dir, file, text from task_err order by dir, file").fetchall():
    lines = [re.sub(r"\s+", " ", x).strip() for x in (text or "").splitlines()]
    if len(text or "") >= 8000:  # a ranged tail: its first line starts mid-line
        lines = lines[1:]
    lines = [x for x in lines if x and not SECRETISH.search(x)]
    if not lines:
        continue
    telling = [x for x in lines if TELLING.search(x) and not NOT_TELLING.search(x)]
    if telling and (d not in errs or f == ".command.err"):
        errs[d] = (d, f, telling[-1][:300])
con.execute("create or replace table task_error (dir varchar, file varchar, line varchar)")
con.executemany("insert into task_error values (?, ?, ?)", list(errs.values()))

con.execute("""create or replace table task_inputs as
  select distinct t.dir, l.upstream_dir from cache_lineage l join task t on t.hash = l.hash
  where l.upstream_dir <> t.dir""")
for t in ("task_tool", "task_error", "task_inputs"):
    print(t, con.execute(f"select count(*) from {t}").fetchall()[0][0], file=sys.stderr)
