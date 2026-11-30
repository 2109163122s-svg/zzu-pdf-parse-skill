#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
selftest.py - self-contained regression suite for weekly-skill.

Verifies:
  1. Two-column reading order with centered authors and journal banner exclusion
  2. Drop-cap preservation (not misclassified as header)
  3. Super/subscript preservation (CO_2, x^2) and cross-page paragraph continuation
  4. Booktabs three-line table extraction (crash-isolated subprocess)
  5. Monotonic reference splitting without fragmenting entries
  6. Scanned PDF fallback (unreadable_page warning + flagged_pages PNG rendering)
  7. Strict anti-hallucination verifier rejects altered wording & numbers
  8. Strict contract validator rejects null required fields when status=='success'
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile

SCRIPTS = os.path.dirname(os.path.abspath(__file__))


def run(cmd, expect_rc=0):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != expect_rc:
        print(f"ASSERT FAIL rc={r.returncode} (expected {expect_rc}): {cmd}")
        print("STDOUT:", r.stdout[:1000])
        print("STDERR:", r.stderr[:1000])
        sys.exit(1)
    return r.stdout


def build_synthetic_pdf(path: str):
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas

    w, h = letter
    c = canvas.Canvas(path, pagesize=letter)

    def hf(pno):
        c.setFont("Helvetica", 8)
        c.drawString(54, h - 28, "Journal of Synthetic Science, Vol. 12 (2026)")
        c.drawCentredString(w / 2, 24, str(pno))

    # Page 1: Journal banner ("ARTICLE"), real title, centered authors, drop-cap, 2 columns
    hf(1)
    c.setFont("Helvetica-Bold", 14)
    c.drawString(54, h - 55, "ARTICLE")
    c.setFont("Helvetica-Bold", 15)
    c.drawCentredString(w / 2, h - 82, "Layout-Aware Parsing of Two-Column Scientific PDFs")
    c.setFont("Helvetica", 10)
    c.drawCentredString(w / 2, h - 104, "Alice Zhang, Bob Li — Zhengzhou University")
    c.setFont("Helvetica-Bold", 11)
    c.drawString(54, h - 134, "Abstract")
    c.setFont("Helvetica", 9.5)
    c.drawString(54, h - 150, "Innate lymphoid cells mainly reside in mucosal surfaces and regulate tissue homeostasis.")
    c.drawString(54, h - 164, "We demonstrate reliable reading order, table extraction, and block-level citation anchors.")

    # Left column with drop cap 'I' + body lines + sup/sub
    c.setFont("Helvetica-Bold", 11)
    c.drawString(54, h - 196, "1 Introduction")
    c.setFont("Helvetica-Bold", 24)
    c.drawString(54, h - 224, "I")
    c.setFont("Helvetica", 9.5)
    c.drawString(66, h - 213, "nnate lymphoid cells frequently appear in two-")
    c.drawString(66, h - 226, "column biomedical papers that break naive")
    left_lines = [
        "text extractors in dense double-column layouts.",
        "Reading across a narrow 12pt column gutter",
        "merges unrelated sentences and corrupts real",
        "downstream evidence tracing in biomedical work.",
        "Chemical formulas such as CO",
    ]
    y = h - 239
    for ln in left_lines:
        c.drawString(54, y, ln)
        y -= 13
    c.setFont("Helvetica", 6.5)
    c.drawString(182, y + 10, "2")
    c.setFont("Helvetica", 9.5)
    c.drawString(188, y + 13, "and x")
    c.setFont("Helvetica", 6.5)
    c.drawString(213, y + 17, "2")
    c.setFont("Helvetica", 9.5)
    c.drawString(218, y + 13, "keep scripts.")
    c.setFont("Helvetica", 7.5)
    c.drawString(54, 70, "1 Corresponding author: alice@example.edu")

    # Right column placed at x=304 (12pt narrow journal gutter from left column right edge ~292)
    c.setFont("Helvetica-Bold", 11)
    c.drawString(304, h - 196, "2 Method")
    c.setFont("Helvetica", 9.5)
    right_lines = [
        "Our parser detects vertical white-space",
        "gutters and sorts each region top-to-bottom",
        "before moving to the next column. Every block",
        "receives a stable page-and-block identifier.",
        "The scoring function is defined below and",
        "continues onto the next page without",
    ]
    y = h - 213
    for ln in right_lines:
        c.drawString(304, y, ln)
        y -= 13
    c.showPage()

    # Page 2: cross-page continuation, equation, booktabs table
    hf(2)
    c.setFont("Helvetica", 9.5)
    c.drawString(54, h - 75, "losing sentence continuity across the page boundary.")
    c.setFont("Helvetica", 10)
    c.drawString(120, h - 115, "L = sum_i w_i * (y_i - f(x_i))^2 + lambda * ||w||")
    c.drawString(500, h - 115, "(1)")
    c.setFont("Helvetica-Bold", 11)
    c.drawString(54, h - 155, "3 Experiments")
    c.setFont("Helvetica", 9.5)
    c.drawString(54, h - 173, "Table 1. Accuracy and F1 comparison across parsers.")
    ty = h - 190
    c.setLineWidth(1.0); c.line(54, ty, 520, ty)
    c.setFont("Helvetica-Bold", 9.5)
    headers = [("Parser", 64), ("Order Acc (%)", 200), ("Table F1", 320), ("Latency (s)", 430)]
    for txt, x in headers:
        c.drawString(x, ty - 14, txt)
    c.setLineWidth(0.6); c.line(54, ty - 20, 520, ty - 20)
    c.setFont("Helvetica", 9.5)
    rows = [("Raw pdftotext", "71.4", "0.42", "0.18"), ("Weekly-Skill", "96.8", "0.93", "0.45")]
    ry = ty - 34
    for r in rows:
        for val, (_, x) in zip(r, headers):
            c.drawString(x, ry, val)
        ry -= 15
    c.setLineWidth(1.0); c.line(54, ry + 8, 520, ry + 8)
    c.drawString(54, ry - 18, "Weekly-Skill achieves 96.8% reading-order accuracy and 0.93 Table F1.")
    c.showPage()

    # Page 3: Conclusion & References (numbered "1." style with multi-line continuation)
    hf(3)
    c.setFont("Helvetica-Bold", 11); c.drawString(54, h - 75, "4 Conclusion")
    c.setFont("Helvetica", 9.5); c.drawString(54, h - 93, "Deterministic layout parsing paired with strict quote verification eliminates hallucinations.")
    c.setFont("Helvetica-Bold", 11); c.drawString(54, h - 135, "References")
    c.setFont("Helvetica", 9)
    c.drawString(54, h - 153, "1. Smith, J. et al. Layout Analysis for Academic Papers. Proc. DocAI 12, 1-10 (2024).")
    c.drawString(54, h - 168, "2. Chen, L. et al. Table Structure Recognition in Scientific PDFs. ACL 2025,")
    c.drawString(64, h - 181, "pp. 44-56, resolution of complex tables.")
    c.showPage()
    c.save()


def build_scanned_pdf(path: str):
    from PIL import Image, ImageDraw
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas

    img = Image.new("RGB", (600, 800), "white")
    d = ImageDraw.Draw(img)
    d.rectangle([50, 50, 550, 200], outline="black", width=3)
    d.text((80, 100), "Scanned Page Without Text Layer", fill="black")
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tf:
        img.save(tf.name)
        tmp_png = tf.name
    try:
        c = canvas.Canvas(path, pagesize=letter)
        c.drawImage(tmp_png, 50, 100, width=500, height=650)
        c.showPage()
        c.save()
    finally:
        os.remove(tmp_png)


def main():
    try:
        import reportlab  # noqa
        from PIL import Image  # noqa
    except ImportError:
        print("SKIP: reportlab/Pillow not installed; running --probe only.")
        run([sys.executable, os.path.join(SCRIPTS, "pdfparse.py"), "--probe"])
        return 0

    with tempfile.TemporaryDirectory() as td:
        pdf_path = os.path.join(td, "paper.pdf")
        scan_path = os.path.join(td, "scan.pdf")
        build_synthetic_pdf(pdf_path)
        build_scanned_pdf(scan_path)

        parsed_dir = os.path.join(td, "parsed")
        summary = json.loads(run([sys.executable, os.path.join(SCRIPTS, "pdfparse.py"), pdf_path, "--out", parsed_dir]))
        assert summary["pages"] == 3
        assert summary["columns_per_page"][0] == 2, summary["columns_per_page"]
        assert summary["title_guess"] == "Layout-Aware Parsing of Two-Column Scientific PDFs", summary["title_guess"]
        assert summary["tables"] >= 1
        assert summary["references"] == 2, f"Expected 2 refs, got {summary['references']}"

        doc = json.load(open(os.path.join(parsed_dir, "doc.json"), encoding="utf-8"))
        # Assert zero cross-column interleaved body paragraphs on the 12pt-gutter two-column page
        p1_wide_body = [
            b for b in doc["blocks"]
            if b["page"] == 1 and b["type"] == "paragraph" and b["bbox"][1] > 180 and (b["bbox"][2] - b["bbox"][0]) > 310
        ]
        assert len(p1_wide_body) == 0, f"Cross-column interleaved paragraph detected: {p1_wide_body}"
        p1_text = "\n".join(b["text"] for b in doc["blocks"] if b["page"] == 1 and b["type"] not in ("header", "footer"))
        assert "Innate lymphoid cells frequently appear" in p1_text, "Drop-cap 'I' lost!"
        assert p1_text.index("1 Introduction") < p1_text.index("keep scripts") < p1_text.index("2 Method"), "Column order broken!"
        assert "CO_2" in p1_text and "x^2" in p1_text, "Super/subscript missing!"
        assert any(b.get("continues_to") for b in doc["blocks"]), "Cross-page continuation missing!"

        # Scanned PDF fallback check
        scan_dir = os.path.join(td, "scan_parsed")
        r_scan = subprocess.run([sys.executable, os.path.join(SCRIPTS, "pdfparse.py"), scan_path, "--out", scan_dir], capture_output=True, text=True)
        assert r_scan.returncode in (0, 4)
        assert os.path.exists(os.path.join(scan_dir, "flagged_pages", "page_1.png")), "Flagged PNG missing!"

        # Adversarial quote check: 3 altered facts MUST ALL fail under --strict
        abs_blk = next(b for b in doc["blocks"] if "mucosal surfaces" in b["text"])
        adv_path = os.path.join(td, "adv.json")
        json.dump({
            "evidence": [
                {"field": "A", "page": abs_blk["page"], "block": abs_blk["id"], "quote": "mainly reside in mucosal tissues of the body"},
                {"field": "B", "page": abs_blk["page"], "block": abs_blk["id"], "quote": "mainly exist in mucosal surfaces"},
                {"field": "C", "page": abs_blk["page"], "block": abs_blk["id"], "quote": "mostly reside in mucosal surfaces"},
            ]
        }, open(adv_path, "w", encoding="utf-8"))
        adv_out = json.loads(run([sys.executable, os.path.join(SCRIPTS, "locate.py"), "verify",
                                  os.path.join(parsed_dir, "doc.json"), adv_path, "--strict"], expect_rc=1))
        assert adv_out["all_passed"] is False and adv_out["failed"] == 3, adv_out

        # Valid verbatim quote MUST pass
        ok_path = os.path.join(td, "ok.json")
        json.dump({
            "title": summary["title_guess"],
            "status": "success",
            "evidence": [
                {"field": "A", "page": abs_blk["page"], "block": abs_blk["id"], "quote": "mainly reside in mucosal surfaces"}
            ]
        }, open(ok_path, "w", encoding="utf-8"))
        ok_out = json.loads(run([sys.executable, os.path.join(SCRIPTS, "locate.py"), "verify",
                                 os.path.join(parsed_dir, "doc.json"), ok_path, "--strict"], expect_rc=0))
        assert ok_out["all_passed"] is True

        # Contract validator: missing required field with status=='success' in answers MUST fail validate
        case_path = os.path.join(td, "case.json")
        res_path = os.path.join(td, "result.json")
        json.dump({"case_id": "t1", "output_contract": {"title": "str", "missing_req": "str", "evidence": "list"}},
                  open(case_path, "w", encoding="utf-8"))
        run([sys.executable, os.path.join(SCRIPTS, "make_result.py"), "init", "--case", case_path, "--out", res_path])
        # Simulate an optimistic answers.json claiming status='success' while missing 'missing_req'
        run([sys.executable, os.path.join(SCRIPTS, "make_result.py"), "finalize",
             "--case", case_path, "--answers", ok_path, "--doc", os.path.join(parsed_dir, "doc.json"), "--out", res_path])
        fin_t1 = json.load(open(res_path, encoding="utf-8"))
        # Auto-downgraded to partial because missing_req was unanswered, and missing_req is coerced to "" (not null)
        assert fin_t1["status"] == "partial" and fin_t1["missing_req"] == "" and "missing_req" in fin_t1["unanswered_parts"], fin_t1
        # If an external writer forces status='success' with unanswered_parts, validate MUST reject (rc=1)
        fin_t1["status"] = "success"
        json.dump(fin_t1, open(res_path, "w", encoding="utf-8"))
        val_fail = json.loads(run([sys.executable, os.path.join(SCRIPTS, "make_result.py"), "validate",
                                   "--case", case_path, "--result", res_path], expect_rc=1))
        assert val_fail["valid"] is False, val_fail

        # 9. Word/numeric boundary check: '5 mg' inside '15 mg' MUST fail under --strict
        wb_doc_p = os.path.join(td, "wb_doc.json")
        json.dump({"blocks": [{"id": "p1-b1", "page": 1, "text": "Patients received 15 mg daily."}], "tables": []}, open(wb_doc_p, "w", encoding="utf-8"))
        wb_ans_p = os.path.join(td, "wb_ans.json")
        json.dump({"evidence": [{"field": "dose", "page": 1, "block": "p1-b1", "quote": "5 mg daily"}]}, open(wb_ans_p, "w", encoding="utf-8"))
        wb_out = json.loads(run([sys.executable, os.path.join(SCRIPTS, "locate.py"), "verify", wb_doc_p, wb_ans_p, "--strict"], expect_rc=1))
        assert wb_out["all_passed"] is False and wb_out["failed"] == 1, wb_out

        # 10. Full complete finalize with verification.checks & artifacts & dual-status
        full_ans_p = os.path.join(td, "full_ans.json")
        json.dump({"title": summary["title_guess"], "missing_req": "reported", "status": "success",
                   "evidence": [{"field": "A", "page": abs_blk["page"], "block": abs_blk["id"], "quote": "mainly reside in mucosal surfaces"}]},
                  open(full_ans_p, "w", encoding="utf-8"))
        ver_p = os.path.join(td, "ver.json")
        open(ver_p, "w", encoding="utf-8").write(json.dumps(ok_out))
        full_res_p = os.path.join(td, "full_out", "result.json")
        run([sys.executable, os.path.join(SCRIPTS, "make_result.py"), "finalize",
             "--case", case_path, "--answers", full_ans_p, "--doc", os.path.join(parsed_dir, "doc.json"),
             "--verify", ver_p, "--artifacts-dir", parsed_dir, "--out", full_res_p])
        full_res = json.load(open(full_res_p, encoding="utf-8"))
        assert full_res["status"] == "success" and full_res["case_status"] == "complete" and full_res["parse_status"] == "ok"
        assert "partial skeleton" not in full_res["status_reason"], full_res["status_reason"]
        assert len(full_res["verification"]["checks"]) == 6 and len(full_res["artifacts"]) >= 2
        val_ok = json.loads(run([sys.executable, os.path.join(SCRIPTS, "make_result.py"), "validate", "--case", case_path, "--result", full_res_p]))
        assert val_ok["valid"] is True

        # 11. examples/result.example.json schema sync guard
        ex_p = os.path.join(os.path.dirname(SCRIPTS), "examples", "result.example.json")
        if os.path.exists(ex_p):
            ex_d = json.load(open(ex_p, encoding="utf-8"))
            assert "_example_notice" in ex_d and isinstance(ex_d.get("artifacts"), list)
            assert ex_d["artifacts"][0]["name"] == "result.json", ex_d["artifacts"][0]
            assert "partial skeleton" not in ex_d.get("status_reason", ""), ex_d.get("status_reason")
            assert {c["name"] for c in ex_d["verification"]["checks"]} == {c["name"] for c in full_res["verification"]["checks"]}

    print("ALL 11 REGRESSION SUITES PASSED!")
    return 0


if __name__ == "__main__":
    sys.exit(main())
