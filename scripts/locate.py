#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
locate.py - evidence search, anchor inspection, and anti-hallucination quote verifier.

Reads `doc.json` produced by `pdfparse.py`. Deterministic: zero LLM calls.

Subcommands:
    search   DOC_JSON --q QUERY [--regex] [--type TYPE] [--page N] [--limit 15]
    get      DOC_JSON BLOCK_ID [BLOCK_ID ...] [--window 1]
    sections DOC_JSON
    verify   DOC_JSON ANSWERS_JSON [--strict]
"""
from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import sys


def load_json(path: str):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def norm(s: str) -> str:
    s = (s or "").lower()
    s = re.sub(r"[\u00ad\u200b]", "", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def extract_numbers(s: str) -> list[str]:
    return re.findall(r"(?<![A-Za-z])[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?%?", s or "")


def cmd_sections(doc: dict):
    out = []
    blocks = doc.get("blocks", [])
    idx_by_id = {b["id"]: i for i, b in enumerate(blocks)}
    secs = doc.get("sections", [])
    for si, s in enumerate(secs):
        start = idx_by_id.get(s["id"], 0)
        end = idx_by_id.get(secs[si + 1]["id"], len(blocks)) - 1 if si + 1 < len(secs) else len(blocks) - 1
        end = max(start, end)
        out.append({
            "id": s["id"],
            "level": s["level"],
            "title": s["title"],
            "page_start": s["page"],
            "page_end": blocks[end]["page"] if blocks else s["page"],
            "block_range": [s["id"], blocks[end]["id"]] if blocks else [s["id"], s["id"]],
            "n_blocks": end - start + 1,
        })
    print(json.dumps({
        "title_guess": doc.get("meta", {}).get("title_guess"),
        "pages": doc.get("meta", {}).get("pages"),
        "sections": out,
        "tables": [{"id": t["id"], "page": t["page"], "block": t["block"], "caption": t.get("caption")} for t in doc.get("tables", [])],
        "equations": [{"id": e["id"], "number": e.get("number"), "page": e["page"]} for e in doc.get("equations", [])],
        "captions": len(doc.get("captions", [])),
        "references": len(doc.get("references", [])),
    }, ensure_ascii=False, indent=2))
    return 0


def cmd_search(doc: dict, q: str, is_regex: bool, btype: str | None, page: int | None, limit: int):
    hits = []
    pat = re.compile(q, re.I) if is_regex else None
    qn = norm(q)
    for b in doc.get("blocks", []):
        if btype and b.get("type") != btype:
            continue
        if page and b.get("page") != page:
            continue
        txt = b.get("text", "")
        matched = bool(pat.search(txt)) if pat else (qn in norm(txt))
        if matched:
            hits.append({
                "id": b["id"],
                "page": b["page"],
                "type": b["type"],
                "section": b.get("section"),
                "bbox": b.get("bbox"),
                "source": b.get("source"),
                "snippet": txt[:400],
            })
            if len(hits) >= limit:
                break
    # Also search table captions / cells if not restricted to another type
    if (not btype or btype == "table") and len(hits) < limit:
        seen = {h["id"] for h in hits}
        for t in doc.get("tables", []):
            if page and t.get("page") != page:
                continue
            if t["block"] in seen:
                continue
            blob = (t.get("caption") or "") + " " + " ".join(" ".join(r) for r in t.get("rows", []))
            matched = bool(pat.search(blob)) if pat else (qn in norm(blob))
            if matched:
                hits.append({
                    "id": t["block"],
                    "table_id": t["id"],
                    "page": t["page"],
                    "type": "table",
                    "bbox": t.get("bbox"),
                    "caption": t.get("caption"),
                    "snippet": blob[:400],
                })
                if len(hits) >= limit:
                    break
    print(json.dumps({"query": q, "count": len(hits), "hits": hits}, ensure_ascii=False, indent=2))
    return 0


def cmd_get(doc: dict, ids: list[str], window: int):
    blocks = doc.get("blocks", [])
    idx = {b["id"]: i for i, b in enumerate(blocks)}
    out = []
    for bid in ids:
        if bid not in idx:
            out.append({"id": bid, "found": False})
            continue
        i = idx[bid]
        lo, hi = max(0, i - window), min(len(blocks), i + window + 1)
        out.append({
            "id": bid,
            "found": True,
            "block": blocks[i],
            "context": [{"id": b["id"], "page": b["page"], "type": b["type"], "text": b["text"]} for b in blocks[lo:hi] if b["id"] != bid],
        })
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def collect_evidence_items(obj) -> list[dict]:
    """Extract evidence dicts from either a top-level list, answers['evidence'], or nested dicts."""
    items = []
    if isinstance(obj, list):
        for x in obj:
            items.extend(collect_evidence_items(x))
    elif isinstance(obj, dict):
        if "evidence" in obj and isinstance(obj["evidence"], list):
            for e in obj["evidence"]:
                if isinstance(e, dict):
                    items.append(e)
        elif any(k in obj for k in ("block", "block_id", "anchor")) and any(k in obj for k in ("quote", "page", "field", "claim")):
            items.append(obj)
        else:
            for k, v in obj.items():
                if k != "evidence" and isinstance(v, (dict, list)):
                    items.extend(collect_evidence_items(v))
    return items


STOPWORDS = {
    "the", "and", "for", "that", "this", "with", "from", "were", "have", "been",
    "into", "than", "also", "such", "their", "these", "those", "which", "when",
}


def content_words(s: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]{4,}|[\u4e00-\u9fff]{2,}", norm(s)) if w not in STOPWORDS}


def best_window_ratio(qn: str, tn: str) -> float:
    """True SequenceMatcher.ratio() on the best matching window of tn (never quick_ratio)."""
    if not qn or not tn:
        return 0.0
    if qn in tn:
        return 1.0
    lq = len(qn)
    if len(tn) <= lq * 1.4:
        return difflib.SequenceMatcher(None, qn, tn).ratio()
    step = max(1, lq // 4)
    win = int(lq * 1.25)
    best = 0.0
    for start in range(0, max(1, len(tn) - lq + 1), step):
        seg = tn[start:start + win]
        r = difflib.SequenceMatcher(None, qn, seg).ratio()
        if r > best:
            best = r
    return best


def cmd_verify(doc: dict, answers_path: str, strict: bool):
    data = load_json(answers_path)
    items = collect_evidence_items(data)
    blocks = doc.get("blocks", [])
    by_id = {b["id"]: b for b in blocks}
    tables_by_id = {t["id"]: t for t in doc.get("tables", [])}
    results = []
    n_verified = 0
    for idx_e, ev in enumerate(items):
        bid = ev.get("block") or ev.get("block_id") or ev.get("anchor")
        page = ev.get("page")
        quote = ev.get("quote") or ev.get("excerpt") or ""
        field = ev.get("field") or ev.get("claim") or f"item_{idx_e}"
        rec = {"field": field, "block": bid, "page": page, "status": "verified", "issues": []}
        target_text = None
        actual_page = None
        if bid and bid in by_id:
            b = by_id[bid]
            target_text = b.get("text", "")
            if b.get("continues_to") and b["continues_to"] in by_id:
                target_text += " " + by_id[b["continues_to"]].get("text", "")
            actual_page = b.get("page")
        elif bid and bid in tables_by_id:
            t = tables_by_id[bid]
            target_text = (t.get("caption") or "") + " " + " ".join(" ".join(r) for r in t.get("rows", []))
            actual_page = t.get("page")
        else:
            rec["status"] = "missing_block"
            rec["issues"].append(f"anchor '{bid}' not found in doc.json")

        if actual_page is not None and page is not None:
            try:
                if int(page) != int(actual_page):
                    rec["status"] = "page_mismatch"
                    rec["issues"].append(f"claimed page {page} != actual block page {actual_page}")
            except Exception:
                rec["status"] = "page_mismatch"
                rec["issues"].append(f"non-integer page '{page}'")

        if quote and target_text is not None and rec["status"] == "verified":
            qn, tn = norm(quote), norm(target_text)
            q_nums = extract_numbers(quote)
            t_num_set = set(extract_numbers(target_text))
            missing_nums = [num for num in q_nums if num not in t_num_set]
            # Word-boundary verbatim check: prevent trimming prefix/suffix of a word or number (e.g. '5 mg' inside '15 mg')
            wb_ok = bool(qn) and (
                re.search(rf"(?<![A-Za-z0-9.]){re.escape(qn)}(?![A-Za-z0-9.])", tn) is not None
                if (qn[0].isalnum() and qn[-1].isalnum())
                else qn in tn
            )
            if missing_nums:
                rec["status"] = "quote_mismatch"
                rec["issues"].append(f"numbers not found as standalone tokens in block: {missing_nums}")
            elif not wb_ok:
                if qn in tn:
                    rec["status"] = "quote_mismatch"
                    rec["issues"].append("quote trims word or numeric boundary (e.g. '5 mg' inside '15 mg')")
                else:
                    ratio = best_window_ratio(qn, tn)
                qw = content_words(quote)
                tw = content_words(target_text)
                missing_words = sorted(qw - tw)
                # Strict: any altered content word or edit ratio < 0.96 fails verification
                if ratio >= 0.96 and not missing_words:
                    rec["status"] = "approximate"
                    rec["issues"].append(f"minor punctuation/spacing diff (ratio={ratio:.3f}); quote is not verbatim")
                else:
                    rec["status"] = "quote_mismatch"
                    rec["issues"].append(f"quote not found verbatim in {bid} (ratio={ratio:.3f})")
                    if missing_words:
                        rec["issues"].append(f"altered/missing terms: {missing_words[:8]}")
                    best = max(
                        ((best_window_ratio(qn, norm(b["text"])), b["id"], b["page"])
                         for b in blocks if b.get("text") and len(b["text"]) >= len(qn) // 2),
                        default=(0.0, None, None),
                    )
                    if best[1] and best[0] > 0.65:
                        rec["suggested_block"] = {"id": best[1], "page": best[2], "ratio": round(best[0], 3)}
            elif qn in tn:
                pass

        if rec["status"] == "verified":
            n_verified += 1
        results.append(rec)

    report = {
        "total_evidence": len(items),
        "verified": n_verified,
        "approximate": sum(1 for r in results if r["status"] == "approximate"),
        "failed": sum(1 for r in results if r["status"] not in ("verified", "approximate")),
        "all_passed": len(items) > 0 and n_verified == len(items),
        "details": results,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if strict and not report["all_passed"]:
        return 1
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_sec = sub.add_parser("sections", help="list document section tree and asset counts")
    p_sec.add_argument("doc")

    p_s = sub.add_parser("search", help="search blocks and tables by keyword or regex")
    p_s.add_argument("doc")
    p_s.add_argument("--q", required=True)
    p_s.add_argument("--regex", action="store_true")
    p_s.add_argument("--type", dest="btype", default=None)
    p_s.add_argument("--page", type=int, default=None)
    p_s.add_argument("--limit", type=int, default=15)

    p_g = sub.add_parser("get", help="fetch block(s) by anchor ID with context")
    p_g.add_argument("doc")
    p_g.add_argument("ids", nargs="+")
    p_g.add_argument("--window", type=int, default=1)

    p_v = sub.add_parser("verify", help="verify evidence anchors, pages, quotes, and numbers")
    p_v.add_argument("doc")
    p_v.add_argument("answers")
    p_v.add_argument("--strict", action="store_true")

    a = ap.parse_args(argv)
    if not os.path.exists(a.doc):
        print(json.dumps({"error": f"doc.json not found: {a.doc}"}))
        return 2
    doc = load_json(a.doc)
    if a.cmd == "sections":
        return cmd_sections(doc)
    if a.cmd == "search":
        return cmd_search(doc, a.q, a.regex, a.btype, a.page, a.limit)
    if a.cmd == "get":
        return cmd_get(doc, a.ids, a.window)
    if a.cmd == "verify":
        return cmd_verify(doc, a.answers, a.strict)
    return 0


if __name__ == "__main__":
    sys.exit(main())
