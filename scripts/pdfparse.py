#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
pdfparse.py - layout-aware scientific PDF parser with crash-isolated table extraction,
character-weighted body-font estimation, figure-label isolation, and block-level anchors.

Part of the `weekly-skill` (文献文档解析) Skill. Deterministic: zero LLM calls.

Usage:
    python3 pdfparse.py PDF [--out DIR] [--ocr auto|off|force] [--lang eng+chi_sim]
                            [--max-pages N] [--backend auto|fitz|pdfplumber|pdftotext]
                            [--no-render-flagged]
    python3 pdfparse.py --probe

Exit codes: 0 ok; 2 cannot open / encrypted; 3 no backend available; 4 no text at all.
"""
from __future__ import annotations

import argparse
import csv
import html
import io
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import unicodedata
from collections import Counter, defaultdict

VERSION = "5.0.0"

LIGATURES = {
    "\ufb00": "ff", "\ufb01": "fi", "\ufb02": "fl", "\ufb03": "ffi", "\ufb04": "ffl",
    "\ufb05": "st", "\ufb06": "st", "\u00ad": "",
}
CAPTION_RE = re.compile(
    r"^\s*(Figure|Fig\.?|FIGURE|FIG\.?|Table|TABLE|Tab\.|Scheme|Algorithm|Chart|"
    r"Supplementary\s+(?:Figure|Table|Fig\.?)|Extended\s+Data\s+(?:Fig\.?|Table)|图|表)\s*"
    r"(S?\d+[A-Za-z]?|[IVX]+)\s*[\.:：\|]?", re.U)
NUM_HEADING_RE = re.compile(r"^\s*((?:\d+\.)*\d+\.?|[IVXLC]+\.|[A-H]\.|第[一二三四五六七八九十\d]+[章节部分])\s+\S")
KNOWN_HEADINGS = {
    "abstract", "introduction", "background", "related work", "related works", "method", "methods",
    "methodology", "materials and methods", "experimental", "experiments", "experimental section",
    "results", "results and discussion", "discussion", "conclusion", "conclusions", "summary",
    "acknowledgment", "acknowledgments", "acknowledgement", "acknowledgements", "references",
    "bibliography", "appendix", "supplementary material", "keywords", "key words", "notes",
    "data availability", "code availability", "author contributions", "competing interests",
    "conflict of interest", "funding", "online content", "reporting summary", "statistics and reproducibility",
    "摘要", "关键词", "引言", "前言", "方法", "材料与方法", "结果", "讨论", "结论", "参考文献", "致谢", "附录",
}
REF_HEADINGS = {"references", "bibliography", "参考文献", "literature cited", "references and notes"}
BANNER_WORDS = {
    "article", "research article", "letter", "letters", "review", "review article",
    "brief communication", "communication", "perspective", "editorial", "commentary",
    "open", "open access", "original article", "short report", "technical report",
    "nature communications", "nature immunology", "cellular & molecular immunology",
    "nature", "science", "cell", "pnas", "online methods",
}
AUTHOR_LINE_RE = re.compile(r"(✉|@|\^\{\d|\d,\d|et\s+al\.,|\bUniversity\b|\bInstitute\b|\bDepartment\b)", re.I)
AXIS_TICK_RE = re.compile(r"^[\d\.\-\+%eE\s/,]+$")
EQNUM_RE = re.compile(r"\(\s*(\d+[a-z]?|[A-Z]\.?\d+)\s*\)\s*$")
STRONG_MATH_OPS = set("=≈≠≤≥∑∏∫∂∇√∞∈∉⊂⊆∪∩→←↔⇒±×")
MATH_CHARS = set("=+−-×·∑∏∫∂∇√∞≈≠≤≥±∈∉⊂⊆∪∩→←↔⇒αβγδεζηθικλμνξοπρστυφχψωΓΔΘΛΞΠΣΦΨΩ^_/|‖⟨⟩()[]{}")


def norm_text(s: str) -> str:
    if not s:
        return ""
    for k, v in LIGATURES.items():
        s = s.replace(k, v)
    s = s.replace("\u00a0", " ").replace("\u2009", " ").replace("\u200b", "")
    return "".join(ch for ch in s if ch in "\t\n" or unicodedata.category(ch)[0] != "C" or is_pua(ch))


def is_pua(ch: str) -> bool:
    o = ord(ch)
    return 0xE000 <= o <= 0xF8FF or 0xF0000 <= o <= 0xFFFFD


def is_cjk(ch: str) -> bool:
    o = ord(ch)
    return (0x4E00 <= o <= 0x9FFF) or (0x3400 <= o <= 0x4DBF) or (0x3000 <= o <= 0x303F) or (0xFF00 <= o <= 0xFFEF)


def join_text(a: str, b: str, stats: Counter) -> str:
    if not a:
        return b
    if not b:
        return a
    if a.endswith("-") and len(a) > 1 and a[-2].isalpha() and b[:1].islower():
        stats["dehyphenated"] += 1
        return a[:-1] + b
    if is_cjk(a[-1]) or is_cjk(b[0]):
        return a + b
    return a + " " + b


def garble_counts(text: str) -> dict:
    return {
        "replacement_char": text.count("\ufffd"),
        "pua_chars": sum(1 for c in text if is_pua(c)),
        "cid_tokens": len(re.findall(r"\(cid:\d+\)", text)),
    }


def which(cmd: str):
    return shutil.which(cmd)


# ----------------------------------------------------------------------------- probe

def probe() -> dict:
    info = {"python": sys.version.split()[0], "skill_parser_version": VERSION, "modules": {}, "binaries": {}}
    for mod in ("pymupdf", "fitz", "pdfplumber", "pdfminer", "pypdf", "PIL", "pytesseract", "rapidocr_onnxruntime", "numpy"):
        try:
            m = __import__(mod)
            info["modules"][mod] = getattr(m, "__version__", None) or getattr(m, "VersionBind", None) or "present"
        except Exception:
            info["modules"][mod] = None
    for b in ("pdftotext", "pdftoppm", "pdfinfo", "tesseract", "qpdf", "mutool"):
        info["binaries"][b] = which(b)
    if info["binaries"].get("tesseract"):
        try:
            out = subprocess.run(["tesseract", "--list-langs"], capture_output=True, text=True, timeout=15)
            info["tesseract_langs"] = [l.strip() for l in out.stdout.splitlines()[1:] if l.strip()]
        except Exception as e:
            info["tesseract_langs"] = f"error: {e}"
    return info


# ----------------------------------------------------------------------------- line helpers

def split_spans_into_lines(spans, page_w, page_no, src="text"):
    """spans: (x0,y0,x1,y1,text,size,bold) sharing a baseline.
    Uses a tight threshold (1.15*size, handles 12pt real journal gutters) ONLY in the central
    gutter band, and a wide threshold inside columns so justified word spaces stay intact."""
    spans = sorted(spans, key=lambda s: s[0])
    out, cur = [], []
    for sp in spans:
        if cur:
            gap = sp[0] - cur[-1][2]
            size = max(cur[-1][5], sp[5], 1.0)
            cut_x = (cur[-1][2] + sp[0]) / 2.0
            in_mid_gutter = (0.45 * page_w <= cut_x <= 0.55 * page_w)
            in_center_gutter = (0.38 * page_w <= cut_x <= 0.62 * page_w)
            in_side_gutter = (0.28 * page_w <= cut_x <= 0.72 * page_w)
            if (
                (in_mid_gutter and gap > max(0.95 * size, 8.5))
                or (in_center_gutter and gap > max(1.12 * size, 0.015 * page_w))
                or (in_side_gutter and gap > max(2.2 * size, 0.032 * page_w))
                or gap > max(3.0 * size, 0.06 * page_w)
            ):
                out.append(cur)
                cur = []
        cur.append(sp)
    if cur:
        out.append(cur)
    lines = []
    for grp in out:
        sizes = [sp[5] for sp in grp if sp[4].strip()]
        base_size = max(sizes) if sizes else 0.0
        main_cys = [(sp[1] + sp[3]) / 2 for sp in grp if sp[4].strip() and sp[5] >= base_size * 0.85]
        base_cy = statistics.median(main_cys) if main_cys else 0.0
        text = ""
        prev_x1 = None
        for idx_sp, sp in enumerate(grp):
            t = sp[4]
            t_strip = t.strip()
            is_script = (
                idx_sp > 0 and base_size > 0 and sp[5] > 0 and sp[5] <= base_size * 0.82
                and 0 < len(t_strip) <= 18 and main_cys
            )
            script_tag = None
            if is_script:
                cy = (sp[1] + sp[3]) / 2
                if cy < base_cy - 0.16 * base_size:
                    script_tag = "^"
                elif cy > base_cy + 0.16 * base_size:
                    script_tag = "_"
            if prev_x1 is not None and not script_tag and sp[0] - prev_x1 > 0.15 * max(sp[5], 1) and not text.endswith(" ") and not t.startswith(" "):
                text += " "
            if script_tag:
                body_s = t_strip if len(t_strip) == 1 else "{" + t_strip + "}"
                text = text.rstrip() + f"{script_tag}{body_s}"
                if t.endswith(" "):
                    text += " "
            else:
                text += t
            prev_x1 = sp[2]
        text = re.sub(r"\s+", " ", norm_text(text)).strip()
        if not text:
            continue
        # Character-weighted size for the line
        w_sizes = [sp[5] for sp in grp for _ in range(max(1, len(sp[4].strip()))) if sp[4].strip()]
        lines.append({
            "page": page_no, "x0": min(s[0] for s in grp), "y0": min(s[1] for s in grp),
            "x1": max(s[2] for s in grp), "y1": max(s[3] for s in grp), "text": text,
            "size": round(statistics.median(w_sizes), 2) if w_sizes else 0.0,
            "bold": all(s[6] for s in grp if s[4].strip()) if sizes else False,
            "src": src, "conf": None,
        })
    return lines


def group_by_baseline(items, tol_ratio=0.45):
    items = sorted(items, key=lambda s: ((s[1] + s[3]) / 2, s[0]))
    rows = []
    for it in items:
        cy = (it[1] + it[3]) / 2
        h = max(it[3] - it[1], 1)
        placed = False
        for row in reversed(rows[-6:]):
            rcy, rh = row["cy"], row["h"]
            if abs(cy - rcy) <= tol_ratio * max(h, rh) and not overlaps_x_any(it, row["items"]):
                row["items"].append(it)
                n = len(row["items"])
                row["cy"] = (rcy * (n - 1) + cy) / n
                placed = True
                break
        if not placed:
            rows.append({"cy": cy, "h": h, "items": [it]})
    return [r["items"] for r in rows]


def overlaps_x_any(it, items):
    for o in items:
        if min(it[2], o[2]) - max(it[0], o[0]) > 0.5 * min(it[2] - it[0], o[2] - o[0], 1e9):
            return True
    return False


# ----------------------------------------------------------------------------- crash-isolated table worker

def _table_worker(pdf_path: str, page_idx: int):
    """Run PyMuPDF find_tables in an isolated subprocess so C-level SIGSEGV never kills parent."""
    try:
        import pymupdf as fitz
    except Exception:
        import fitz
    doc = fitz.open(pdf_path)
    if doc.needs_pass:
        doc.authenticate("")
    page = doc[page_idx]
    out = []
    if hasattr(page, "find_tables"):
        tabs = page.find_tables()
        for t in tabs.tables:
            rows = t.extract()
            if rows and len(rows) >= 2 and max(len(r) for r in rows) >= 2:
                out.append({"bbox": list(t.bbox), "rows": rows, "method": "fitz.find_tables"})
        if not out:
            tabs2 = page.find_tables(vertical_strategy="text", horizontal_strategy="lines")
            for t in tabs2.tables:
                rows = t.extract()
                if rows and len(rows) >= 2 and max(len(r) for r in rows) >= 2:
                    avg_cell = statistics.mean([len(str(c or "")) for r in rows for c in r])
                    if len(rows[0]) == 2 and avg_cell > 90:
                        continue
                    out.append({"bbox": list(t.bbox), "rows": rows, "method": "fitz.find_tables(booktabs)"})
    doc.close()
    print(json.dumps(out, ensure_ascii=False))


def isolated_fitz_tables(pdf_path: str, page_idx: int, timeout: int = 8):
    """Invoke _table_worker in a subprocess; safely catch C-level segfaults (rc=139 / negative signal)."""
    try:
        r = subprocess.run(
            [sys.executable, os.path.abspath(__file__), "--_table-worker", pdf_path, str(page_idx)],
            capture_output=True, text=True, timeout=timeout,
        )
        if r.returncode != 0:
            return [], f"table_worker_crash(rc={r.returncode})"
        return json.loads(r.stdout or "[]"), None
    except subprocess.TimeoutExpired:
        return [], f"table_worker_timeout({timeout}s)"
    except Exception as e:
        return [], f"table_worker_error({e})"


# ----------------------------------------------------------------------------- backends

class Backend:
    name = "none"

    def __init__(self, path):
        self.path = path
        self.encrypted = False

    def page_count(self):
        raise NotImplementedError

    def page_size(self, i):
        raise NotImplementedError

    def lines(self, i):
        raise NotImplementedError

    def page_has_table_clues(self, i, page_lines):
        if any(re.match(r"^\s*(Table|TABLE|Tab\.|表|Supplementary Table|Extended Data Table)\s*", l["text"]) for l in page_lines):
            return True
        return False

    def images(self, i):
        return []

    def tables(self, i, page_lines):
        return [], None

    def close(self):
        pass


def merge_same_baseline_fragments(lines, page_w):
    """Rejoin PyMuPDF lines split on the same baseline by justified word spacing.
    Strictly forbids merging across the central column gutter (>=10pt around page midpoint)."""
    normal = [l for l in lines if not l.get("rotated")]
    rotated = [l for l in lines if l.get("rotated")]
    normal.sort(key=lambda l: (round((l["y0"] + l["y1"]) / 2, 1), l["x0"]))
    out = []
    for l in normal:
        merged = False
        cy = (l["y0"] + l["y1"]) / 2
        lh = max(l["y1"] - l["y0"], 1.0)
        for prev in reversed(out[-6:]):
            pcy = (prev["y0"] + prev["y1"]) / 2
            plh = max(prev["y1"] - prev["y0"], 1.0)
            gap = l["x0"] - prev["x1"]
            sz = max(prev["size"], l["size"], 8.0)
            cut_x = (prev["x1"] + l["x0"]) / 2
            # Hard guard: never bridge the central gutter band (handles 9-12pt journal gutters)
            across_gutter = (
                (0.40 * page_w <= cut_x <= 0.60 * page_w and gap > min(1.0 * sz, 9.0))
                or (prev["x1"] <= 0.505 * page_w and l["x0"] >= 0.495 * page_w and gap > 0.75 * sz)
            )
            if (abs(cy - pcy) <= 0.30 * min(lh, plh)
                    and abs((prev["size"] or sz) - (l["size"] or sz)) <= 0.7
                    and -1.5 <= gap <= max(1.45 * sz, 11.5)
                    and not across_gutter
                    and prev["src"] == l["src"]):
                sep = "" if (is_cjk(prev["text"][-1]) or is_cjk(l["text"][0])) else " "
                prev["text"] = prev["text"].rstrip() + sep + l["text"].lstrip()
                prev["x1"] = max(prev["x1"], l["x1"])
                prev["y0"] = min(prev["y0"], l["y0"])
                prev["y1"] = max(prev["y1"], l["y1"])
                merged = True
                break
        if not merged:
            out.append(l)
    return out + rotated


class FitzBackend(Backend):
    name = "fitz"

    def __init__(self, path):
        super().__init__(path)
        try:
            import pymupdf as fitz
        except Exception:
            import fitz
        self.fitz = fitz
        self.doc = fitz.open(path)
        if self.doc.needs_pass and not self.doc.authenticate(""):
            raise PermissionError("PDF is encrypted and needs a password")
        self.encrypted = bool(self.doc.is_encrypted)

    def page_count(self):
        return self.doc.page_count

    def page_size(self, i):
        r = self.doc[i].rect
        return r.width, r.height

    def lines(self, i):
        page = self.doc[i]
        w, _ = self.page_size(i)
        d = page.get_text("dict", flags=self.fitz.TEXT_PRESERVE_WHITESPACE | self.fitz.TEXT_MEDIABOX_CLIP)
        out = []
        for b in d.get("blocks", []):
            if b.get("type", 0) != 0:
                continue
            for ln in b.get("lines", []):
                dirx, diry = ln.get("dir", (1, 0))
                if abs(diry) > 0.3:
                    t = "".join(s.get("text", "") for s in ln.get("spans", [])).strip()
                    if t:
                        x0, y0, x1, y1 = ln["bbox"]
                        out.append({"page": i + 1, "x0": x0, "y0": y0, "x1": x1, "y1": y1, "text": norm_text(t),
                                    "size": 0.0, "bold": False, "src": "text", "conf": None, "rotated": True})
                    continue
                spans = []
                for s in ln.get("spans", []):
                    t = s.get("text", "")
                    if not t.strip():
                        continue
                    x0, y0, x1, y1 = s["bbox"]
                    bold = bool(s.get("flags", 0) & 16) or "bold" in s.get("font", "").lower()
                    spans.append((x0, y0, x1, y1, t, float(s.get("size", 0)), bold))
                if spans:
                    out.extend(split_spans_into_lines(spans, w, i + 1))
        return merge_same_baseline_fragments(out, w)

    def page_has_table_clues(self, i, page_lines):
        if super().page_has_table_clues(i, page_lines):
            return True
        # Check for >=3 long horizontal rules (typical of ruled/booktabs tables)
        try:
            w, _ = self.page_size(i)
            hlines = 0
            for d in self.doc[i].get_drawings():
                r = d.get("rect")
                if r and (r.x1 - r.x0) > 0.35 * w and (r.y1 - r.y0) <= 3.0:
                    hlines += 1
                    if hlines >= 3:
                        return True
        except Exception:
            pass
        return False

    def images(self, i):
        """Return merged clusters of raster image XObjects (pad=40pt merges multi-panel figures)."""
        page = self.doc[i]
        pw, ph = self.page_size(i)
        raw = []
        try:
            for info in page.get_image_info():
                x0, y0, x1, y1 = info["bbox"]
                w, h = x1 - x0, y1 - y0
                if w > 40 and h > 40 and not (w > 0.96 * pw and h > 0.96 * ph):
                    raw.append([x0, y0, x1, y1])
        except Exception:
            pass
        return merge_rects(raw, pad=40.0)

    def tables(self, i, page_lines):
        if not self.page_has_table_clues(i, page_lines):
            return [], None
        return isolated_fitz_tables(self.path, i, timeout=8)

    def render_png(self, i, dpi, path):
        pix = self.doc[i].get_pixmap(dpi=dpi)
        pix.save(path)
        return path

    def close(self):
        self.doc.close()


class PlumberBackend(Backend):
    name = "pdfplumber"

    def __init__(self, path):
        super().__init__(path)
        import pdfplumber
        self.pdf = pdfplumber.open(path)

    def page_count(self):
        return len(self.pdf.pages)

    def page_size(self, i):
        p = self.pdf.pages[i]
        return float(p.width), float(p.height)

    def lines(self, i):
        p = self.pdf.pages[i]
        w, _ = self.page_size(i)
        words = p.extract_words(extra_attrs=["size", "fontname"], keep_blank_chars=False, use_text_flow=False)
        items = [(float(x["x0"]), float(x["top"]), float(x["x1"]), float(x["bottom"]), x["text"] + " ",
                  float(x.get("size", 0)), "bold" in str(x.get("fontname", "")).lower()) for x in words]
        out = []
        for row in group_by_baseline(items):
            out.extend(split_spans_into_lines(row, w, i + 1))
        return out

    def images(self, i):
        p = self.pdf.pages[i]
        raw = [[float(im["x0"]), float(im["top"]), float(im["x1"]), float(im["bottom"])]
               for im in p.images if float(im["x1"]) - float(im["x0"]) > 35 and float(im["bottom"]) - float(im["top"]) > 35]
        return merge_rects(raw, pad=16.0)

    def tables(self, i, page_lines):
        if not self.page_has_table_clues(i, page_lines):
            return [], None
        p = self.pdf.pages[i]
        out = []
        try:
            for t in p.find_tables():
                rows = t.extract()
                if rows and len(rows) >= 2 and max(len(r) for r in rows) >= 2:
                    out.append({"bbox": list(t.bbox), "rows": rows, "method": "pdfplumber.find_tables"})
        except Exception as e:
            return [], f"pdfplumber tables failed: {e}"
        return out, None

    def close(self):
        self.pdf.close()


class PdftotextBackend(Backend):
    name = "pdftotext"

    def __init__(self, path):
        super().__init__(path)
        if not which("pdftotext"):
            raise RuntimeError("pdftotext not found")
        with tempfile.TemporaryDirectory() as td:
            out = os.path.join(td, "o.html")
            r = subprocess.run(["pdftotext", "-bbox-layout", path, out], capture_output=True, text=True, timeout=300)
            if r.returncode != 0:
                msg = r.stderr.strip()
                if "password" in msg.lower() or "encrypt" in msg.lower():
                    raise PermissionError(msg)
                raise RuntimeError(msg or "pdftotext failed")
            with open(out, encoding="utf-8", errors="replace") as f:
                self.html = f.read()
        self.pages = []
        for pm in re.finditer(r'<page width="([\d.]+)" height="([\d.]+)">(.*?)</page>', self.html, re.S):
            w, h, body = float(pm.group(1)), float(pm.group(2)), pm.group(3)
            lines = []
            for lm in re.finditer(r"<line[^>]*>(.*?)</line>", body, re.S):
                words = [(float(a), float(b), float(c), float(d), html.unescape(t) + " ", 10.0, False)
                         for a, b, c, d, t in re.findall(
                             r'<word xMin="([\d.]+)" yMin="([\d.]+)" xMax="([\d.]+)" yMax="([\d.]+)">(.*?)</word>',
                             lm.group(1), re.S)]
                if words:
                    hgt = statistics.median([wd[3] - wd[1] for wd in words])
                    words = [(a, b, c, d, t, hgt * 0.85, bo) for a, b, c, d, t, _, bo in words]
                    lines.append(words)
            self.pages.append((w, h, lines))

    def page_count(self):
        return len(self.pages)

    def page_size(self, i):
        return self.pages[i][0], self.pages[i][1]

    def lines(self, i):
        w, _, rows = self.pages[i]
        out = []
        for row in rows:
            out.extend(split_spans_into_lines(row, w, i + 1))
        return out


def merge_rects(rects, pad=12.0):
    rects = [list(r) for r in rects]
    changed = True
    while changed:
        changed = False
        out = []
        while rects:
            a = rects.pop(0)
            merged_any = False
            for idx, b in enumerate(rects):
                if (a[0] - pad <= b[2] and a[2] + pad >= b[0] and a[1] - pad <= b[3] and a[3] + pad >= b[1]):
                    a = [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]
                    rects.pop(idx)
                    merged_any = True
                    changed = True
                    break
            out.append(a)
        rects = out
    return [tuple(r) for r in rects]


def open_backend(path, prefer="auto"):
    order = ["fitz", "pdfplumber", "pdftotext"] if prefer == "auto" else [prefer]
    errors = {}
    for name in order:
        try:
            if name == "fitz":
                return FitzBackend(path), errors
            if name == "pdfplumber":
                return PlumberBackend(path), errors
            if name == "pdftotext":
                return PdftotextBackend(path), errors
        except PermissionError:
            raise
        except Exception as e:
            errors[name] = f"{type(e).__name__}: {e}"
    return None, errors


# ----------------------------------------------------------------------------- OCR

def ocr_page(backend, i, lang, dpi=300, timeout=120):
    page_no = i + 1
    with tempfile.TemporaryDirectory() as td:
        png = os.path.join(td, "p.png")
        try:
            if isinstance(backend, FitzBackend):
                backend.render_png(i, dpi, png)
            elif which("pdftoppm"):
                subprocess.run(["pdftoppm", "-r", str(dpi), "-f", str(page_no), "-l", str(page_no), "-png",
                                "-singlefile", backend.path, os.path.join(td, "p")], check=True, timeout=timeout)
            else:
                return [], "no renderer (PyMuPDF/pdftoppm) for OCR"
        except Exception as e:
            return [], f"render failed: {e}"
        tsv = None
        if which("tesseract"):
            try:
                r = subprocess.run(["tesseract", png, "stdout", "-l", lang, "--psm", "1", "tsv"],
                                   capture_output=True, text=True, timeout=timeout)
                if r.returncode != 0 and lang != "eng":
                    r = subprocess.run(["tesseract", png, "stdout", "-l", "eng", "--psm", "1", "tsv"],
                                       capture_output=True, text=True, timeout=timeout)
                tsv = r.stdout if r.returncode == 0 else None
                if tsv is None:
                    return [], f"tesseract failed: {r.stderr.strip()[:200]}"
            except Exception as e:
                return [], f"tesseract error: {e}"
        else:
            try:
                import pytesseract
                from PIL import Image
                tsv = pytesseract.image_to_data(Image.open(png), lang=lang)
            except Exception as e:
                return [], f"no OCR engine available ({e})"
    scale = 72.0 / dpi
    groups = defaultdict(list)
    rd = csv.DictReader(io.StringIO(tsv), delimiter="\t", quoting=csv.QUOTE_NONE)
    for row in rd:
        try:
            if int(row.get("level", 0)) != 5:
                continue
            txt = (row.get("text") or "").strip()
            conf = float(row.get("conf", -1))
        except Exception:
            continue
        if not txt:
            continue
        key = (row["block_num"], row["par_num"], row["line_num"])
        l, t, w, h = (float(row[k]) * scale for k in ("left", "top", "width", "height"))
        groups[key].append((l, t, l + w, t + h, txt, conf))
    lines = []
    for key, ws in groups.items():
        ws.sort(key=lambda x: x[0])
        confs = [w[5] for w in ws if w[5] >= 0]
        lines.append({"page": page_no, "x0": min(w[0] for w in ws), "y0": min(w[1] for w in ws),
                      "x1": max(w[2] for w in ws), "y1": max(w[3] for w in ws),
                      "text": norm_text(" ".join(w[4] for w in ws)),
                      "size": round(statistics.median([w[3] - w[1] for w in ws]) * 0.85, 2),
                      "bold": False, "src": "ocr", "conf": round(sum(confs) / len(confs), 1) if confs else None})
    return lines, f"ocr dpi={dpi} lang={lang}"


# ----------------------------------------------------------------------------- layout analysis

def estimate_body_font_size(pages_lines, sizes) -> float:
    """Character-weighted mode of font size in the central body band (y in 8%..92%)."""
    weights = Counter()
    for p, lines in enumerate(pages_lines):
        h = sizes[p][1]
        for l in lines:
            if l.get("rotated") or not l["size"] or l["size"] < 5.5 or l["size"] > 15.0:
                continue
            if l["y0"] < 0.08 * h or l["y1"] > 0.92 * h:
                continue
            nch = len(l["text"].replace(" ", ""))
            if nch >= 15:
                weights[round(l["size"] * 2) / 2] += nch
    if not weights:
        all_s = [l["size"] for ls in pages_lines for l in ls if l["size"] and len(l["text"]) > 10]
        return round(statistics.median(all_s), 2) if all_s else 10.0
    return float(weights.most_common(1)[0][0])


def merge_drop_caps(lines, body_size):
    """Merge drop-cap single capital letters (height > 1.6*body_size) into the adjacent body line."""
    drop_idx = set()
    for idx, l in enumerate(lines):
        t = l["text"].strip()
        lh = l["y1"] - l["y0"]
        if len(t) == 1 and t.isupper() and (lh > 1.6 * body_size or l["size"] > 1.6 * body_size):
            # Find closest normal line immediately to the right overlapping vertically
            best = None
            for j, o in enumerate(lines):
                if j == idx or o.get("rotated"):
                    continue
                if 0 <= (o["x0"] - l["x1"]) <= 14 and o["y0"] >= l["y0"] - 4 and o["y0"] <= l["y1"]:
                    if best is None or o["y0"] < best[0]:
                        best = (o["y0"], j)
            if best is not None:
                o = lines[best[1]]
                o["text"] = t + o["text"]
                o["x0"] = min(o["x0"], l["x0"])
                drop_idx.add(idx)
    return [l for idx, l in enumerate(lines) if idx not in drop_idx]


def detect_header_footer(pages_lines, sizes, body_size):
    """Mark running headers/footers/page numbers; never mark drop-caps or tall body elements."""
    n = len(pages_lines)
    cand = {}
    norm_count = Counter()
    for p, lines in enumerate(pages_lines):
        h = sizes[p][1]
        seen = set()
        for k, ln in enumerate(lines):
            if ln.get("rotated"):
                continue
            lh = ln["y1"] - ln["y0"]
            # Protect drop-caps / large single letters
            if len(ln["text"].strip()) == 1 and (lh > 1.6 * body_size or ln["size"] > 1.5 * body_size):
                continue
            if ln["y0"] < 0.07 * h or ln["y1"] > 0.93 * h:
                key = re.sub(r"\d+", "#", ln["text"].lower()).strip()
                key = re.sub(r"\s+", " ", key)
                cand[(p, k)] = key
                if key not in seen:
                    norm_count[key] += 1
                    seen.add(key)
    marked = {}
    thr = max(2, int(0.3 * n + 0.5))
    for (p, k), key in cand.items():
        ln = pages_lines[p][k]
        h = sizes[p][1]
        is_pnum = bool(re.fullmatch(r"(page\s*)?[#ivxlc]+(\s*(/|of)\s*#)?|[-–—]\s*#\s*[-–—]", key, re.I))
        if is_pnum or (n >= 2 and norm_count[key] >= thr and len(key) < 200):
            marked[(p, k)] = "header" if ln["y0"] < 0.5 * h else "footer"
    return marked


def detect_columns(lines, page_w, body_size):
    """Detect 1..3 true text columns using body-like lines only (prevents figure labels creating 4-6 cols)."""
    body = [
        l for l in lines
        if not l.get("rotated") and len(l["text"]) >= 16
        and (body_size * 0.72 <= (l["size"] or body_size) <= body_size * 1.35)
    ]
    if len(body) < 6:
        return []
    xmin = min(l["x0"] for l in body)
    xmax = max(l["x1"] for l in body)
    span = xmax - xmin
    if span < 0.4 * page_w:
        return []
    narrow = [l for l in body if (l["x1"] - l["x0"]) < 0.56 * span]
    if len(narrow) < max(6, 0.30 * len(body)):
        return []
    bins = int(span) + 1
    occ = [0] * bins
    for l in narrow:
        a = max(0, int(l["x0"] - xmin))
        b = min(bins - 1, int(l["x1"] - xmin))
        for x in range(a, b + 1):
            occ[x] += 1
    max_cross = max(1, int(0.08 * len(narrow)))
    gaps = []
    x = 0
    while x < bins:
        if occ[x] <= max_cross:
            s = x
            while x < bins and occ[x] <= max_cross:
                x += 1
            if s > 0.22 * span and x < 0.78 * span and (x - s) >= 6:
                gaps.append((x - s, (s + x) / 2 + xmin))
        else:
            x += 1
    # Sort widest gaps first, keep at most 2 gutters (<= 3 columns) separated by >= 25% span
    gaps.sort(key=lambda t: -t[0])
    chosen = []
    for _, g in gaps:
        if any(abs(g - prev) < 0.25 * span for prev in chosen):
            continue
        left_ls = [l for l in narrow if l["x1"] <= g]
        right_ls = [l for l in narrow if l["x0"] >= g]
        cross_ls = [l for l in narrow if l["x0"] < g < l["x1"]]
        if len(left_ls) >= 3 and len(right_ls) >= 3 and len(cross_ls) <= max_cross:
            ly0, ly1 = min(l["y0"] for l in left_ls), max(l["y1"] for l in left_ls)
            ry0, ry1 = min(l["y0"] for l in right_ls), max(l["y1"] for l in right_ls)
            if min(ly1, ry1) - max(ly0, ry0) > 18:
                chosen.append(g)
                if len(chosen) == 2:
                    break
    return sorted(chosen)


def order_page(lines, page_w, page_h, body_size):
    gutters = detect_columns(lines, page_w, body_size)
    rotated = [l for l in lines if l.get("rotated")]
    normal = [l for l in lines if not l.get("rotated")]
    normal.sort(key=lambda l: (l["y0"], l["x0"]))
    if not gutters:
        for l in normal:
            l["col"] = 0
        return normal + rotated, 1

    def col_of(l):
        for g in gutters:
            if l["x0"] < g - 2 and l["x1"] > g + 2:
                return -1
        c = 0
        for g in gutters:
            if (l["x0"] + l["x1"]) / 2 > g:
                c += 1
        return c

    out, region = [], []

    def flush():
        for c in range(len(gutters) + 1):
            part = sorted([l for l in region if l["col"] == c], key=lambda l: (l["y0"], l["x0"]))
            out.extend(part)
        region.clear()

    for l in normal:
        l["col"] = col_of(l)
        if l["col"] == -1:
            flush()
            out.append(l)
        else:
            region.append(l)
    flush()
    return out + rotated, len(gutters) + 1


def is_explicit_heading_line(l, body_size) -> bool:
    """Strict heading-line check: >=3 chars, excludes panel letters, banners, and author lines."""
    t = l["text"].strip()
    if len(t) < 3 or len(t) > 100 or l.get("rotated"):
        return False
    if AUTHOR_LINE_RE.search(t) or AXIS_TICK_RE.match(t) or t.lower().startswith("doi:"):
        return False
    low = re.sub(r"^[\d\.\sIVX]+", "", t.lower()).strip(" .:")
    if low in BANNER_WORDS or len(low) < 2:
        return False
    if low in KNOWN_HEADINGS and len(t) < 55:
        return True
    sz = l["size"] or body_size
    big = sz >= body_size * 1.15
    if NUM_HEADING_RE.match(t) and len(t.split()) <= 12 and (l["bold"] or big) and not t.endswith("."):
        return True
    if big and len(t.split()) <= 12 and not re.search(r"[\.,;]$", t) and not CAPTION_RE.match(t):
        return True
    if l["bold"] and sz >= body_size * 0.96 and len(t.split()) <= 10 and not re.search(r"[\.,;:]$", t) and not CAPTION_RE.match(t):
        return True
    return False


def build_blocks(ordered, page_w, body_size, stats):
    """Merge ordered lines into coherent paragraph blocks with strict caption termination."""
    blocks = []
    cur = None
    for l in ordered:
        t = l["text"]
        hl = is_explicit_heading_line(l, body_size)
        is_cap_start = bool(CAPTION_RE.match(t))
        start_new = cur is None
        if cur is not None:
            prev = cur["_last"]
            lh = max(prev["y1"] - prev["y0"], body_size, 1)
            vgap = l["y0"] - prev["y1"]
            same_col = l.get("col") == prev.get("col")
            sz_l = l["size"] or body_size
            sz_p = prev["size"] or body_size
            size_jump = abs(sz_l - sz_p) > max(1.0, 0.12 * body_size)
            col_w = max(cur["x1"] - cur["x0"], 1.0)
            indent = (l["x0"] - cur["x0"] > 1.1 * max(sz_l, 6)) and (l["x0"] - prev["x0"] > 0.7 * max(sz_l, 6))
            prev_end_sent = bool(re.search(r"[\.\?!:。？！：]$", prev["text"]))
            prev_short = (prev["x1"] < cur["x1"] - 0.16 * col_w) and prev_end_sent
            # Caption termination: stop absorbing body paragraphs once sentence ends & font/indent/gap shifts
            cap_end = False
            if cur["_caption_like"] and prev_end_sent:
                back_to_body = (abs(sz_l - body_size) <= 0.6 and abs(sz_l - cur["sizes"][0]) >= 0.4)
                if back_to_body or indent or vgap > 0.55 * lh or len(cur["text"]) > 1100:
                    cap_end = True
            same_big_title = (cur["_title_like"] and not size_jump and same_col and 0 <= vgap <= 0.9 * lh)
            if not same_big_title and (
                not same_col or vgap > 0.85 * lh or vgap < -0.5 * lh or size_jump
                or l.get("rotated") or prev.get("rotated") or is_cap_start or cap_end
                or cur["_heading_like"] or hl or indent or prev_short
                or l["src"] != prev["src"] or EQNUM_RE.search(prev["text"])
            ):
                start_new = True
        if start_new:
            if cur is not None:
                blocks.append(cur)
            sz0 = l["size"] or body_size
            cur = {
                "page": l["page"], "x0": l["x0"], "y0": l["y0"], "x1": l["x1"], "y1": l["y1"], "text": t,
                "sizes": [l["size"]], "bold": [l["bold"]], "col": l.get("col", 0), "lines": 1,
                "src": l["src"], "confs": [l["conf"]] if l["conf"] is not None else [],
                "rotated": bool(l.get("rotated")), "_last": l,
                "_heading_like": hl, "_caption_like": is_cap_start,
                "_title_like": (l["page"] == 1 and sz0 >= body_size * 1.35 and len(t) > 12),
            }
        else:
            cur["text"] = join_text(cur["text"], t, stats)
            cur["x0"] = min(cur["x0"], l["x0"]); cur["y0"] = min(cur["y0"], l["y0"])
            cur["x1"] = max(cur["x1"], l["x1"]); cur["y1"] = max(cur["y1"], l["y1"])
            cur["sizes"].append(l["size"]); cur["bold"].append(l["bold"]); cur["lines"] += 1
            if l["conf"] is not None:
                cur["confs"].append(l["conf"])
            cur["_last"] = l
    if cur is not None:
        blocks.append(cur)
    # Post-pass: merge short non-terminal single-line fragments back into previous same-column body block
    merged = []
    for b in blocks:
        if (merged and not b["rotated"] and not merged[-1]["rotated"]
                and b["page"] == merged[-1]["page"] and b["col"] == merged[-1]["col"]
                and not b["_heading_like"] and not b["_caption_like"] and not b["_title_like"]
                and not merged[-1]["_heading_like"] and not merged[-1]["_title_like"]
                and b["src"] == merged[-1]["src"]
                and b["lines"] == 1 and len(b["text"]) < 25
                and not re.search(r"[\.\?!。？！]$", merged[-1]["text"])):
            vgap = b["y0"] - merged[-1]["y1"]
            sz_prev = statistics.median([s for s in merged[-1]["sizes"] if s] or [body_size])
            sz_cur = statistics.median([s for s in b["sizes"] if s] or [body_size])
            if -0.6 * body_size <= vgap <= 1.3 * max(sz_prev, body_size) and abs(sz_cur - sz_prev) <= 1.2:
                prev = merged[-1]
                prev["text"] = join_text(prev["text"], b["text"], stats)
                prev["x0"] = min(prev["x0"], b["x0"]); prev["y0"] = min(prev["y0"], b["y0"])
                prev["x1"] = max(prev["x1"], b["x1"]); prev["y1"] = max(prev["y1"], b["y1"])
                prev["sizes"].extend(b["sizes"]); prev["bold"].extend(b["bold"]); prev["lines"] += b["lines"]
                prev["_last"] = b["_last"]
                continue
        merged.append(b)
    return merged


def in_any_rect(b, rects, pad=12.0):
    cx, cy = (b["x0"] + b["x1"]) / 2, (b["y0"] + b["y1"]) / 2
    for r in rects:
        if r[0] - pad <= cx <= r[2] + pad and r[1] - pad <= cy <= r[3] + pad:
            return True
    return False


def looks_equation(t: str) -> bool:
    """Strict equation check: requires equation number or real math operators, not genotype labels."""
    if len(t) > 260 or len(t) < 3:
        return False
    # Reject biological genotype / figure legend tokens without '='
    if "=" not in t and re.search(r"\^\{?[+\-–/]+\}?", t) and not EQNUM_RE.search(t):
        return False
    has_num = bool(EQNUM_RE.search(t))
    has_strong = any(c in STRONG_MATH_OPS for c in t)
    ratio = sum(1 for c in t if c in MATH_CHARS) / max(len(t), 1)
    if has_num and (has_strong or ratio > 0.12):
        return True
    if has_strong and ratio > 0.22 and len(t.split()) <= 25:
        return True
    return False


def classify(blocks, page_sizes, body_size, fig_rects_by_page):
    in_refs = False
    title_done = False
    abstract_seen = False
    # Pick best title candidate on page 1 (largest font, excluding journal banners/all-caps tags)
    best_title_idx = None
    best_title_score = 0.0
    for bi, b in enumerate(blocks):
        if b["page"] != 1 or b.get("type") or b["rotated"]:
            continue
        t = b["text"].strip()
        low = t.lower().strip(" .:")
        pw, ph = page_sizes[0]
        sz = statistics.median([s for s in b["sizes"] if s] or [body_size])
        if b["y0"] > 0.5 * ph or sz < body_size * 1.25 or len(t) < 12 or len(t) > 320:
            continue
        if low in BANNER_WORDS or (t.isupper() and len(t.split()) <= 4):
            continue
        if b["y0"] < 0.05 * ph and sz < body_size * 1.45 and len(t.split()) <= 5:
            continue
        score = sz * 10 + min(len(t), 120) * 0.05
        if score > best_title_score:
            best_title_score = score
            best_title_idx = bi

    # Merge adjacent multi-line title fragments into the primary title block (prevents residual heading lines)
    absorbed_title_idxs = set()
    if best_title_idx is not None:
        tb = blocks[best_title_idx]
        tsz = statistics.median([s for s in tb["sizes"] if s] or [body_size])
        # Check immediately preceding and following blocks on page 1
        for step in (-1, 1):
            k = best_title_idx + step
            while 0 <= k < len(blocks) and blocks[k]["page"] == 1:
                nb = blocks[k]
                if nb.get("type") or nb["rotated"]:
                    break
                nt = nb["text"].strip()
                nlow = nt.lower().strip(" .:")
                nsz = statistics.median([s for s in nb["sizes"] if s] or [body_size])
                vgap = (tb["y0"] - nb["y1"]) if step == -1 else (nb["y0"] - tb["y1"])
                if (abs(nsz - tsz) <= 0.8 and -4 <= vgap <= 1.5 * tsz
                        and nlow not in BANNER_WORDS and not AUTHOR_LINE_RE.search(nt)
                        and not CAPTION_RE.match(nt) and len(nt) < 200):
                    if step == -1:
                        tb["text"] = nt + " " + tb["text"]
                        tb["y0"] = min(tb["y0"], nb["y0"])
                    else:
                        tb["text"] = tb["text"] + " " + nt
                        tb["y1"] = max(tb["y1"], nb["y1"])
                    tb["x0"] = min(tb["x0"], nb["x0"]); tb["x1"] = max(tb["x1"], nb["x1"])
                    absorbed_title_idxs.add(k)
                    k += step
                else:
                    break

    # Pages that contain a Figure caption + y-bands above each caption (figure zone)
    fig_caption_pages = set()
    fig_y_bands = defaultdict(list)
    for b in blocks:
        ts = b["text"].strip()
        if CAPTION_RE.match(ts) and re.match(r"^\s*(Fig|FIG|Figure|FIGURE|图|Scheme|Chart|Extended Data Fig)", ts):
            fig_caption_pages.add(b["page"])
            # Region above the figure caption is the likely vector-figure canvas
            fig_y_bands[b["page"]].append((0.0, b["y0"]))

    # Detect reference pages even when "References" heading is missed (e.g. Nat Immunol bottom refs)
    n_pages_total = len(page_sizes)
    auto_ref_start_idx = None
    for bi, b in enumerate(blocks):
        if b["page"] < max(2, int(n_pages_total * 0.55)):
            continue
        t = b["text"].strip()
        # Check if this block starts a run of >=4 numbered bibliography-like blocks
        if re.match(r"^(?:\[1\]|1\.)(?:\s|$)", t):
            window = blocks[bi:min(len(blocks), bi + 16)]
            num_hits = sum(1 for x in window if re.match(r"^(?:\[\d{1,3}\]|\d{1,3}\.)(?:\s|$)", x["text"].strip()))
            year_hits = sum(1 for x in window if re.search(r"\b(?:19|20)\d{2}\b", x["text"]))
            if num_hits >= 3 and year_hits >= 3:
                auto_ref_start_idx = bi
                break

    for bi, b in enumerate(blocks):
        t = b["text"].strip()
        size = statistics.median([s for s in b["sizes"] if s] or [body_size])
        b["font_size"] = round(size, 2)
        pw, ph = page_sizes[b["page"] - 1]
        low = re.sub(r"^[\d\.\sIVX]+", "", t.lower()).strip(" .:")
        if b.get("type"):
            continue
        if bi in absorbed_title_idxs:
            b["type"] = "_absorbed"
            continue
        if bi == best_title_idx:
            b["type"] = "title"; title_done = True
            continue
        if auto_ref_start_idx is not None and bi == auto_ref_start_idx:
            in_refs = True
        if b["rotated"]:
            b["type"] = "figure_label" if (b["page"] in fig_caption_pages or in_any_rect(b, fig_rects_by_page.get(b["page"], []), pad=24)) else "margin_note"
            continue
        if CAPTION_RE.match(t):
            b["type"] = "caption"
            continue
        # Single/two-char panel letters (a, b, e, g, h, f) are always figure_label, never heading/paragraph
        if len(t) <= 2 and not in_refs and re.fullmatch(r"[A-Za-z0-9\+\-–%]+", t):
            b["type"] = "figure_label"
            continue
        # Isolate short text labels sitting inside figure bounding boxes or figure caption y-bands
        if not in_refs and len(t) <= 60 and b["lines"] <= 2 and in_any_rect(b, fig_rects_by_page.get(b["page"], []), pad=10):
            b["type"] = "figure_label"
            continue
        if low in BANNER_WORDS and b["page"] == 1:
            b["type"] = "header"
            continue
        in_fig_band = any(y0 <= b["y1"] <= y1 for (y0, y1) in fig_y_bands.get(b["page"], []))
        if not in_refs and b["page"] in fig_caption_pages and (
            AXIS_TICK_RE.match(t)
            or (size < body_size * 0.78 and len(t) <= 80 and not re.search(r"[\.\?!。？！]$", t))
            or (in_fig_band and len(t) <= 45 and b["lines"] <= 2 and not re.search(r"[\.\?!。？！]$", t))
            or (b["lines"] == 1 and size < body_size * 0.85 and len(t) <= 40 and not re.search(r"[\.。]$", t))
        ):
            b["type"] = "figure_label"
            continue
        if (b["_heading_like"] and b["lines"] <= 3 and 3 <= len(t) < 130
                and low not in BANNER_WORDS and not AUTHOR_LINE_RE.search(t)):
            b["type"] = "heading"
            if low in REF_HEADINGS:
                in_refs = True
            elif in_refs and (low in KNOWN_HEADINGS or NUM_HEADING_RE.match(t)):
                in_refs = False
            if low.startswith("abstract") or low == "摘要":
                abstract_seen = True
            continue
        if re.match(r"^\s*(abstract|摘\s*要)\s*[:：.\-—]?", t, re.I):
            b["type"] = "abstract"; abstract_seen = True
            continue
        # References take priority over footnote!
        if in_refs:
            b["type"] = "reference"
            continue
        if looks_equation(t):
            b["type"] = "equation"
            m = EQNUM_RE.search(t)
            b["eq_number"] = m.group(1) if m else None
            continue
        if size < body_size * 0.88 and b["y0"] > 0.72 * ph and (re.match(r"^[\d\*†‡§¶a-z]\s?\S", t) or b["y0"] > 0.84 * ph):
            b["type"] = "footnote"
            continue
        if b["page"] == 1 and title_done and not abstract_seen and bi < 25 and len(t) < 400 and not any(
                x.get("type") == "heading" for x in blocks[:bi]):
            b["type"] = "front_matter"
            continue
        if (abstract_seen and b["page"] <= 2 and bi > 0
                and blocks[bi - 1].get("type") in ("abstract", "heading")
                and blocks[bi - 1]["text"].lower().startswith("abstract")):
            b["type"] = "abstract"
            continue
        b["type"] = "paragraph"


def heading_level(text, size, size_ranks):
    m = re.match(r"^\s*((?:\d+\.)*\d+)\.?\s", text)
    if m:
        return min(m.group(1).count(".") + 1, 6)
    if re.match(r"^\s*[IVXLC]+\.\s", text):
        return 1
    if re.match(r"^\s*[A-H]\.\s", text):
        return 2
    for lvl, s in enumerate(size_ranks, start=1):
        if size >= s - 0.3:
            return min(lvl, 6)
    return min(len(size_ranks) + 1, 6)


def split_references(blocks):
    """Full-stream sequential numbered reference splitter (handles [N] and N. including hanging numbers)."""
    ref_blocks = [b for b in blocks if b["type"] == "reference"]
    if not ref_blocks:
        return [], 0
    # Build concatenated stream with character->(page, block_id) map
    parts, spans = [], []
    pos = 0
    for b in ref_blocks:
        t = b["text"].strip()
        if not t:
            continue
        if parts:
            parts.append(" ")
            pos += 1
        spans.append((pos, pos + len(t), b["page"], b["id"]))
        parts.append(t)
        pos += len(t)
    full = "".join(parts)
    if not full:
        return [], 0

    def loc_of(idx: int):
        for s0, s1, pg, bid in spans:
            if s0 <= idx < s1:
                return pg, bid
        return spans[-1][2], spans[-1][3]

    # Decide style: bracketed [1] vs dotted 1.
    br_hits = list(re.finditer(r"(?:^|\s)\[(\d{1,3})\]\s+", full))
    dot_hits = list(re.finditer(r"(?:^|(?<=[\s\.\)\]]))(\d{1,3})\.(?:\s+(?=[A-Za-z\u4e00-\u9fff])|\s*$)", full))
    candidates = []
    if len(br_hits) >= max(2, len(dot_hits) // 2):
        for m in br_hits:
            candidates.append((m.start(), int(m.group(1))))
    else:
        for m in dot_hits:
            candidates.append((m.start(), int(m.group(1))))

    # Walk candidates monotonically (allow small gap <=4 in case one marker was mangled)
    cuts = []
    expected = 1
    for start, num in candidates:
        if expected <= num <= expected + 4:
            cuts.append((start, num))
            expected = num + 1
    # Compute true max printed label directly from raw block text (never self-certify from parsed cuts)
    raw_nums = [num for _, num in candidates if 1 <= num <= 300]
    max_printed = max(raw_nums) if raw_nums else 0

    if not cuts:
        return [{"id": f"ref{i+1}", "label": None, "text": b["text"].strip(), "page": b["page"], "block": b["id"]}
                for i, b in enumerate(ref_blocks) if b["text"].strip()], 0

    entries = []
    for k, (st, num) in enumerate(cuts):
        en = cuts[k + 1][0] if k + 1 < len(cuts) else len(full)
        txt = full[st:en].strip()
        pg, bid = loc_of(st)
        entries.append({"id": f"ref{k+1}", "label": str(num), "text": txt, "page": pg, "block": bid})
    return entries, max_printed


# ----------------------------------------------------------------------------- tables

def clean_rows(rows):
    out, merged = [], []
    for ri, r in enumerate(rows):
        row = []
        for ci, c in enumerate(r):
            if c is None:
                merged.append([ri, ci])
                row.append("")
            else:
                row.append(re.sub(r"\s+", " ", norm_text(str(c))).strip())
        out.append(row)
    width = max(len(r) for r in out) if out else 0
    out = [r + [""] * (width - len(r)) for r in out]
    keep_cols = [j for j in range(width) if any(r[j] for r in out)]
    out = [[r[j] for j in keep_cols] for r in out if any(r[j] for j in keep_cols)]
    return out, merged


def rows_to_md(rows):
    if not rows:
        return ""
    esc = lambda s: s.replace("|", "\\|")
    md = ["| " + " | ".join(esc(c) for c in rows[0]) + " |", "|" + "---|" * len(rows[0])]
    for r in rows[1:]:
        md.append("| " + " | ".join(esc(c) for c in r) + " |")
    return "\n".join(md)


def inside(l, bbox, tol=2):
    return l["x0"] >= bbox[0] - tol and l["x1"] <= bbox[2] + tol and l["y0"] >= bbox[1] - tol and l["y1"] <= bbox[3] + tol


# ----------------------------------------------------------------------------- main parse

def parse(path, out_dir, ocr_mode="auto", lang="eng", max_pages=None, prefer="auto", render_flagged=True):
    t0 = time.time()
    stats = Counter()
    warnings = []
    os.makedirs(out_dir, exist_ok=True)
    try:
        be, errs = open_backend(path, prefer)
    except PermissionError as e:
        return {"fatal": "encrypted", "message": str(e)}, 2
    if be is None:
        return {"fatal": "no_backend", "message": errs}, 3
    if errs:
        warnings.append({"code": "backend_fallback", "detail": errs})
    n = be.page_count()
    if max_pages:
        n = min(n, max_pages)
        if n < be.page_count():
            warnings.append({"code": "truncated", "detail": f"only first {n} of {be.page_count()} pages parsed"})
    sizes = [be.page_size(i) for i in range(n)]
    pages_lines, page_q = [], []
    for i in range(n):
        try:
            lines = be.lines(i)
        except Exception as e:
            lines = []
            warnings.append({"code": "page_extract_error", "page": i + 1, "detail": str(e)})
        text = " ".join(l["text"] for l in lines)
        g = garble_counts(text)
        n_chars = len(text.replace(" ", ""))
        bad = g["replacement_char"] + g["pua_chars"] + g["cid_tokens"] * 3
        garbled = n_chars > 0 and bad / max(n_chars, 1) > 0.05
        q = {"page": i + 1, "backend": be.name, "chars": n_chars, **g, "garbled": garbled, "ocr": False}
        need_ocr = ocr_mode == "force" or (ocr_mode == "auto" and (n_chars < 25 or garbled))
        if need_ocr:
            o_lines, note = ocr_page(be, i, lang)
            q["ocr_note"] = note
            if o_lines:
                q["ocr"] = True
                q["ocr_mean_conf"] = round(statistics.mean([l["conf"] for l in o_lines if l["conf"] is not None] or [0]), 1)
                q["ocr_reason"] = "garbled text layer" if (garbled and n_chars >= 25) else ("no text layer" if n_chars < 25 else "forced")
                lines = o_lines
            elif n_chars < 25:
                warnings.append({"code": "unreadable_page", "page": i + 1, "detail": note})
        pages_lines.append(lines)
        page_q.append(q)

    body_size = estimate_body_font_size(pages_lines, sizes)
    pages_lines = [merge_drop_caps(ls, body_size) for ls in pages_lines]
    hf = detect_header_footer(pages_lines, sizes, body_size)

    blocks, tables, figures = [], [], []
    fig_rects_by_page = defaultdict(list)
    for i in range(n):
        pw, ph = sizes[i]
        lines = pages_lines[i]
        hf_lines = [(k, l) for k, l in enumerate(lines) if (i, k) in hf]
        body = [l for k, l in enumerate(lines) if (i, k) not in hf]
        page_tables = []
        if not page_q[i]["ocr"]:
            raw_tabs, tab_err = be.tables(i, body)
            if tab_err:
                warnings.append({"code": "table_backend_crash" if "crash" in tab_err else "table_error", "page": i + 1, "detail": tab_err})
            for t in raw_tabs:
                rows, merged = clean_rows(t["rows"])
                if len(rows) < 2 or len(rows[0]) < 2:
                    continue
                page_tables.append({"bbox": [round(v, 1) for v in t["bbox"]], "rows": rows, "merged_cells": merged, "method": t["method"]})
        table_lines = []
        for t in page_tables:
            inner = [l for l in body if inside(l, t["bbox"])]
            table_lines.extend(inner)
        body = [l for l in body if not any(l is x for x in table_lines)]
        ordered, ncols = order_page(body, pw, ph, body_size)
        page_q[i]["columns"] = ncols
        pblocks = build_blocks(ordered, pw, body_size, stats)
        for t in page_tables:
            tb = {"page": i + 1, "x0": t["bbox"][0], "y0": t["bbox"][1], "x1": t["bbox"][2], "y1": t["bbox"][3],
                  "text": "", "sizes": [body_size], "bold": [False], "col": -1, "lines": 0, "src": "text", "confs": [],
                  "rotated": False, "_heading_like": False, "_title_like": False, "type": "table", "_table": t}
            pos = len(pblocks)
            tcx = (t["bbox"][0] + t["bbox"][2]) / 2
            for k, b in enumerate(pblocks):
                same_area = b["x0"] <= tcx <= b["x1"] or b["col"] == -1 or ncols == 1
                if b["y0"] > t["bbox"][1] and same_area:
                    pos = k
                    break
            pblocks.insert(pos, tb)
        for k, l in hf_lines:
            pblocks.append({"page": i + 1, "x0": l["x0"], "y0": l["y0"], "x1": l["x1"], "y1": l["y1"], "text": l["text"],
                            "sizes": [l["size"]], "bold": [l["bold"]], "col": -1, "lines": 1, "src": l["src"], "confs": [],
                            "rotated": False, "_heading_like": False, "_title_like": False, "type": hf[(i, k)]})
        for r in (be.images(i) if not page_q[i]["ocr"] else []):
            fig_rects_by_page[i + 1].append(r)
            figures.append({"page": i + 1, "bbox": [round(v, 1) for v in r]})
        blocks.extend(pblocks)

    classify(blocks, sizes, body_size, fig_rects_by_page)
    head_sizes = sorted({round(statistics.median([s for s in b["sizes"] if s] or [body_size]), 1)
                         for b in blocks if b.get("type") == "heading"}, reverse=True)
    per_page = Counter()
    section_stack = []
    out_blocks = []
    tcount = 0
    for b in blocks:
        if b.get("type") == "_absorbed":
            continue
        per_page[b["page"]] += 1
        bid = f"p{b['page']}-b{per_page[b['page']]}"
        b["id"] = bid
        typ = b["type"]
        rec = {"id": bid, "page": b["page"], "type": typ,
               "bbox": [round(b["x0"], 1), round(b["y0"], 1), round(b["x1"], 1), round(b["y1"], 1)],
               "column": b["col"], "font_size": b.get("font_size", round(body_size, 2)),
               "text": b["text"], "source": b["src"]}
        if b["confs"]:
            rec["ocr_conf"] = round(sum(b["confs"]) / len(b["confs"]), 1)
        if typ == "heading":
            lvl = heading_level(b["text"], b.get("font_size", body_size), head_sizes)
            rec["level"] = lvl
            while section_stack and section_stack[-1][0] >= lvl:
                section_stack.pop()
            section_stack.append((lvl, b["text"], bid))
        if typ == "equation":
            rec["eq_number"] = b.get("eq_number")
        if typ == "table":
            tcount += 1
            t = b["_table"]
            tid = f"T{tcount}"
            rec["table_id"] = tid
            rec["text"] = rows_to_md(t["rows"])
            tables.append({"id": tid, "block": bid, "page": b["page"], "bbox": t["bbox"],
                           "n_rows": len(t["rows"]), "n_cols": len(t["rows"][0]), "rows": t["rows"],
                           "merged_cells": t["merged_cells"], "method": t["method"],
                           "caption": None, "caption_block": None, "continued_from": None})
        rec["section"] = " > ".join(s[1] for s in section_stack) if section_stack else None
        out_blocks.append(rec)
        b["_rec"] = rec

    caps = [r for r in out_blocks if r["type"] == "caption"]
    for t in tables:
        best = None
        for c in caps:
            if c["page"] != t["page"] or not re.match(r"^\s*(Table|TABLE|Tab\.|表|Supplementary Table|Extended Data Table)", c["text"]):
                continue
            d = min(abs(c["bbox"][3] - t["bbox"][1]), abs(c["bbox"][1] - t["bbox"][3]))
            if best is None or d < best[0]:
                best = (d, c)
        if best and best[0] < 120:
            t["caption"], t["caption_block"] = best[1]["text"], best[1]["id"]
    for k in range(1, len(tables)):
        a, b2 = tables[k - 1], tables[k]
        if b2["page"] == a["page"] + 1 and b2["caption"] is None and b2["n_cols"] == a["n_cols"] and b2["bbox"][1] < 0.3 * sizes[b2["page"] - 1][1]:
            b2["continued_from"] = a["id"]
    for f_i, f in enumerate(figures, 1):
        f["id"] = f"F{f_i}"
        best = None
        for c in caps:
            if c["page"] != f["page"] or not re.match(r"^\s*(Fig|FIG|Figure|FIGURE|图|Scheme|Chart|Extended Data Fig)", c["text"]):
                continue
            d = min(abs(c["bbox"][1] - f["bbox"][3]), abs(f["bbox"][1] - c["bbox"][3]))
            if best is None or d < best[0]:
                best = (d, c)
        f["caption"] = best[1]["text"] if best and best[0] < 160 else None
        f["caption_block"] = best[1]["id"] if best and best[0] < 160 else None

    cap_index = []
    for c in caps:
        m = CAPTION_RE.match(c["text"])
        cap_index.append({"label": f"{m.group(1)} {m.group(2)}" if m else c["text"][:20], "block": c["id"], "page": c["page"], "text": c["text"]})
    table_caps = [c for c in cap_index if re.match(r"(Table|TABLE|Tab|表|Supplementary Table|Extended Data Table)", c["label"])]
    linked = {t["caption_block"] for t in tables if t["caption_block"]}
    for c in table_caps:
        if c["block"] not in linked:
            warnings.append({"code": "table_structure_missing", "page": c["page"], "detail":
                             f"caption '{c['label']}' found ({c['block']}) but no ruled table structure detected"})
            # Only attach degraded rows_text when caption looks like a real table title (not narrative methods)
            # and is followed by >=2 short/numeric table-like lines.
            cap_blk = next((b for b in out_blocks if b["id"] == c["block"]), None)
            rows_text = []
            if cap_blk and len(c["text"]) < 320:
                cy1 = cap_blk["bbox"][3]
                cand_rows = []
                for nb in out_blocks:
                    if nb["page"] == c["page"] and nb["id"] != c["block"] and nb["type"] not in ("header", "footer", "heading"):
                        if cy1 - 5 <= nb["bbox"][1] <= cy1 + 220 and len(nb["text"]) < 140:
                            cand_rows.append(nb["text"])
                            if len(cand_rows) >= 12:
                                break
                if len(cand_rows) >= 2 and sum(1 for r in cand_rows if re.search(r"\d", r)) >= 1:
                    rows_text = cand_rows
            tcount += 1
            tables.append({
                "id": f"T{tcount}", "block": c["block"], "page": c["page"],
                "bbox": cap_blk["bbox"] if cap_blk else None,
                "structure": "degraded", "n_rows": len(rows_text), "n_cols": 0,
                "rows": [], "rows_text": rows_text, "merged_cells": [],
                "method": "caption_fallback_degraded",
                "caption": c["text"], "caption_block": c["block"], "continued_from": None,
            })

    equations = [{"id": r["id"], "number": r.get("eq_number"), "page": r["page"], "text": r["text"]}
                 for r in out_blocks if r["type"] == "equation"]
    refs, max_ref_num = split_references(out_blocks)
    sections = [{"id": r["id"], "level": r["level"], "title": r["text"], "page": r["page"]} for r in out_blocks if r["type"] == "heading"]
    title = next((r["text"] for r in out_blocks if r["type"] == "title"), None)

    # Deduplicate figure count by caption when figure captions exist
    fig_caps = [c for c in cap_index if re.match(r"(Fig|FIG|Figure|FIGURE|图|Scheme|Chart|Extended Data Fig)", c["label"])]
    if fig_caps and len(figures) > len(fig_caps) * 2:
        figures = [{"id": f"F{k}", "page": c["page"], "caption": c["text"], "caption_block": c["block"],
                    "bbox": next((b["bbox"] for b in out_blocks if b["id"] == c["block"]), None)}
                   for k, c in enumerate(fig_caps, 1)]

    # Runtime structural sanity checks (prevents silent structural failures)
    has_ref_heading = any(re.sub(r"^[\d\.\sIVX]+", "", s["title"].lower()).strip(" .:") in REF_HEADINGS for s in sections)
    if (has_ref_heading and len(refs) == 0) or (max_ref_num >= 5 and len(refs) < max_ref_num * 0.85):
        warnings.append({"code": "references_truncated",
                         "detail": f"parsed {len(refs)} references but max printed label is {max_ref_num}"})
    short_heads = [s for s in sections if len(s["title"].strip()) <= 2]
    if sections and len(short_heads) / len(sections) > 0.2:
        warnings.append({"code": "noisy_headings",
                         "detail": f"{len(short_heads)}/{len(sections)} headings are <=2 chars"})
    paras = [b for b in out_blocks if b["type"] == "paragraph"]
    if len(paras) >= 10:
        short_frags = [b for b in paras if len(b["text"]) < 25 and not re.search(r"[\.\?!。？！]$", b["text"])]
        frag_ratio = len(short_frags) / len(paras)
        med_len = int(statistics.median([len(b["text"]) for b in paras]))
        if frag_ratio > 0.15 or med_len < 30:
            warnings.append({"code": "fragmented_paragraphs",
                             "detail": f"{len(short_frags)}/{len(paras)} ({frag_ratio:.1%}) short non-terminal paragraphs; median={med_len} chars"})

    by_page_paras = defaultdict(list)
    for r in out_blocks:
        if r["type"] == "paragraph":
            by_page_paras[r["page"]].append(r)
    for p in range(1, n):
        prev_ps, next_ps = by_page_paras.get(p), by_page_paras.get(p + 1)
        if not prev_ps or not next_ps:
            continue
        last_p, first_p = prev_ps[-1], next_ps[0]
        lt, ft = last_p["text"].rstrip(), first_p["text"].lstrip()
        if lt and ft and not re.search(r"[\.\?!。？！:：;；]$", lt):
            if ft[0].islower() or is_cjk(ft[0]):
                last_p["continues_to"] = first_p["id"]
                first_p["continued_from"] = last_p["id"]
                stats["cross_page_continuations"] += 1

    total_g = Counter()
    for q in page_q:
        for k in ("replacement_char", "pua_chars", "cid_tokens"):
            total_g[k] += q[k]
    if total_g["pua_chars"] or total_g["replacement_char"] or total_g["cid_tokens"]:
        warnings.append({"code": "unmapped_glyphs", "detail": dict(total_g)})
    if not any(q["chars"] for q in page_q) and not any(q["ocr"] for q in page_q):
        warnings.append({"code": "no_text", "detail": "no text layer and OCR unavailable or failed"})

    flagged_pages = sorted({
        q["page"] for q in page_q if q["garbled"] or q["ocr"]
    } | {
        w["page"] for w in warnings if "page" in w and w["code"] in ("unreadable_page", "table_structure_missing", "table_backend_crash")
    })
    rendered_flagged = []
    if flagged_pages and render_flagged:
        fdir = os.path.join(out_dir, "flagged_pages")
        os.makedirs(fdir, exist_ok=True)
        for fp in flagged_pages[:12]:
            png = os.path.join(fdir, f"page_{fp}.png")
            try:
                if isinstance(be, FitzBackend):
                    be.render_png(fp - 1, 150, png)
                    rendered_flagged.append({"page": fp, "path": os.path.relpath(png, out_dir).replace("\\", "/")})
                elif which("pdftoppm"):
                    subprocess.run(["pdftoppm", "-r", "150", "-f", str(fp), "-l", str(fp), "-png",
                                    "-singlefile", path, os.path.join(fdir, f"page_{fp}")], check=True, timeout=60)
                    rendered_flagged.append({"page": fp, "path": f"flagged_pages/page_{fp}.png"})
            except Exception as e:
                warnings.append({"code": "flag_render_failed", "page": fp, "detail": str(e)})

    meta = {"source_pdf": os.path.abspath(path), "pages": n, "total_pages": be.page_count(), "backend": be.name,
            "parser": f"weekly-skill/pdfparse.py {VERSION}", "body_font_size": round(body_size, 2),
            "encrypted_but_opened": bool(getattr(be, "encrypted", False)), "title_guess": title,
            "ocr_pages": [q["page"] for q in page_q if q["ocr"]], "flagged_pages": rendered_flagged,
            "elapsed_s": round(time.time() - t0, 2), "stats": dict(stats)}
    doc = {"meta": meta, "sections": sections, "blocks": out_blocks, "tables": tables, "figures": figures,
           "captions": cap_index, "equations": equations, "references": refs,
           "quality": {"pages": page_q, "warnings": warnings}}
    be.close()
    write_outputs(doc, out_dir)
    return doc, 0 if any(b["text"] for b in out_blocks) else 4


def write_outputs(doc, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "doc.json"), "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    counts = dict(Counter(b["type"] for b in doc["blocks"]))
    if "reference" in counts or doc["references"]:
        counts["reference_blocks"] = counts.get("reference", 0)
        counts["reference"] = len(doc["references"])
    with open(os.path.join(out_dir, "quality.json"), "w", encoding="utf-8") as f:
        json.dump({"meta": doc["meta"], **doc["quality"], "counts": counts}, f, ensure_ascii=False, indent=1)
    md = [f"<!-- source: {os.path.basename(doc['meta']['source_pdf'])} | pages: {doc['meta']['pages']} | "
          f"backend: {doc['meta']['backend']} | anchors [pN-bM] = page N, block M (see doc.json) -->", ""]
    cur_page = 0
    refs_emitted = False
    degraded_by_cap = {t["caption_block"]: t for t in doc["tables"] if t.get("structure") == "degraded" and t.get("caption_block")}
    for b in doc["blocks"]:
        if b["page"] != cur_page:
            cur_page = b["page"]
            md.append(f"\n<!-- ===== page {cur_page} ===== -->\n")
        a = f" [{b['id']}]"
        t, typ = b["text"], b["type"]
        flag = " ⟨OCR⟩" if b.get("source") == "ocr" else ""
        if typ in ("header", "footer", "margin_note", "figure_label"):
            md.append(f"<!-- {typ}: {t} [{b['id']}] -->")
        elif typ == "title":
            md.append(f"# {t}{a}{flag}")
        elif typ == "heading":
            md.append("#" * min(b.get("level", 1) + 1, 6) + f" {t}{a}{flag}")
        elif typ == "table":
            md.append(f"**[{b.get('table_id')}]**{a}\n\n{t}\n")
        elif typ == "caption":
            if len(t) > 180:
                md.append(f"> **[Caption]** {t}{a}{flag}")
            else:
                md.append(f"*{t}*{a}{flag}")
            if b["id"] in degraded_by_cap:
                dt = degraded_by_cap[b["id"]]
                if dt.get("rows_text"):
                    md.append(f"\n> **[{dt['id']} degraded table — no ruled structure; see flagged_pages/page_{dt['page']}.png]**")
                    for ln in dt["rows_text"]:
                        md.append(f"> {ln}")
        elif typ == "equation":
            md.append(f"$$ {t} $${a}{flag}")
        elif typ == "footnote":
            md.append(f"> [footnote] {t}{a}{flag}")
        elif typ == "reference":
            if not refs_emitted and doc["references"]:
                refs_emitted = True
                for r in doc["references"]:
                    md.append(f"- {r['text']} [{r['block']}]")
                md.append("")
            elif not doc["references"]:
                md.append(f"- {t}{a}{flag}")
            continue
        else:
            md.append(f"{t}{a}{flag}")
        md.append("")
    with open(os.path.join(out_dir, "doc.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(md))
    tdir = os.path.join(out_dir, "tables")
    structured_tables = [t for t in doc["tables"] if t.get("rows")]
    if structured_tables or any(t.get("structure") == "degraded" for t in doc["tables"]):
        os.makedirs(tdir, exist_ok=True)
    for t in doc["tables"]:
        if t.get("rows"):
            with open(os.path.join(tdir, f"{t['id']}.csv"), "w", encoding="utf-8", newline="") as f:
                csv.writer(f).writerows(t["rows"])
            with open(os.path.join(tdir, f"{t['id']}.md"), "w", encoding="utf-8") as f:
                f.write(f"<!-- {t['id']} page {t['page']} bbox {t['bbox']} caption: {t['caption']} -->\n\n{rows_to_md(t['rows'])}\n")
        elif t.get("structure") == "degraded":
            with open(os.path.join(tdir, f"{t['id']}_degraded.md"), "w", encoding="utf-8") as f:
                f.write(f"<!-- {t['id']} DEGRADED page {t['page']} caption: {t['caption']} -->\n\n")
                f.write("\n".join(t.get("rows_text", [])) + "\n")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pdf", nargs="?")
    ap.add_argument("--out", default="parsed")
    ap.add_argument("--ocr", default="auto", choices=["auto", "off", "force"])
    ap.add_argument("--lang", default="eng", help="tesseract language(s), e.g. eng+chi_sim")
    ap.add_argument("--max-pages", type=int, default=None)
    ap.add_argument("--backend", default="auto", choices=["auto", "fitz", "pdfplumber", "pdftotext"])
    ap.add_argument("--no-render-flagged", action="store_true")
    ap.add_argument("--probe", action="store_true")
    ap.add_argument("--_table-worker", nargs=2, metavar=("PDF", "PAGE"), help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    if a._table_worker:
        _table_worker(a._table_worker[0], int(a._table_worker[1]))
        return 0
    if a.probe or not a.pdf:
        print(json.dumps(probe(), ensure_ascii=False, indent=1))
        return 0
    if not os.path.exists(a.pdf):
        print(json.dumps({"fatal": "not_found", "path": a.pdf}))
        return 2
    doc, code = parse(a.pdf, a.out, a.ocr, a.lang, a.max_pages, a.backend, render_flagged=not a.no_render_flagged)
    if "fatal" in doc:
        os.makedirs(a.out, exist_ok=True)
        with open(os.path.join(a.out, "quality.json"), "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, indent=1)
        print(json.dumps(doc, ensure_ascii=False))
        return code
    summary = {"out": os.path.abspath(a.out), "pages": doc["meta"]["pages"], "backend": doc["meta"]["backend"],
               "body_font_size": doc["meta"]["body_font_size"], "title_guess": doc["meta"]["title_guess"],
               "columns_per_page": [q.get("columns") for q in doc["quality"]["pages"]],
               "ocr_pages": doc["meta"]["ocr_pages"], "blocks": len(doc["blocks"]),
               "counts": dict(Counter(b["type"] for b in doc["blocks"])), "tables": len(doc["tables"]),
               "equations": len(doc["equations"]), "references": len(doc["references"]),
               "warnings": [w["code"] for w in doc["quality"]["warnings"]], "elapsed_s": doc["meta"]["elapsed_s"]}
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    return code


if __name__ == "__main__":
    sys.exit(main())
