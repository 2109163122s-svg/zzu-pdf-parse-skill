# 阅读01｜文献文档解析 Skill（weekly-skill）

面向科研 PDF 文档解析与证据可追溯阅读的 Agent Skill，适用于玻尔产品周赛「阅读01｜文献文档解析」（`product-arena-08-3027d350`）及通用学术论文解析流水线。

## 1. 目录结构

```text
submission/
├── SKILL.md                      # Agent 入口：YAML frontmatter、7 步流程、预算控制与自查清单
├── README.md                     # 本说明文档
├── environment/
│   └── resources.yaml            # 评测环境依赖与文件清单（遵循 Harbor 资源约定）
├── scripts/
│   ├── pdfparse.py               # 版面感知 PDF 解析器（子进程隔离防崩溃 + 三级后端 + OCR + 三线表 + 上下标 + 首字下沉保护）
│   ├── locate.py                 # 章节树索引、关键词/正则检索、严格反幻觉引文与数值核验
│   ├── make_result.py            # 自适应 output_contract 的 result.json 初始化、合并与严格校验
│   ├── selftest.py               # 8 项自动化回归测试（含对抗引文与契约校验，运行时现场生成 PDF）
│   └── benchmark_compare.py      # 与裸文本提取的 A/B 实测对照脚本
├── references/
│   ├── method.md                 # 核心算法与通用方案边界对比
│   ├── failure_modes.md          # 后端崩溃/加密/扫描/乱码/无边框表/冲突/超时处置手册
│   └── result_schema.md          # doc.json 与 result.json 数据契约
└── examples/
    └── minimal_example.md        # 最小调用示例（示意输出，非正式案例结果）
```

## 2. 依赖与运行环境

- **Python 3.9+**（脚本仅使用 Python 标准库 + 可选 PDF 后端）
- **PDF 解析后端（自动按优先级降级，至少具备其一）**：
  1. `PyMuPDF` (`fitz`) — 推荐，支持精确 span 坐标、上下标、三线表与页面渲染
  2. `pdfplumber` — 备选 Python 后端
  3. Poppler `pdftotext`（`-bbox-layout`）— 纯 CLI 兜底
- **OCR 可选依赖（仅扫描件或乱码页自动触发）**：`tesseract`（及语言包如 `eng`、`chi_sim`）或 `pytesseract` + `Pillow`，页面渲染使用 PyMuPDF 或 `pdftoppm`。
- 运行 `python3 scripts/pdfparse.py --probe` 可即时检查当前环境的可用后端与工具版本。

## 3. 快速上手与本地自查

完整调用步骤见 `SKILL.md` 及 `examples/minimal_example.md`。对任意本地学术 PDF 可用以下三行命令快速自查：

```bash
python3 scripts/pdfparse.py sample.pdf --out ./work/parsed --ocr auto --lang eng
python3 scripts/locate.py sections ./work/parsed/doc.json
cat ./work/parsed/quality.json
```

自查要点：
1. `quality.json` 中每页 `columns` 是否与实际单/双栏版式一致；
2. `doc.md` 中页眉页脚是否已被注释隔离，双栏正文阅读顺序是否连贯；
3. `tables/T*.md` 是否完整保留行列结构与表头；
4. 所有正文/表格/公式/参考文献是否带有 `[pN-bM]` 区块锚点。

## 4. 适用范围与已知限制

- **适用**：单栏/双栏/多栏科研 PDF（英文、中文及中英混排）、含常规表格或学术三线表、数学公式/上下标/希腊字母、脚注、参考文献及扫描版 PDF。
- **已知限制**：
  - 需密码解密且未提供口令的加密 PDF 无法解析（返回退出码 `2` 并如实声明 `refused`）；
  - 高度复杂的多层嵌套合并单元格或纯图片型表格可能触发 `table_structure_missing` 告警，并自动渲染问题页 PNG 到 `flagged_pages/` 供人工或视觉模型复核；
  - 缺失 ToUnicode 映射的生僻数学符号会被计数并上报 `unmapped_glyphs` 告警，不靠猜测补齐。

## 5. 维护信息

- 协议版本：`weekly-skill/pdfparse.py 5.0.0`
- 自动化自测：`python3 scripts/selftest.py`（8 项核心回归断言，含对抗引文篡改与契约空值拦截）
- 本地 A/B 基准对照：见 `references/benchmark_results.md`（附复跑脚本 `scripts/benchmark_compare.py`）
- 提交合规：全部为 UTF-8 纯文本文件，不含符号链接、不含二进制文件、不含预制正式案例答案。
