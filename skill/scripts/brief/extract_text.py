#!/usr/bin/env python3
"""Pull readable text out of office files so decks, one-pagers and PRDs can be read.

Supports .docx/.pptx/.xlsx (stdlib zip + XML), .pdf (pdftotext when installed),
and .doc/.rtf/.odt/.pages via macOS textutil when present. Local only: nothing
is uploaded anywhere. Prints text to stdout, or writes one .txt per input into
--out-dir, which write_guard.py keeps outside every input's and --root's
project (its git checkout, else that folder) or under its top-level promo-brief/.

Usage: python3 extract_text.py <file> [<file> ...] [--out-dir DIR] [--root PROJECT] [--max-chars N] [--overwrite]
"""
import argparse
import os
import re
import shutil
import subprocess
import sys
import zipfile
from xml.etree import ElementTree as ET

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import skill_env  # noqa: E402
skill_env.check("extract_text.py")

sys.dont_write_bytecode = True  # keep the skill folder free of __pycache__
from write_guard import check_new, check_out_for, makedirs, prepare, write_file  # noqa: E402


def xml_text(data, para_tags):
    root = ET.fromstring(data)
    out, buf = [], []
    for el in root.iter():
        tag = el.tag.rsplit("}", 1)[-1]
        if tag == "t" and el.text:
            buf.append(el.text)
        elif tag in para_tags and buf:
            out.append("".join(buf))
            buf = []
    if buf:
        out.append("".join(buf))
    return "\n".join(s for s in out if s.strip())


MAX_MEMBER = 20 * 1024 * 1024    # one XML part, uncompressed
MAX_UNZIPPED = 200 * 1024 * 1024  # the whole file, uncompressed (as materials.py)
CONVERT_TIMEOUT = 120             # seconds for pdftotext or textutil (as materials.py)


def from_zip(path):
    ext = os.path.splitext(path)[1].lower()
    with zipfile.ZipFile(path) as z:
        infos = z.infolist()
        if sum(i.file_size for i in infos) > MAX_UNZIPPED or any(i.file_size > MAX_MEMBER for i in infos):
            raise ValueError(f"{os.path.basename(path)} expands past the size caps; not read")
        names = z.namelist()
        if ext == ".docx":
            parts = [n for n in names if re.match(r"word/(document|header\d*|footer\d*)\.xml$", n)]
            return "\n".join(xml_text(z.read(n), {"p"}) for n in parts)
        if ext == ".pptx":
            slides = sorted((n for n in names if re.match(r"ppt/slides/slide\d+\.xml$", n)),
                            key=lambda n: int(re.search(r"(\d+)", n.rsplit("/", 1)[1]).group(1)))
            chunks = []
            for i, n in enumerate(slides, 1):
                body = xml_text(z.read(n), {"p"})
                notes = f"ppt/notesSlides/notesSlide{i}.xml"
                if notes in names:
                    nt = xml_text(z.read(notes), {"p"})
                    if nt.strip():
                        body += "\n[notes] " + nt
                chunks.append(f"--- slide {i} ---\n{body}")
            return "\n".join(chunks)
        if ext == ".xlsx" and "xl/sharedStrings.xml" in names:
            return xml_text(z.read("xl/sharedStrings.xml"), {"si"})
    return ""


def extract(path):
    ext = os.path.splitext(path)[1].lower()
    if ext in {".docx", ".pptx", ".xlsx"}:
        return from_zip(path)
    if ext == ".pdf":
        if shutil.which("pdftotext"):
            return subprocess.run(["pdftotext", "-layout", path, "-"], capture_output=True, text=True, timeout=CONVERT_TIMEOUT).stdout
        return "[pdftotext not installed: open the PDF with the Read tool instead]"
    if ext in {".doc", ".rtf", ".odt", ".pages", ".html"} and shutil.which("textutil"):
        return subprocess.run(["textutil", "-convert", "txt", "-stdout", path], capture_output=True, text=True,
                              timeout=CONVERT_TIMEOUT).stdout
    if ext in {".key", ".ppt"}:
        return "[binary deck: get a PDF/PPTX export from the operator, or view its preview images]"
    with open(path, encoding="utf-8", errors="ignore") as fh:
        return fh.read()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="+")
    ap.add_argument("--out-dir")
    ap.add_argument("--root", action="append", default=[], help="project root to protect (inputs' projects are always protected)")
    ap.add_argument("--job", help="the job file: a folder inside its output_dir is accepted even inside the project")
    ap.add_argument("--max-chars", type=int, default=60000)
    ap.add_argument("--overwrite", action="store_true", help="replace .txt files from an earlier run")
    a = ap.parse_args()
    targets, used = {}, set()
    if a.out_dir:
        out_dir, gitignores = check_out_for(a.out_dir, a.root + [f for f in a.files if os.path.exists(f)], a.job)
        for f in a.files:
            name = re.sub(r"[^\w.-]+", "-", os.path.basename(f)) + ".txt"
            stem, n = name[:-4], 2
            while name in used:  # same basename from two folders
                name = f"{stem}-{n}.txt"
                n += 1
            used.add(name)
            targets[f] = os.path.join(out_dir, name)
        check_new(targets.values(), a.overwrite, out_dir)
        prepare(gitignores)
        makedirs(out_dir, out_dir)
    for f in a.files:
        try:
            txt = extract(f)
        except Exception as e:  # a corrupt file should not stop the batch
            txt = f"[could not extract: {e}]"
        txt = re.sub(r"\n{3,}", "\n\n", txt)[: a.max_chars]
        if f in targets:
            write_file(targets[f], f"source: {os.path.abspath(f)}\n\n{txt}", out_dir, a.overwrite)
            print(f"{f} -> {targets[f]} ({len(txt)} chars)")
        else:
            print(f"===== {f} ({len(txt)} chars) =====\n{txt}\n")


if __name__ == "__main__":
    sys.exit(main())
