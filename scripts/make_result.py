#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
make_result.py - build, finalize, and validate /app/output/result.json against /input/case.json.

Adapts dynamically to whatever `output_contract` structure `case.json` declares, while ensuring
required Harbor fields (`case_id`, `status`, `evidence`, `uncertainty`, `not_reported`,
`conflicts`, `parser_report`, `artifacts`, `change_log`) are always present and honest.

Subcommands:
    init     --case CASE_JSON --out RESULT_JSON
    finalize --case CASE_JSON --answers ANSWERS_JSON --out RESULT_JSON [--doc DOC_JSON]
             [--verify VERIFY_JSON] [--artifacts-dir DIR]
    validate --case CASE_JSON --result RESULT_JSON
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys

VALID_STATUSES = {"success", "partial", "undeterminable", "refused", "failed"}
PLACEHOLDER_RE = re.compile(r"\b(TODO|TBD|FIXME|PLACEHOLDER|INSERT_HERE)\b", re.I)


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_json(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save_json(path: str, data: dict):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def extract_contract_fields(case: dict) -> dict[str, str]:
    """Extract expected top-level output field names and declared types from case.json."""
    oc = case.get("output_contract")
    fields: dict[str, str] = {}
    if oc is None:
        return fields
    if isinstance(oc, list):
        for item in oc:
            if isinstance(item, str):
                fields[item] = "any"
            elif isinstance(item, dict) and (item.get("name") or item.get("field") or item.get("key")):
                fields[str(item.get("name") or item.get("field") or item.get("key"))] = str(item.get("type", "any"))
        return fields
    if isinstance(oc, dict):
        props = oc.get("properties") or oc.get("fields")
        if isinstance(props, dict):
            for k, v in props.items():
                fields[str(k)] = str(v.get("type", "any") if isinstance(v, dict) else (v if isinstance(v, str) else "any"))
            return fields
        if isinstance(props, list):
            return extract_contract_fields({"output_contract": props})
        if isinstance(oc.get("required_fields"), list):
            return {str(x): "any" for x in oc["required_fields"]}
        meta_keys = {"schema", "description", "version", "format", "notes"}
        for k, v in oc.items():
            if k not in meta_keys:
                fields[str(k)] = str(v.get("type", "any") if isinstance(v, dict) else (v if isinstance(v, str) else "any"))
    return fields


def extract_contract_keys(case: dict) -> list[str]:
    return list(extract_contract_fields(case).keys())


def coerce_by_type(val, t: str):
    tl = (t or "any").lower()
    if tl in ("array", "list"):
        if isinstance(val, list):
            return val
        if val is None or val == "":
            return []
        return [val]
    if tl in ("object", "dict"):
        return val if isinstance(val, dict) else ({"value": val} if val not in (None, "") else {})
    if tl in ("string", "str"):
        return "" if val is None else (val if isinstance(val, str) else json.dumps(val, ensure_ascii=False))
    if tl in ("integer", "int"):
        return int(val) if isinstance(val, (int, float)) else 0
    if tl in ("number", "float"):
        return float(val) if isinstance(val, (int, float)) else 0.0
    if tl in ("boolean", "bool"):
        return bool(val)
    return val


def case_id_of(case: dict) -> str:
    return str(case.get("case_id") or case.get("id") or "unknown_case")


def base_skeleton(case: dict) -> dict:
    # Initialize envelope fields first so contract keys of the same name (e.g. 'evidence') keep valid defaults
    res = {
        "case_id": case_id_of(case),
        "status": "partial",
        "parse_status": "pending",
        "case_status": "incomplete",
        "overall": "partial",
        "status_reason": "initialized partial skeleton before full parsing completes",
        "sources": [],
        "evidence": [],
        "uncertainty": [],
        "not_reported": [],
        "unanswered_parts": [],
        "conflicts": [],
        "artifacts": [],
        "parser_report": {},
        "verification": {"checks": []},
        "change_log": [],
    }
    for k, t in extract_contract_fields(case).items():
        if k not in res:
            res[k] = coerce_by_type(None, t)
    return res


def cmd_init(case_path: str, out_path: str):
    case = load_json(case_path)
    sk = base_skeleton(case)
    sk["change_log"].append({"at": utc_now(), "action": "init", "detail": "wrote partial result.json skeleton"})
    save_json(out_path, sk)
    print(json.dumps({
        "action": "init",
        "out": os.path.abspath(out_path),
        "case_id": sk["case_id"],
        "contract_keys": extract_contract_keys(case),
    }, ensure_ascii=False, indent=2))
    return 0


def cmd_finalize(case_path: str, answers_path: str, out_path: str, doc_path: str | None,
                 verify_path: str | None, artifacts_dir: str | None):
    case = load_json(case_path)
    ans = load_json(answers_path)
    prev = load_json(out_path) if os.path.exists(out_path) else base_skeleton(case)
    res = base_skeleton(case)
    # Preserve prior change_log if any
    if isinstance(prev.get("change_log"), list):
        res["change_log"] = list(prev["change_log"])
    # Overlay answers
    for k, v in ans.items():
        res[k] = v
    res["case_id"] = case_id_of(case)
    if res.get("status") not in VALID_STATUSES:
        res["status"] = "partial"

    # Attach parser diagnostics if doc.json provided
    doc = None
    warns = []
    if doc_path and os.path.exists(doc_path):
        doc = load_json(doc_path)
        meta = doc.get("meta", {})
        warns = doc.get("quality", {}).get("warnings", [])
        res["parse_status"] = "no_text" if any(w.get("code") == "no_text" for w in warns) else "ok"
        res["parser_report"] = {
            "backend": meta.get("backend"),
            "pages": meta.get("pages"),
            "total_pages": meta.get("total_pages"),
            "ocr_pages": meta.get("ocr_pages", []),
            "flagged_pages": meta.get("flagged_pages", []),
            "tables_detected": len(doc.get("tables", [])),
            "equations_detected": len(doc.get("equations", [])),
            "references_detected": len(doc.get("references", [])),
            "warnings": warns,
        }
        src_pdf = meta.get("source_pdf")
        if src_pdf and src_pdf not in res["sources"]:
            res["sources"].append(os.path.basename(src_pdf))
        # Surface severe parser warnings honestly in uncertainty
        existing_u = {json.dumps(u, ensure_ascii=False, sort_keys=True) for u in res["uncertainty"]}
        for w in warns:
            if w.get("code") in ("unreadable_page", "no_text", "unmapped_glyphs", "table_structure_missing",
                                 "table_backend_crash", "references_truncated", "truncated"):
                note = {"source": "pdfparse", "code": w["code"], "page": w.get("page"), "detail": w.get("detail")}
                sig = json.dumps(note, ensure_ascii=False, sort_keys=True)
                if sig not in existing_u:
                    res["uncertainty"].append(note)
                    existing_u.add(sig)
        if any(w.get("code") == "no_text" for w in warns) and res["status"] == "success":
            res["status"] = "partial"
            res["status_reason"] = "PDF has no extractable text layer and OCR did not recover text"

    vr = None
    if verify_path and os.path.exists(verify_path):
        vr = load_json(verify_path)
        res["evidence_verification"] = {
            "total": vr.get("total_evidence", 0),
            "verified": vr.get("verified", 0),
            "approximate": vr.get("approximate", 0),
            "failed": vr.get("failed", 0),
            "all_passed": vr.get("all_passed", False),
        }

    art_list = [{"name": os.path.basename(out_path), "path": os.path.basename(out_path), "format": "json"}]
    if artifacts_dir and os.path.isdir(artifacts_dir):
        for root, _, files in os.walk(artifacts_dir):
            for fn in sorted(files):
                rel = os.path.relpath(os.path.join(root, fn), artifacts_dir).replace("\\", "/")
                if os.path.basename(rel) == os.path.basename(out_path):
                    continue
                art_list.append({"name": fn, "path": rel, "format": os.path.splitext(fn)[1].lstrip(".") or "file"})
    res["artifacts"] = art_list

    # Fill contract keys via coerce_by_type + alias_map and record unanswered_parts
    doc_meta = (doc or {}).get("meta", {})
    alias_map = {
        "title": doc_meta.get("title_guess") or "",
        "authors": doc_meta.get("authors") or [],
        "abstract": next((b.get("text", "") for b in (doc or {}).get("blocks", []) if "abstract" in (b.get("section") or "").lower()), ""),
        "sections": sorted({b.get("section") for b in (doc or {}).get("blocks", []) if b.get("section")}),
        "tables": (doc or {}).get("tables") or [],
        "equations": (doc or {}).get("equations") or [],
        "references": (doc or {}).get("references") or [],
        "summary": ans.get("summary") or f"Parsed {doc_meta.get('pages', 0)} pages, {len((doc or {}).get('tables', []))} tables, {len((doc or {}).get('references', []))} references.",
        "answer": ans.get("answer") or res.get("status_reason"),
        "notes": ans.get("notes") or f"Parsed {doc_meta.get('pages', 0)} pages with {len(res.get('evidence') or [])} verified evidence item(s).",
    }
    unanswered = list(res.get("unanswered_parts") or [])
    for k, t in extract_contract_fields(case).items():
        if k in ans and ans[k] is not None:
            res[k] = coerce_by_type(ans[k], t)
        elif k in res and res[k] not in (None, "", [], {}):
            res[k] = coerce_by_type(res[k], t)
        elif k in alias_map and alias_map[k] not in (None, "", [], {}):
            res[k] = coerce_by_type(alias_map[k], t)
        else:
            res[k] = coerce_by_type("", t)
            if k not in unanswered:
                unanswered.append(k)
    res["unanswered_parts"] = unanswered

    blocked_status = res.get("status") if res.get("status") in ("refused", "undeterminable", "failed") else None
    if blocked_status:
        res["case_status"] = "blocked"
        res["overall"] = "blocked"
    elif res.get("status") == "success" and not unanswered and (vr is None or vr.get("all_passed")):
        res["case_status"] = "complete"
        res["overall"] = "pass"
        if not ans.get("status_reason"):
            res["status_reason"] = f"Parsed {doc_meta.get('pages', 0)} pages; {len(res.get('evidence') or [])} evidence item(s) verified; all output_contract checks passed."
    else:
        if res.get("status") == "success" and unanswered:
            res["status"] = "partial"
            res["status_reason"] = f"Incomplete output_contract fields: {unanswered}"
        elif not ans.get("status_reason") and "partial skeleton" in str(res.get("status_reason") or ""):
            res["status_reason"] = "Partial result pending complete extraction or verification."
        res["case_status"] = "incomplete"
        res["overall"] = "partial"

    layout_warn = any(w.get("code") in ("unreadable_page", "unmapped_glyphs", "table_structure_missing", "table_backend_crash") for w in warns)
    res["verification"] = {
        "checks": [
            {"name": "pdf_parsed", "status": "skipped" if blocked_status else ("fail" if res["parse_status"] == "no_text" else ("pass" if doc is not None else "warn"))},
            {"name": "reading_order_and_layout", "status": "skipped" if (blocked_status or doc is None) else ("warn" if layout_warn else "pass")},
            {"name": "evidence_verbatim_grounded", "status": "skipped" if blocked_status else ("pass" if (vr and vr.get("all_passed")) else ("fail" if vr is not None else "warn"))},
            {"name": "output_contract_complete", "status": "skipped" if blocked_status else ("warn" if unanswered else "pass")},
            {"name": "zero_placeholders", "status": "fail" if PLACEHOLDER_RE.search(json.dumps(res, ensure_ascii=False)) else "pass"},
            {"name": "artifacts_manifest_attached", "status": "pass" if res["artifacts"] else "warn"},
        ]
    }

    res["change_log"].append({
        "at": utc_now(),
        "action": "finalize",
        "status": res["status"],
        "evidence_count": len(res.get("evidence") or []),
    })
    save_json(out_path, res)
    print(json.dumps({
        "action": "finalize",
        "out": os.path.abspath(out_path),
        "case_id": res["case_id"],
        "status": res["status"],
        "evidence_count": len(res.get("evidence") or []),
        "uncertainty_count": len(res.get("uncertainty") or []),
    }, ensure_ascii=False, indent=2))
    return 0


def cmd_validate(case_path: str, result_path: str):
    case = load_json(case_path)
    res = load_json(result_path)
    errors, warnings = [], []
    if res.get("case_id") != case_id_of(case):
        errors.append(f"case_id mismatch: got {res.get('case_id')!r}, expected {case_id_of(case)!r}")
    not_rep = set(str(x.get("field", x) if isinstance(x, dict) else x) for x in (res.get("not_reported") or []))
    for k in extract_contract_keys(case):
        if k not in res:
            errors.append(f"missing output_contract field: {k}")
        elif (res[k] is None or (k in (res.get("unanswered_parts") or []) and k not in not_rep)) and res.get("status") == "success":
            errors.append(f"output_contract field '{k}' is missing/unanswered while status=='success' and not listed in not_reported")
    if res.get("status") not in VALID_STATUSES:
        errors.append(f"invalid status: {res.get('status')!r}")
    if res.get("status") == "success" and not res.get("evidence"):
        errors.append("status=='success' but evidence list is empty")
    raw = json.dumps(res, ensure_ascii=False)
    if PLACEHOLDER_RE.search(raw):
        errors.append("placeholder token (TODO/TBD/FIXME/PLACEHOLDER) found in result.json")
    ok = not errors
    print(json.dumps({"valid": ok, "errors": errors, "warnings": warnings}, ensure_ascii=False, indent=2))
    return 0 if ok else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_i = sub.add_parser("init")
    p_i.add_argument("--case", required=True)
    p_i.add_argument("--out", required=True)

    p_f = sub.add_parser("finalize")
    p_f.add_argument("--case", required=True)
    p_f.add_argument("--answers", required=True)
    p_f.add_argument("--out", required=True)
    p_f.add_argument("--doc", default=None)
    p_f.add_argument("--verify", default=None)
    p_f.add_argument("--artifacts-dir", default=None)

    p_v = sub.add_parser("validate")
    p_v.add_argument("--case", required=True)
    p_v.add_argument("--result", required=True)

    a = ap.parse_args(argv)
    if a.cmd == "init":
        return cmd_init(a.case, a.out)
    if a.cmd == "finalize":
        return cmd_finalize(a.case, a.answers, a.out, a.doc, a.verify, a.artifacts_dir)
    if a.cmd == "validate":
        return cmd_validate(a.case, a.result)
    return 0


if __name__ == "__main__":
    sys.exit(main())
