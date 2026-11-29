#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
benchmark_compare.py - lightweight A/B comparison of pdfparse.py vs raw text extraction.

Usage:
    python3 benchmark_compare.py PDF [PDF ...]
"""
from __future__ import annotations

import json
import os
import re
import statistics
import subprocess
import sys
import tempfile
import time
from collections import Counter

SCRIPTS = os.path.dirname(os.path.abspath(__file__))


def char_coverage(raw_text: str, parsed_blocks: list[dict]) -> float:
    norm = lambda s: re.sub(r"\s+", "", s or "")
    rc = Counter(norm(raw_text))
    if not rc:
        return 1.0
    gc = Counter(norm("".join(b.get("text", "") for b in parsed_blocks)))
    hit = sum(min(rc[k], gc[k]) for k in rc)
    return round(hit / sum(rc.values()), 4)


def count_interleaved_paragraphs(pdf_path: str, doc: dict) -> int:
    """Count wide paragraphs (>300pt) whose 20-char windows fail to stay within either left or right column."""
    try:
        import pymupdf as fitz
    except Exception:
        import fitz
    d = fitz.open(pdf_path)
    if d.needs_pass:
        d.authenticate("")
    col_texts = {}
    for i in range(d.page_count):
        p = d[i]
        w, h = p.rect.width, p.rect.height
        lt = re.sub(r"\s+", "", p.get_text("text", clip=fitz.Rect(0, 0, w / 2, h)))
        rt = re.sub(r"\s+", "", p.get_text("text", clip=fitz.Rect(w / 2, 0, w, h)))
        col_texts[i + 1] = (lt, rt, w)
    d.close()
    bad = 0
    for b in doc["blocks"]:
        if b["type"] != "paragraph":
            continue
        pg = b["page"]
        if pg not in col_texts:
            continue
        lt, rt, w = col_texts[pg]
        if (b["bbox"][2] - b["bbox"][0]) <= 0.52 * w or len(b["text"]) < 60:
            continue
        s = re.sub(r"\s+", "", b["text"])
        wins = [s[k:k + 20] for k in range(0, len(s) - 20, 15)]
        if not wins:
            continue
        hl = sum(1 for wn in wins if wn in lt) / len(wins)
        hr = sum(1 for wn in wins if wn in rt) / len(wins)
        if hl < 0.6 and hr < 0.6:
            bad += 1
    return bad


def run_one(pdf_path: str) -> dict:
    try:
        import pymupdf as fitz
    except Exception:
        import fitz
    t0 = time.time()
    d = fitz.open(pdf_path)
    if d.needs_pass and not d.authenticate(""):
        d.close()
        return {"pdf": os.path.basename(pdf_path), "status": "encrypted"}
    raw_text = "\n".join(p.get_text("text") for p in d)
    n_pages = d.page_count
    d.close()
    raw_s = round(time.time() - t0, 3)

    with tempfile.TemporaryDirectory() as td:
        t1 = time.time()
        r = subprocess.run(
            [sys.executable, os.path.join(SCRIPTS, "pdfparse.py"), pdf_path, "--out", td, "--no-render-flagged"],
            capture_output=True, text=True,
        )
        p_s = round(time.time() - t1, 3)
        if r.returncode not in (0, 4):
            return {"pdf": os.path.basename(pdf_path), "rc": r.returncode, "stderr": r.stderr[:200]}
        doc = json.load(open(os.path.join(td, "doc.json"), encoding="utf-8"))
        blocks = doc["blocks"]
        paras = [len(b["text"]) for b in blocks if b["type"] == "paragraph"]
        return {
            "pdf": os.path.basename(pdf_path),
            "pages": n_pages,
            "raw_s": raw_s,
            "parsed_s": p_s,
            "coverage": char_coverage(raw_text, blocks),
            "body_font": doc["meta"]["body_font_size"],
            "title_guess": (doc["meta"]["title_guess"] or "")[:70],
            "columns": [q.get("columns") for q in doc["quality"]["pages"]],
            "blocks": len(blocks),
            "headings": sum(1 for b in blocks if b["type"] == "heading"),
            "para_median_len": int(statistics.median(paras)) if paras else 0,
            "interleaved_paras": count_interleaved_paragraphs(pdf_path, doc),
            "tables": len(doc["tables"]),
            "equations": len(doc["equations"]),
            "references": len(doc["references"]),
            "warnings": [w["code"] for w in doc["quality"]["warnings"]],
        }


def main(argv=None):
    pdfs = (argv or sys.argv[1:])
    if not pdfs:
        print("Usage: python3 benchmark_compare.py PDF [PDF ...]")
        return 2
    rows = [run_one(p) for p in pdfs]
    print(json.dumps(rows, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
