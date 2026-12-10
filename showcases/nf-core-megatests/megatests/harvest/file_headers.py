"""Headers of alignment and variant files: reference genome, samples and the programs that made them.

Usage:
  python3 -I file_headers.py jobs  META_DB ITEMS_JSON OUT_TSV   one BAM, CRAM and .vcf.gz per output folder
  python3 -I file_headers.py parse RAW_DIR META_DB              the file_header table
Needs: inv (metadata_files.py); ITEMS_JSON from a first build (build_items.py), for the registered output folders.
Reads the first 128 KB of each BAM or CRAM and the first 64 KB of each VCF: about 800 range requests
and 85 MB in all (under $0.01 at list price). The files are data: their bytes are decompressed and
read as text, never executed.
Creates file_header(key, folder, fmt, genome, genome_basis, n_contigs, samples, programs, caller, reference)
  genome        an assembly name (GRCh38, GRCh37, GRCm39, ...) from contig lengths, an AS: tag or the
                reference file's name; none when nothing matches
  samples       @RG SM values (BAM, CRAM) or the #CHROM line's columns (VCF), ';'-joined
  programs      @PG entries in order, 'name version', ';'-joined (BAM, CRAM)
  caller        ##source (VCF)
  reference     the reference file's base name (@SQ UR:, ##reference)
"""
import json
import os
import re
import struct
import sys
import zlib

import duckdb

# chromosome 1 (or the first nuclear contig) lengths of common assemblies
CHR1 = {248956422: "GRCh38", 249250621: "GRCh37", 248387328: "T2T-CHM13", 195154279: "GRCm39",
        195471971: "GRCm38", 230218: "R64 (S. cerevisiae)", 4641652: "E. coli K-12 MG1655",
        29903: "SARS-CoV-2 (MN908947.3)", 23513712: "dm6", 15072434: "WBcel235 (C. elegans)",
        30427671: "TAIR10 (A. thaliana)", 59578282: "GRCz11", 282763074: "GRCr8", 260522016: "mRatBN7.2",
        5386: "phiX174", 16569: "rCRS (mitochondrion)"}
NAMED = [(r"assembly38|hg38|GRCh38", "GRCh38"), (r"assembly19|hg19|GRCh37|b37|human_g1k_v37", "GRCh37"),
         (r"GRCm39|mm39", "GRCm39"), (r"GRCm38|mm10", "GRCm38"), (r"R64|sacCer3", "R64 (S. cerevisiae)"),
         (r"MN908947|SARS-CoV-2|sarscov2", "SARS-CoV-2 (MN908947.3)"), (r"chm13|T2T", "T2T-CHM13"),
         (r"GRCz11|danRer11", "GRCz11"), (r"TAIR10", "TAIR10 (A. thaliana)"), (r"WBcel235|ce11", "WBcel235 (C. elegans)")]


def bgzf_text(data):
    """Decompress concatenated gzip members until the data runs out (the last one is usually cut)."""
    out, pos = [], 0
    while pos < len(data) and data[pos:pos + 2] == b"\x1f\x8b":
        d = zlib.decompressobj(31)
        try:
            out.append(d.decompress(data[pos:]))
        except zlib.error:
            break
        if not d.eof:
            break
        pos = len(data) - len(d.unused_data)
    return b"".join(out)


def sam_header_from_bam(raw):
    b = bgzf_text(raw)
    if b[:4] != b"BAM\x01" or len(b) < 8:
        return ""
    n = struct.unpack("<i", b[4:8])[0]
    return b[8:8 + n].decode("utf-8", "replace")


def sam_header_from_cram(raw):
    """The SAM header is a block of the first container, raw or gzip; find it without a full CRAM decoder."""
    best = ""
    for m in re.finditer(rb"@HD\t|@SQ\t", raw):
        best = raw[m.start():].split(b"\x00", 1)[0].decode("utf-8", "replace")
        break
    for m in re.finditer(rb"\x1f\x8b\x08", raw[:65536]):
        t = bgzf_text(raw[m.start():])
        if t[4:5] == b"@":  # CRAM 3: an int32 length, then the SAM header text
            t = t[4:]
        if t.startswith(b"@"):
            t = t.decode("utf-8", "replace")
            if len(t) > len(best):
                best = t
            break
    return best


def genome_of(contigs, hints):
    """contigs: [(name, length)] in order; hints: strings that may name the assembly."""
    for h in hints:
        for pat, name in NAMED:
            if h and re.search(pat, h, re.I):
                return name, "the reference file's name"
    for name, length in contigs:
        if length in CHR1:
            return CHR1[length], f"the length of contig {name}"
    return None, None


def parse_sam_header(text):
    contigs, samples, programs, hints = [], [], [], []
    for line in text.splitlines():
        f = line.split("\t")
        tags = dict(x.split(":", 1) for x in f[1:] if ":" in x)
        if f[0] == "@SQ" and "SN" in tags:
            try:
                contigs.append((tags["SN"], int(tags.get("LN", "0"))))
            except ValueError:
                pass
            hints += [tags.get("AS"), tags.get("UR")]
        elif f[0] == "@RG" and tags.get("SM") and tags["SM"] not in samples:
            samples.append(tags["SM"])
        elif f[0] == "@PG":
            name = tags.get("PN") or re.sub(r"[.\-]\d+$", "", tags.get("ID", ""))
            vn = re.sub(r"^version:?\s*", "", tags.get("VN", ""), flags=re.I)
            entry = (name + (" " + vn if vn else "")).strip()
            if entry and entry not in programs:
                programs.append(entry)
    ref = next((os.path.basename(h) for h in hints if h and "/" in h), None)
    return contigs, samples, programs, hints, ref


def parse_vcf(text):
    contigs, hints, samples, caller, ref = [], [], [], None, None
    for line in text.splitlines():
        if line.startswith("##contig=<"):
            m = re.search(r"ID=([^,>]+)", line)
            n = re.search(r"length=(\d+)", line)
            if m:
                contigs.append((m.group(1), int(n.group(1)) if n else 0))
            a = re.search(r"assembly=([^,>]+)", line)
            if a:
                hints.append(a.group(1))
        elif line.startswith("##reference="):
            ref = os.path.basename(line.split("=", 1)[1].strip())
            hints.append(ref)
        elif line.startswith("##source=") and not caller:
            caller = line.split("=", 1)[1].strip()[:80]
        elif line.startswith("#CHROM"):
            samples = line.split("\t")[9:]
            break
    return contigs, samples, caller, hints, ref


def jobs(meta, items_json, out_tsv):
    items = json.load(open(items_json))
    folders = {i["path"] for i in items if i.get("tags", {}).get("folder.kind") in ("output", "results-variant", "results-folder")}
    con = duckdb.connect(meta, read_only=True)
    rows = con.execute(r"""select key, size from inv where regexp_matches(key, '\.(bam|cram|vcf\.gz)$')
                           and key not like 'work/%' and key not like '%/work/%' and size > 0 order by key""").fetchall()
    best = {}
    for key, size in rows:
        fmt = "vcf" if key.endswith(".vcf.gz") else key.rsplit(".", 1)[1]
        parts = key.split("/")
        folder = next((a for a in ("/".join(parts[:j]) + "/" for j in range(len(parts) - 1, 0, -1)) if a in folders), None)
        if folder and ((folder, fmt) not in best or size < best[(folder, fmt)][1]):
            best[(folder, fmt)] = (key, size)
    with open(out_tsv, "w") as out:
        for (folder, fmt), (key, size) in sorted(best.items()):
            out.write(f"header_{fmt}\t{key}\t{size}\t{65535 if fmt == 'vcf' else 131071}\n")
    print(len(best), "header jobs", file=sys.stderr)


def parse(raw, meta):
    con = duckdb.connect(meta)
    rows = []
    listed_path = os.environ.get("SHOWCASE_LISTED_KEYS")
    listed = {line.rstrip("\n") for line in open(listed_path)} if listed_path and os.path.exists(listed_path) else None
    for line in open(os.path.join(raw, "index.tsv")):
        p = line.rstrip("\n").split("\t")
        if len(p) < 4 or not p[0].startswith("header_") or p[3] != "ok" or (listed is not None and p[1] not in listed):
            continue
        fmt, key = p[0][7:], p[1]
        data = open(os.path.join(raw, p[2]), "rb").read()
        if fmt == "vcf":
            contigs, samples, caller, hints, ref = parse_vcf(bgzf_text(data).decode("utf-8", "replace"))
            programs = []
        else:
            text = sam_header_from_bam(data) if fmt == "bam" else sam_header_from_cram(data)
            contigs, samples, programs, hints, ref = parse_sam_header(text)
            caller = None
        genome, basis = genome_of(contigs, hints)
        rows.append((key, fmt, genome, basis, len(contigs) or None, ";".join(samples[:50]) or None,
                     ";".join(programs[:20]) or None, caller, ref))
    con.execute("""create or replace table file_header (key varchar, fmt varchar, genome varchar, genome_basis varchar,
                   n_contigs int, samples varchar, programs varchar, caller varchar, reference varchar)""")
    con.executemany("insert into file_header values (?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
    print("file_header", len(rows), "with genome", sum(1 for r in rows if r[2]), file=sys.stderr)


if __name__ == "__main__":
    if sys.argv[1] == "jobs":
        jobs(*sys.argv[2:5])
    else:
        parse(*sys.argv[2:4])
