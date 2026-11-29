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


def extract_contract_keys(case: dict) -> list[str]:
    """Extract expected top-level output field names from case.json's output_contract."""
    oc = case.get("output_contract")
    if oc is None:
        return []
    if isinstance(oc, list):
        keys = []
        for item in oc:
            if isinstance(item, str):
                keys.append(item)
            elif isinstance(item, dict) and (item.get("name") or item.get("field") or item.get("key")):
                keys.append(str(item.get("name") or item.get("field") or item.get("key")))
        return keys
    if isinstance(oc, dict):
        if isinstance(oc.get("properties"), dict):
            return list(oc["properties"].keys())
        if isinstance(oc.get("required_fields"), list):
            return [str(x) for x in oc["required_fields"]]
        if isinstance(oc.get("fields"), list):
            return extract_contract_keys({"output_contract": oc["fields"]})
        if isinstance(oc.get("fields"), dict):
            return list(oc["fields"].keys())
        # Plain dict mapping field_name -> description/type/default
        meta_keys = {"schema", "description", "version", "format", "notes"}
        return [k for k in oc.keys() if k not in meta_keys]
    return []


def case_id_of(case: dict) -> str:
    return str(case.get("case_id") or case.get("id") or "unknown_case")


def base_skeleton(case: dict) -> dict:
    # Initialize envelope fields first so contract keys of the same name (e.g. 'evidence') keep valid defaults
    res = {
        "case_id": case_id_of(case),
        "status": "partial",
        "status_reason": "initialized partial skeleton before full parsing completes",
        "sources": [],
        "evidence": [],
        "uncertainty": [],
        "not_reported": [],
        "conflicts": [],
        "artifacts": {},
        "parser_report": {},
        "change_log": [],
    }
    for k in extract_contract_keys(case):
        res.setdefault(k, None)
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
    if doc_path and os.path.exists(doc_path):
        doc = load_json(doc_path)
        meta = doc.get("meta", {})
        warns = doc.get("quality", {}).get("warnings", [])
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

    if verify_path and os.path.exists(verify_path):
        vr = load_json(verify_path)
        res["evidence_verification"] = {
            "total": vr.get("total_evidence", 0),
            "verified": vr.get("verified", 0),
            "approximate": vr.get("approximate", 0),
            "failed": vr.get("failed", 0),
            "all_passed": vr.get("all_passed", False),
        }

    if artifacts_dir and os.path.isdir(artifacts_dir):
        found = {}
        for root, _, files in os.walk(artifacts_dir):
            for fn in sorted(files):
                rel = os.path.relpath(os.path.join(root, fn), artifacts_dir).replace("\\", "/")
                found[fn if "/" not in rel else rel] = rel
        res["artifacts"] = {**res.get("artifacts", {}), **found}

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
        elif res[k] is None and res.get("status") == "success" and k not in not_rep:
            errors.append(f"output_contract field '{k}' is null while status=='success' and not listed in not_reported")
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
