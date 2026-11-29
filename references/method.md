# 方法与技术说明（Layout-Aware Scientific PDF Parsing）

## 1. 设计目标：解决科研 PDF 解析的四个核心痛点

| 痛点 | 常见失败（纯文本抽取 / 直接喂大模型） | 本 Skill 的确定性方案 |
|-|-|-|
| **提得全** | 漏行、丢段、页眉页脚/侧边 arXiv 水印混入正文 | 基于上下 7.5% 页边距 + 跨页归一化重复率剔除页眉页脚；旋转文本归入 `margin_note` 独立保留不污染正文 |
| **排得对** | 双栏/三栏论文跨栏串读、跨页断句丢失衔接 | 水平投影空白带（gutter）检测分栏 + 跨栏元素（标题/摘要/通栏图表）XY-cut 分区排序；跨页段落自动标注 `continues_to` / `continued_from` |
| **拆得清** | 标题层级扁平、三线表被拍平、上下标与希腊字母丢失 | 编号正则 + 字号分档重建多级章节树；`fitz.find_tables` + 无竖线学术三线表（booktabs）兜底 + 跨页续表追踪；基于 span 基线偏移与字号比还原 `^{...}` / `_{...}` |
| **核得回** | 结论无法回指原文页码/区块、数值被改写或靠猜补齐 | 每个区块赋予唯一锚点 `[pN-bM]`（页码 + 块号 + `bbox`）；`locate.py verify` 对引文、页码和数值做逐字/归一化反幻觉核验 |

## 2. 三级解析后端与 OCR 兜底链

1. **首选 `fitz`（PyMuPDF）**：保留精确 span 坐标、字体/加粗标记、旋转方向、`find_tables`（含无竖线三线表兜底）与页面渲染能力。
2. **次选 `pdfplumber`**：当 PyMuPDF 不可用时，基于词框基线聚类还原行与表格。
3. **末选 `pdftotext -bbox-layout`**（Poppler）：纯 CLI 兜底，不依赖 Python PDF 库。
4. **OCR 兜底**（`--ocr auto`）：当单页有效字符数 < 25（无文字层扫描件）或乱码率 > 5%（缺失 ToUnicode 映射）时，自动以 300 DPI 渲染页面并调用 `tesseract --psm 1 tsv`（默认 `eng`，中文文献传 `--lang eng+chi_sim`），保留词级置信度与坐标，输出块标记 `source: "ocr"`。

## 3. 质量感知与定向视觉复核（Quality-Aware Flagging）

借鉴开源社区质量感知解析实践（如 `dayangxing/Paper-reader-skill` 与 `yuhaoliu7456/pdf2md-skill` 的思路），`pdfparse.py` 在解析完成时自动生成 `quality.json`：
- 统计每页字符数、分栏数、OCR 状态、替代字符（`\ufffd`）、私用区字符（PUA）和 `(cid:N)` 计数；
- 检查所有 `Table N` / `表 N` 题注是否成功关联到结构化表格，若存在无边框/图片型表格漏检，发出 `table_structure_missing` 告警；
- 对触发告警的页面自动渲染 150 DPI PNG 到 `flagged_pages/page_N.png`（可通过 `--no-render-flagged` 关闭），供具备视觉能力的 Agent 或人工快速复核，而无需渲染整篇 PDF 浪费时间和预算。

## 4. 与通用方案的边界对比

- **对比通用 `pdftotext` / `pypdf`**：解决双栏串行、页眉混入、连字符断词、三线表扁平化、无锚点问题。
- **对比纯 VLM 逐页转 Markdown**：在 64 次模型请求 / 900 秒的有限预算下，确定性脚本 0 次模型请求即可在数秒内完成数十页 PDF 的全量结构化解析，把模型请求预算留给高价值的语义理解、表格核对与复杂推理。
- **已知边界**：极度复杂的多层嵌套合并单元格、手写/低清公式图片、完全损坏的字体映射仍可能无法单靠文本层 100% 还原——本 Skill 的策略是**识别出来、渲染对应页面、在 `uncertainty` 中如实声明**，绝不编造。
