---
name: weekly-skill
description: Layout-aware scientific PDF document parser and evidence-anchored reading skill. Use whenever a task requires parsing academic/scientific PDFs (multi-column layouts, complex or booktabs tables, section hierarchy, formulas/super-subscripts, footnotes, references, or scanned PDFs via OCR), extracting structured fields, or answering reading questions with block-level page/bbox evidence verification.
---

# 文献文档解析 Skill（Layout-Aware Scientific PDF Parser）

本 Skill 用于科研 PDF 的高精度结构化解析与证据可追溯阅读，重点解决**提得全、排得对、拆得清、核得回**四大问题：
- **确定性脚本先解析**（0 次模型请求）：三级后端自动降级（PyMuPDF → pdfplumber → `pdftotext -bbox-layout`）+ 扫描件/乱码页自动 OCR（Tesseract）；水平空白带分栏排序、页眉页脚/旋转边注剥离、学术三线表与跨页续表识别、跨页段落续接标注、上下标（`^{...}`/`_{...}`）与公式编号保留、质量感知问题页渲染。
- **区块级证据锚点**：输出 `doc.json` 与带 `[pN-bM]` 锚点的 `doc.md`，所有结论通过 `locate.py verify` 做页码、区块、引文与数值逐字反幻觉核验。
- **自适应输出契约**：由 `make_result.py` 读取 `/input/case.json` 的 `output_contract` 先落盘 `partial` 骨架，再合并核验后的最终 `/app/output/result.json`。

## 路径约定

- Skill 目录：`SKILL_DIR=${SKILL_DIR:-/skills/weekly-skill}`
- 输入目录：`/input/case.json`、`/input/task.md` 及实际 PDF/附件（**始终以实际文件内容为事实依据，不根据文件名或标签猜测内容**）
- 工作目录：`/app/work`
- 输出目录：`/app/output`（必须产出 `/app/output/result.json`，包含 `case.json` 全部 `output_contract` 字段及 `case_id`）

## 预算与原则（64 请求 / 900 秒 / 16384 token）

1. **先落盘、再完善**：第 1 步即生成合法 `status: "partial"` 的 `result.json` 骨架，防止超时交白卷。
2. **省请求给高价值推理**：解析、索引、检索、引文核验全部用脚本完成；不要把整篇 `doc.md` 一次性塞进上下文，先看 `locate.py sections` 按需读节。
3. **诚实声明边界**：未报告写 `not_reported`，读不出/乱码写 `uncertainty`，原文矛盾写 `conflicts`；**严禁编造数据、页码、软件状态或补齐看不清的公式/表格**。

## 7 步执行流程

### 第 1 步：读取任务边界并初始化骨架（预算 ≤ 4 次请求）
1. 读取 `/input/task.md` 与 `/input/case.json`，确认：`case_id`、输入 PDF 路径、任务目标、`output_contract` 字段及任何格式/语言约束。
2. 探测解析后端并初始化 `/app/output/result.json` 骨架：
```bash
SKILL_DIR=${SKILL_DIR:-/skills/weekly-skill}
mkdir -p /app/work /app/output
python3 "$SKILL_DIR/scripts/pdfparse.py" --probe > /app/work/env_probe.json
python3 "$SKILL_DIR/scripts/make_result.py" init --case /input/case.json --out /app/output/result.json
```

### 第 2 步：确定性全量解析（预算 ≤ 3 次请求）
对输入 PDF 执行解析（若中文或中英混合文献，传 `--lang eng+chi_sim`；若有多份 PDF，分别输出到 `/app/work/parsed_<stem>`）：
```bash
python3 "$SKILL_DIR/scripts/pdfparse.py" <INPUT_PDF> \
  --out /app/work/parsed --ocr auto --lang eng
```
检查 `/app/work/parsed/quality.json`：
- 退出码 `2`（加密/不存在）或 `3`（无后端）：按 `references/failure_modes.md` 处置并如实写入 `status`（`refused` 或 `failed`）。
- 若出现 `table_structure_missing`、`unmapped_glyphs`、`unreadable_page` 或 `ocr_pages`，重点核对 `flagged_pages/page_*.png` 或对应区块，不可忽略告警。

### 第 3 步：读取结构索引与定位目标区块（预算 ≤ 12 次请求）
先读章节与资产索引，再按任务需求定向检索，避免盲读全文：
```bash
python3 "$SKILL_DIR/scripts/locate.py" sections /app/work/parsed/doc.json
python3 "$SKILL_DIR/scripts/locate.py" search /app/work/parsed/doc.json --q "<KEYWORD>"
python3 "$SKILL_DIR/scripts/locate.py" get /app/work/parsed/doc.json p1-b1 p2-b4 --window 1
```
- 需要结构化表格时，直接读取 `/app/work/parsed/tables/T*.md` 或 `T*.csv`；注意 `continued_from` 跨页续表标记。
- 需要跨页完整段落时，沿区块的 `continues_to` / `continued_from` 字段拼接阅读，同时保留各页原始锚点。

### 第 4 步：组织答案与页级证据（预算 ≤ 15 次请求）
将结果写入 `/app/work/answers.json`：
- 逐一覆盖 `case.json` 中 `output_contract` 的所有键；
- 若任务要求输出解析后的 Markdown/JSON/表格文件到 `/app/output/`，将 `/app/work/parsed/doc.md`、`doc.json`、`tables/` 复制或整理到 `/app/output/`；
- 为每个关键结论或字段在 `evidence[]` 中写入 `{"field", "page", "block", "section", "quote"}`；**硬性约束：`quote` 必须为原文完整词边界与完整数字片段，严禁截断词首尾或数字前缀**（例如不得从 `"15 mg"` 或 `"0.5 mg"` 截取 `"5 mg"`，不得翻转比较符方向如 `p < 0.05` → `p > 0.05`）；
- 原文未提及的字段记录到 `not_reported[]`，原文内部矛盾记录到 `conflicts[]`，OCR 低置信度/乱码/无边框表歧义记录到 `uncertainty[]`。

### 第 5 步：反幻觉证据核验（预算 ≤ 10 次请求，最多回炉 2 轮）
```bash
python3 "$SKILL_DIR/scripts/locate.py" verify /app/work/parsed/doc.json /app/work/answers.json \
  --strict > /app/work/verify.json
```
若存在 `missing_block`、`page_mismatch`、`quote_mismatch` 或数值不一致，根据 `verify.json` 中的 `suggested_block` 回查原文并修正 `answers.json`，重新验证通过。

### 第 6 步：合并生成最终 `result.json` 并校验（预算 ≤ 4 次请求）
```bash
python3 "$SKILL_DIR/scripts/make_result.py" finalize \
  --case /input/case.json \
  --doc /app/work/parsed/doc.json \
  --answers /app/work/answers.json \
  --verify /app/work/verify.json \
  --artifacts-dir /app/output \
  --out /app/output/result.json

python3 "$SKILL_DIR/scripts/make_result.py" validate \
  --case /input/case.json \
  --result /app/output/result.json
```

### 第 7 步：交付前自查清单
- `/app/output/result.json` 存在、合法 JSON，包含 `case_id` 和全部 `output_contract` 字段；
- `validate` 返回 `valid: true`，无 `TODO`/`TBD` 占位符；
- `verification.checks[].status` 五态取值图例：`pass`（通过）、`warn`（有疑点但不阻断，已在 `uncertainty` 留痕）、`fail`（硬错误阻断）、`skipped`（前置条件缺失）、`n/a`（当前 case 不适用）；
- `evidence[]` 锚点与页码已通过 `locate.py verify`；
- 严重解析告警（扫描页、乱码、漏检表格等）已在 `uncertainty` 如实体现。

## 参考文档与最小示例
- 算法与边界对比：`references/method.md`
- 异常识别与处置：`references/failure_modes.md`
- `doc.json` 与 `result.json` 数据契约：`references/result_schema.md`
- 最小调用示例（示意输出）：`examples/minimal_example.md`、`examples/result.example.json`
