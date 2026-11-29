# 数据契约说明（doc.json & result.json）

## 1. `pdfparse.py` 产物：`doc.json`

```json
{
  "meta": {
    "source_pdf": "/input/paper.pdf",
    "pages": 10,
    "total_pages": 10,
    "backend": "fitz",
    "body_font_size": 9.8,
    "title_guess": "...",
    "ocr_pages": [],
    "flagged_pages": [{"page": 4, "path": "flagged_pages/page_4.png"}],
    "elapsed_s": 1.12,
    "stats": {"dehyphenated": 42, "cross_page_continuations": 3}
  },
  "sections": [{"id": "p1-b4", "level": 1, "title": "1 Introduction", "page": 1}],
  "blocks": [
    {
      "id": "p1-b5",
      "page": 1,
      "type": "paragraph",
      "bbox": [54.0, 210.4, 290.1, 312.8],
      "column": 0,
      "font_size": 9.8,
      "text": "...",
      "source": "text",
      "section": "1 Introduction",
      "continues_to": "p2-b1"
    }
  ],
  "tables": [
    {
      "id": "T1",
      "block": "p4-b8",
      "page": 4,
      "bbox": [54.0, 120.0, 540.0, 260.0],
      "n_rows": 5,
      "n_cols": 4,
      "rows": [["Method", "Acc (%)", "F1", "Params"]],
      "merged_cells": [],
      "method": "fitz.find_tables(booktabs)",
      "caption": "Table 1. Comparison on benchmark.",
      "caption_block": "p4-b7",
      "continued_from": null
    }
  ],
  "equations": [{"id": "p3-b6", "number": "1", "page": 3, "text": "L = -sum y_i log(p_i) (1)"}],
  "figures": [{"id": "F1", "page": 2, "bbox": [54, 80, 540, 240], "caption": "Fig. 1 ...", "caption_block": "p2-b3"}],
  "captions": [...],
  "references": [{"id": "ref1", "label": "1", "page": 9, "block": "p9-b2", "text": "[1] ..."}],
  "quality": {"pages": [...], "warnings": [...]}
}
```

区块 `type` 取值：`title` | `front_matter` | `abstract` | `heading` | `paragraph` | `caption` | `table` | `equation` | `footnote` | `reference` | `header` | `footer` | `margin_note`。

## 2. 最终交付：`/app/output/result.json`

由 `make_result.py init` 先建骨架、`make_result.py finalize` 合并写入：
- **必须包含** `/input/case.json` 中 `output_contract` 声明的全部字段，以及 `case_id`。
- **必备通用字段**：
  - `status`: `"success"` | `"partial"` | `"undeterminable"` | `"refused"` | `"failed"`
  - `status_reason`: 状态原因简述
  - `sources`: 实际读取的输入文件名列表
  - `evidence`: 证据列表，每项形如：
    ```json
    {"field": "accuracy", "page": 4, "block": "p4-b8", "section": "4 Experiments", "quote": "Our method achieves 94.6% accuracy"}
    ```
  - `uncertainty`: 无法完全确认的项（含 `pdfparse` 自动同步的严重告警）
  - `not_reported`: 任务要求但原文未报告的字段及检索依据
  - `conflicts`: 原文内部或多文档之间的数值/表述冲突
  - `parser_report`: 自动写入的后端、页数、OCR 页、表格/公式/参考文献数与告警列表
  - `evidence_verification`: `locate.py verify` 的核验统计
  - `artifacts`: `/app/output` 下交付的辅助文件路径
  - `change_log`: 时间戳化的执行与修正记录
