# Paper Interpreter

轻量、低 token 的单会话论文阅读技能：用本地 0-token 脚本提取 PDF 纯文本到 `./.append/{Paper Title}.txt`，在同一会话内复用上下文缓存，按需完成**快速初筛（硬停止）→ 全文陪读答疑 → 对照手写 `note.md` 限流查漏与辩论 → 精读收尾归档（`note.md` 状态 + `map.md` + Zotero 归类与打标）**。

## 设计理念

- **省 token**：本地 Python 脚本 0-token 提取纯文本与图表索引；单会话复用全文上下文缓存；不再派多阶段子 Agent 重复读全文，也不自动裁图或生成冗长二手中文解读。
- **练能力**：把阅读与思考主导权还给研究者——80% 论文在初筛后直接停止；20% 值得精读的论文，由研究者直面英文原文边读边写自己的 `note.md`，AI 退居为“握着全文的实时答疑助教”和“限流查漏的辩论审稿人”。

## 四种工作模式

1. **模式一：本地提取 + 轻量初筛（默认入口，硬停止）**
   - 运行 `scripts/extract_pdf.py` 将 PDF 提取为 `./.append/{Paper Title}.txt`（URL 下载的原 PDF 存为 `./.append/{Paper Title}.pdf`）。
   - 默认从 Personalized LLM（pLLM）研究视角快速评估相关性、核心主线、证据局限与论文类型（`Benchmark` / `Method` / `Review`），给出 `精读 / 选读 / 暂缓 / 信息不足` 与 1~3 个先看位置，随后**硬停止**，不自动展开长文。
2. **模式二：全文陪读与精准答疑（精读入口）**
   - 明确开始全文精读后，自动按模板创建 `note.md` 和同级 `img/`（`Benchmark` 与 `Method` 统一使用 `Research` 模板，`Review` 使用 `Review` 模板）。脚本只读本地 Zotero，获取发表日期、来源和链接。模型核实原文中的主题标签，以及 Research 的简称、代码仓库和评测集。正文留给用户手写。已有同题笔记默认复用，可指定补填空字段。
   - 确认全文已载入后静默待命（不主动输出长篇摘要），用户边啃原文边填笔记，遇到长难句、前置知识盲区、公式跳步或前后文呼应问题随时发问，AI 基于全文上下文跨页精准溯源解答。
   - 纯文本丢失视觉信息的复杂图表/表格，仅按需针对单张图截图或局部查看。
3. **模式三：对照手写 `note.md` 查漏与辩论**
   - 用户写完部分或全部手写笔记后，AI 对照全文只提 **3~5 条**核心反馈（仅限「事实/理解偏差」与「高价值缺口」，严禁报流水账），不擅自改稿。
   - 用户可就“为什么不记”直接反驳，在辩论中锻炼科研取舍判断力；拍板后再决定是否补充。
4. **模式四：精读收尾与归档（`map.md` + Zotero 归类与打标）**
   - 精读和查漏完成后，按用户指令进入收尾：将 `note.md` 头部的 `status` 更新为 `done` 并补填 `finish_date`（不移动目录、不改正文）。
   - 更新指定的 `map.md`（默认检测库根目录 `paper/map.md`）：自动检测最匹配的插入位置，或直接写入用户指定的位置。
   - 使用随附的 `scripts/zotero_write.py`（Zotero 10+ 本地写 API）将论文归档或新建入库（含 PDF 附件上传）到**用户指定的 Zotero Collection**——未指定时必须先列出分类并向用户提问确认。
   - 通过 `add-tags` 为 Zotero 论文条目安全追加 `#task.<...>`、`#method.<...>`、`#role.<...>` 标签（英文 `.` 分隔，不覆盖已有标签）。

## 使用方式

```text
# 1. 初筛（默认入口，跑完即停）
帮我用 /paper-interpreter 初筛一下 /path/to/paper.pdf

# 2. 直接进入精读陪读
用 /paper-interpreter 陪我精读 /path/to/paper.pdf

# 3. 写完笔记后让 AI 挑刺辩论
对照论文帮我检查一下 paper/research/reading/xxx/note.md，看看有没有理解偏差或重要遗漏

# 4. 精读收尾（更新 note 状态 + map.md + Zotero 归类与打标）
这篇读完了，帮我收尾：更新 paper/map.md，并归档到 Zotero（若未指定分类，AI 会先提问确认）
```

本地脚本也可单独运行：

```bash
python3 ~/.agents/skills/paper-interpreter/scripts/extract_pdf.py /path/to/paper.pdf --out-dir ./.append
```

## 依赖与目录结构

- 本地 PDF 提取按 `pymupdf` → `pypdf` → `pdftotext` 顺序自动回退（满足任一即可）。
- 建档与 Zotero 写入脚本均只使用 Python 标准库。读取书目需要 Zotero 桌面端开启本地 API；模式四的写入操作需要 Zotero 10+ 本地 API 写授权（首次执行 `scripts/zotero_write.py auth` 并在 Zotero 桌面端点击「允许」，凭证保存在 `~/.config/zotero-write/auth.json`）。默认在库根目录执行，也可用 `--vault` 指定库根目录。Research 沿用已有的 `paper/research/reading/` 和 `done/`。Review 需要已有 `paper/review/done/`，首次建档时可自动创建同级 `reading/`。

```text
paper-interpreter/
├── SKILL.md
├── README.md
├── LICENSE
├── scripts/
│   ├── create_note.py
│   ├── note_metadata.py
│   ├── extract_pdf.py
│   └── zotero_write.py
└── references/
    ├── paper-triage.md
    ├── research_note.md
    ├── review_note.md
    ├── note-review.md
    └── wrap-up.md
```

## 许可证

[MIT](LICENSE)
