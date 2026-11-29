# 最小调用示例（示意输出，非正式案例结果）

> **声明**：以下输入、命令和输出均为**虚构的最小示意示例**，仅用于演示接口与完整调用流程，不代表平台任何正式测试案例或成绩。

## 1. 示意输入

- `/input/case.json`（示意）：
```json
{
  "case_id": "demo-paper-001",
  "pdf_path": "/input/demo_paper.pdf",
  "output_contract": {
    "title": "论文标题",
    "sections": "一级章节列表",
    "main_table": "Table 1 结构化结果",
    "key_equation": "公式 (1) 原文"
  }
}
```

## 2. 调用命令

```bash
SKILL=/skills/weekly-skill

# 1) 初始化 partial 骨架（防止超时空输出）
python3 "$SKILL/scripts/make_result.py" init \
  --case /input/case.json \
  --out /app/output/result.json

# 2) 全量版面感知解析（零模型请求）
python3 "$SKILL/scripts/pdfparse.py" /input/demo_paper.pdf \
  --out /app/work/parsed --ocr auto --lang eng

# 3) 查看章节树与表格/公式索引
python3 "$SKILL/scripts/locate.py" sections /app/work/parsed/doc.json

# 4) 按关键词检索证据块
python3 "$SKILL/scripts/locate.py" search /app/work/parsed/doc.json --q "Table 1"

# 5) 写完 /app/work/answers.json 后，逐字核验引文与页码
python3 "$SKILL/scripts/locate.py" verify /app/work/parsed/doc.json /app/work/answers.json \
  --strict > /app/work/verify.json

# 6) 合并并校验最终 /app/output/result.json
python3 "$SKILL/scripts/make_result.py" finalize \
  --case /input/case.json \
  --doc /app/work/parsed/doc.json \
  --answers /app/work/answers.json \
  --verify /app/work/verify.json \
  --artifacts-dir /app/output \
  --out /app/output/result.json

python3 "$SKILL/scripts/make_result.py" validate \
  --case /input/case.json \
  --result /app/output/result.json
```

## 3. 示意输出（`/app/output/result.json`，非正式案例结果）

```json
{
  "case_id": "demo-paper-001",
  "title": "Layout-Aware Parsing for Two-Column Scientific Papers",
  "sections": ["1 Introduction", "2 Method", "3 Experiments", "4 Conclusion", "References"],
  "main_table": {
    "table_id": "T1",
    "caption": "Table 1. Reading-order accuracy on synthetic papers.",
    "rows": [
      ["Parser", "BLEU", "Table F1"],
      ["Baseline", "0.812", "0.640"],
      ["Ours", "0.968", "0.915"]
    ]
  },
  "key_equation": "S(x) = \\sum_i w_i x_i^2 (1)",
  "status": "success",
  "status_reason": "all output_contract fields extracted and verified against doc.json",
  "sources": ["demo_paper.pdf"],
  "evidence": [
    {"field": "title", "page": 1, "block": "p1-b1", "quote": "Layout-Aware Parsing for Two-Column Scientific Papers"},
    {"field": "main_table", "page": 2, "block": "p2-b4", "quote": "0.968"},
    {"field": "key_equation", "page": 2, "block": "p2-b2", "quote": "S(x)"}
  ],
  "uncertainty": [],
  "not_reported": [],
  "conflicts": [],
  "evidence_verification": {"total": 3, "verified_or_approx": 3, "failed": 0, "all_passed": true}
}
```
