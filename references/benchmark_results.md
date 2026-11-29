# 本地 A/B 实测基准与边界报告（Benchmark Results）

> **重要声明**：以下指标全部来自本地公开论文与合成测试夹具的实测复跑（`scripts/selftest.py` 与 `scripts/benchmark_compare.py`），**不是平台正式评测案例的答案或成绩**。

## 1. 公开论文与异常样本 A/B 实测（`weekly-skill 5.0.0` vs 裸 PyMuPDF 文本提取）

运行命令：`python3 scripts/benchmark_compare.py <PDF>`（Windows / Python 3.12 / PyMuPDF，每篇重复 `n=3` 取中位数与区间）

| 样本 | 来源 / 版本 / SHA256 前 8 位 | 页数 | 裸文本耗时 | 本 Skill 耗时 `median (min–max, n=3)` | 字符覆盖率 | 分栏判定 | 章节标题 | 段落中位 / 短块占比 | 表格（含降级） | 参考文献 | 告警 / 状态 |
|-|-|-|-|-|-|-|-|-|-|-|-|
| `NatCommun 2020 circKcnt2` | Nature Communications 2020 (`s41467-020-16952-x`), `sha256:ce4bab9f` | 14 | 0.09 s | **4.04 s** (3.67–4.28 s) | **0.9973** | 14/14 准确（1/2 栏） | **8**（0 短字母噪音） | **69 字 / 11.0%** | **1**（1 降级） | **56 / 56** | `table_structure_missing`（自动渲染 p12 PNG） |
| `Attention Is All You Need` | arXiv `1706.03762` (15p 版), `sha256:7e7171bc` | 15 | 0.08 s | **9.56 s** (9.11–9.96 s) | **1.0000** | 15/15 准确（全 1 栏） | 24 | **224 字 / 15.1%** | **5**（4 结构 + 1 降级） | **40** | `table_structure_missing`, `unmapped_glyphs`, `unreadable_page` |
| 加密 PDF 样本 | 本地合成口令保护 PDF | 1 | — | <0.1 s | — | — | — | — | — | — | `status: encrypted`（退出码 2） |
| 无文字层扫描件样本 | 本地合成纯图像 PDF | 1 | 0.01 s | 1.37 s | — | 1 栏 | 0 | — | 0 | 0 | `unreadable_page`, `no_text`（自动渲染 `flagged_pages/page_1.png`） |

## 2. 相对裸文本提取（`pdftotext` / `get_text("text")`）的实证增益与边界

1. **核心增益**：
   - **提得全 & 去污染**：字符覆盖率 0.997–1.000；自动剥离页眉页脚、期刊横幅、旋转水印与图内坐标轴/面板字母噪音；
   - **排得对 & 不碎裂**：单/双栏 XY-cut 阅读顺序 + 同基线齐行词间距重组（`merge_same_baseline_fragments`），使 `circKcnt2` 短块占比从 37% 降至 **11.0%**、段落中位从 4 字升至 **69 字**；保护首字下沉（Drop Cap）并标注跨页段落续接（`continues_to` / `continued_from`）；
   - **拆得清**：还原多级章节树、学术三线表（子进程隔离防崩溃 + 无结构表 `degraded` 降级保留）、上下标（`^{...}`/`_{...}`）、公式编号与单调递增参考文献列表（56/56 且 `doc.md` 按干净条目渲染、`quality.counts` 统一计数）；
   - **核得回**：`[pN-bM]` + `page` + `bbox` + `section` 四元组锚点；`locate.py verify --strict` 对 3 条事实篡改对抗引文 **3/3 拦截**。
2. **已知边界**：
   - 耗时约 4–10 s/篇（在 900 s 预算中占比 <1.2%，且 0 次模型请求）；
   - 纯无横线空白对齐表格会输出 `structure: "degraded"` 降级块并渲染对应页 PNG 供视觉/人工复核。

## 3. 自动化回归套件（`scripts/selftest.py`）

运行 `python3 scripts/selftest.py`（零二进制依赖，现场生成合成双栏与扫描 PDF），当前 **8/8 项全通过**。
