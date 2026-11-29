# 异常识别与处置手册（Failure Modes & Fallbacks）

运行中遇到任何异常，必须按本表处置，并在 `/app/output/result.json` 的 `status`、`uncertainty`、`not_reported` 或 `conflicts` 中如实记录，**禁止用猜测补齐缺失事实**。

| 异常类型 | 识别信号 | 处置动作 | 在 `result.json` 中的声明方式 |
|-|-|-|-|
| **后端 C 层崩溃（如 `find_tables` 段错误 rc=139）** | `quality.json` 含 `table_backend_crash` 告警 | `pdfparse.py` 已将表格提取隔离在独立子进程并设超时，崩溃时主进程不退出，自动跳过该页表格提取并渲染 `flagged_pages/page_N.png` | 保留全文解析结果；受影响页码与告警自动写入 `uncertainty` 供复核 |
| **加密 PDF（需口令）** | `pdfparse.py` 返回退出码 `2`，`quality.json` 含 `fatal: "encrypted"` | 确认 `case.json` 是否提供密码；若无密码，不强行破解，直接终止解析 | `status: "refused"`，`status_reason` 说明 PDF 加密无法读取 |
| **无文字层扫描件** | 单页字符数 < 25，`quality.json` 出现 `ocr: true` 或 `unreadable_page` | `--ocr auto` 自动调用 tesseract（中文加 `--lang eng+chi_sim`）；若无 tesseract，保留 `flagged_pages/page_N.png` | OCR 成功则注明 `source: "ocr"` 及平均置信度；OCR 失败则 `status: "partial"` 并列出未读页码 |
| **乱码字体 / ToUnicode 缺失** | `unmapped_glyphs` 告警（`\ufffd` / PUA / `(cid:N)`） | 乱码率 > 5% 的页面自动触发 OCR；局部公式符号缺失则对照 `flagged_pages/page_N.png` 核实 | 核实不清的符号写入 `uncertainty`，不臆测公式变量 |
| **图片型表格 / 无边框表格漏检** | `table_structure_missing` 告警（有 Table 题注但未检出表格结构） | 检查紧随题注的普通文本块，必要时查看 `flagged_pages/page_N.png` 或用 `pdfplumber` 局部提取 | 若行列归属仍不确定，写入 `uncertainty` 并标注页码与题注锚点 |
| **双栏/多栏误判或跨页断句** | `columns_per_page` 异常，或段落末尾无句号 | 检查 `doc.json` 中的 `continues_to` / `continued_from` 字段，用 `locate.py get --window 2` 查看上下文 | 在 `change_log` 记录人工/二次校对动作 |
| **页码错乱（PDF 页码 vs 印刷页码）** | 期刊印刷页码（如 p.1042）与 PDF 物理页码（p.1）不同 | `doc.json` 统一使用 **1-based PDF 物理页码**；如原文页眉/页脚有印刷页码，同时在引文中注明 `PDF p.N (printed p.M)` | 在 `evidence` 中保持物理页码与锚点 `[pN-bM]` 一致 |
| **材料未报告某字段** | 全文 `locate.py search` 无命中且人工通读相关章节确认未提及 | 严禁编造数值或默认值 | 将该字段名与检索词记录到 `not_reported`，字段值按 `output_contract` 置为 `null` 或 `"not_reported"` |
| **材料内部冲突** | 摘要、正文、表格或不同文档对同一指标给出不一致数值 | 分别提取两处原文引文与 `[pN-bM]` 锚点 | 记录到 `conflicts[]`（含双方锚点、原文、差异说明），不擅自抹平 |
| **结构数量自检异常（参考文献截断 / 标题噪音 / 段落碎裂）** | `quality.json` 出现 `references_truncated`、`noisy_headings` 或 `fragmented_paragraphs` 告警 | 用 `locate.py search` 检查漏切的参考文献区或图区上下文，必要时查看对应页原文本或 `flagged_pages` | 告警自动同步至 `uncertainty`，绝不静默输出残缺结构 |
| **时间或请求预算临近上限** | 已消耗 >50 次模型请求或 >720 秒 | 立即停止深挖，调用 `make_result.py finalize` 输出当前已核验的部分结果 | `status: "partial"`，在 `uncertainty` 中写明未完成范围与可人工接管位置 |
