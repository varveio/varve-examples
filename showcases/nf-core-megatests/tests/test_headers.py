"""The header readers, on headers made up here: a BAM's first blocks, a CRAM's first container, a VCF."""
import gzip
import importlib.util
import os
import struct

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location("headers", os.path.join(os.path.dirname(HERE), "megatests", "harvest", "file_headers.py"))
headers = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(headers)

SAM = "\n".join([
    "@HD\tVN:1.6\tSO:coordinate",
    "@SQ\tSN:chr1\tLN:248956422\tUR:s3://example/genomes/GRCh38/genome.fa",
    "@SQ\tSN:chr2\tLN:242193529",
    "@RG\tID:1\tSM:SAMPLE_A",
    "@RG\tID:2\tSM:SAMPLE_A",
    "@RG\tID:3\tSM:SAMPLE_B",
    "@PG\tID:STAR\tPN:STAR\tVN:2.7.11b",
    "@PG\tID:samtools.1\tVN:1.21",
]) + "\n"


def bam_head(text: str, cut: int = 0) -> bytes:
    """The start of a BAM file: gzip members holding the magic, the header length and the header."""
    body = b"BAM\x01" + struct.pack("<i", len(text)) + text.encode() + struct.pack("<i", 2)
    whole = gzip.compress(body) + gzip.compress(b"\x00" * 5000)
    return whole[:len(whole) - cut] if cut else whole


def test_bam_header_from_a_cut_download():
    # A ranged read ends mid-block: everything before the cut still reads.
    text = headers.sam_header_from_bam(bam_head(SAM, cut=20))
    assert text == SAM
    assert headers.sam_header_from_bam(b"not a bam") == ""


def test_sam_header_fields():
    contigs, samples, programs, hints, reference = headers.parse_sam_header(SAM)
    assert contigs == [("chr1", 248956422), ("chr2", 242193529)]
    assert samples == ["SAMPLE_A", "SAMPLE_B"]
    assert programs == ["STAR 2.7.11b", "samtools 1.21"]
    assert reference == "genome.fa"
    assert headers.genome_of(contigs, hints) == ("GRCh38", "the reference file's name")
    assert headers.genome_of(contigs, []) == ("GRCh38", "the length of contig chr1")
    assert headers.genome_of([("x", 12345)], []) == (None, None)


def test_cram_header_in_a_gzip_block():
    block = struct.pack("<i", len(SAM)) + SAM.encode()
    raw = b"CRAM\x03\x00" + b"\x00" * 20 + gzip.compress(block) + b"\x00" * 100
    assert headers.sam_header_from_cram(raw).startswith("@HD\tVN:1.6")


def test_vcf_header():
    text = "\n".join([
        "##fileformat=VCFv4.2",
        "##source=strelka",
        "##reference=file:///refs/GRCh37/human_g1k_v37.fasta",
        "##contig=<ID=1,length=249250621>",
        "#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tNORMAL\tTUMOR",
        "1\t100\t.\tA\tT\t50\tPASS\t.\tGT\t0/0\t0/1",
    ])
    assert headers.bgzf_text(gzip.compress(text.encode())).decode() == text
    contigs, samples, caller, hints, reference = headers.parse_vcf(text)
    assert contigs == [("1", 249250621)]
    assert samples == ["NORMAL", "TUMOR"]
    assert caller == "strelka"
    assert reference == "human_g1k_v37.fasta"
    assert headers.genome_of(contigs, hints)[0] == "GRCh37"


def test_the_report_outcome_rule_is_the_examples():
    """The harvest's report parser is a script, so its rule is compared as text with the tested one in nextflow/run_files.py."""
    import re
    import sys
    sys.path.insert(0, os.path.join(os.path.dirname(HERE), "..", "..", "nextflow"))
    import run_files
    with open(os.path.join(os.path.dirname(HERE), "megatests", "harvest", "run_files.py")) as handle:
        source = handle.read()
    assert f"BANNER = re.compile(r'{run_files.BANNER.pattern}')" in source
    assert '"completed successfully" in h' not in source, "the outcome is never a phrase found anywhere in the page"
    assert re.search(r"status = \(.failed. if banner", source)
