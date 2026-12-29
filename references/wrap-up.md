# 模式四：精读收尾与归档（`note.md` 状态 + `map.md` + Zotero 归类与打标）

本阶段在「模式三：对照手写 `note.md` 查漏与辩论」之后，或用户明确要求对当前精读论文收尾归档时执行。目标是用最少的来回完成四件事：更新 `note.md` 完成状态（不移动目录）、更新 `map.md`、将论文归档/入库到用户指定的 Zotero Collection、并为该 Zotero 条目追加规范标签。

---

## 前置检查与强制确认

在执行任何 Zotero 写操作之前，先完成以下核对：

1. **检查 Zotero 10+ 本地 API 与写授权**：
   ```bash
   python3 "<skill_dir>/scripts/zotero_write.py" status
   ```
   - 若连接失败，确认 Zotero 10+ 桌面端已启动且「设置 → 高级 → 允许此计算机上的其他应用程序与 Zotero 通信」已勾选（必要时尝试启动 Zotero 后重试）。
   - 若返回 `"auth_configured": false`，先执行授权并提示用户切到 Zotero 桌面端点击「允许」：
     ```bash
     python3 "<skill_dir>/scripts/zotero_write.py" auth --app-name zotero-write
     ```
     授权 Key 默认以 `0600` 权限保存在 `~/.config/zotero-write/auth.json`，不写入技能目录，严禁打印完整 Key。

2. **强制确认 Zotero 写入位置（红线）**：
   - 运行以下命令读取用户本地 Zotero 的真实分类目录：
     ```bash
     python3 "<skill_dir>/scripts/zotero_write.py" list-collections
     ```
   - **如果用户在本次请求中没有明确指定要写入哪个 Zotero Collection（分类位置），必须先向用户提问确认，严禁擅自猜测后直接写入。**
   - 提问时根据 `parentCollection` 整理出可读的分类层级路径（必要时结合论文主题给出 1~3 个候选推荐，或询问是否需要新建子分类），等用户明确指定后再执行 Zotero 写入。
   - 若用户同时未指定 `map.md` 路径且库根目录下不存在默认的 `paper/map.md`（或存在多个候选 `map.md`），在同一次提问中一并确认 `map.md` 路径，减少来回打断。

---

## 步骤 1：更新 `note.md` 完成状态（不移动目录）

当本次精读存在对应的 `note.md` 时执行（用户明确未建笔记时跳过并说明）：

- **只修改 YAML frontmatter 中的两项**：
  - `status`: 更新为 `done`
  - `finish_date`: 填入本地当天日期（`YYYY-MM-DD`；若已有日期且用户未要求覆盖，则保留原值）
- **严禁事项**：
  - **禁止移动 `note.md` 所在目录**（保持在原位置，如 `paper/research/reading/.../`，不自行挪至 `done/`）；
  - 禁止改动其他已填元数据字段，禁止改写用户手写正文、图片引用或空白占位块。

---

## 步骤 2：更新指定的 `map.md`

1. **定位目标文件**：
   - 优先使用用户明确指定的 `map.md` 路径；未指定时默认检查当前 Obsidian 库根目录下的 `paper/map.md`。若找不到或存在歧义，向用户确认后再写入。
2. **先查重**：
   - 检查目标 `map.md` 中是否已收录该论文（按完整标题、方法简称、论文链接或 `note.md` wikilink 核对）。
   - 若已存在，**不要重复追加**；告知用户已有条目位置，仅在用户要求更新时做最小化修改。
3. **确定插入位置**：
   - **用户已指定位置**：直接写入到用户指定的章节、子分类或条目位置下。
   - **用户未指定位置**：通读 `map.md` 的标题层级与已有条目分布，结合本文核心主题与贡献，**自动检测最匹配的插入位置**并写入。若现有分类均不贴合，不擅自大改目录结构，可将条目放入最相近的分类或待归类区，并在收尾回执中明确标出实际写入位置供用户微调。
4. **严格沿用既有格式**：
   - 模仿目标 `map.md` 现有条目的缩进、列表符号、wikilink 写法、会议/年份标注和一句话定位格式；
   - 不改动文件中其他无关条目，不擅自重写或重排既有章节。

---

## 步骤 3：将论文写入用户指定的 Zotero Collection

仅在用户已明确指定目标 Collection 后执行。为避免同名子分类歧义，优先使用从 `list-collections` 解析出的精确 **Collection `key`**；若用户要求新建子分类，先执行：

```bash
python3 "<skill_dir>/scripts/zotero_write.py" create-collection \
  --name "<新分类名>" [--parent "<父分类key>"]
```

### 定位论文在 Zotero 中的状态

先确认该论文是否已在 Zotero 库中（不把 `zotero_write.py` 当泛检索工具使用）：

- 优先复用「模式二」中 `create_note.py` 已核实的 8 位 `itemKey`；
- 或借助 `scripts/note_metadata.py` 的 `match_item` / Zotero 本地只读 API（按 `./.append/{Paper Title}.txt` 文件头 `Source:` 中的 `/storage/<KEY>/` 附件键、完整标题、DOI 或 arXiv ID）精确核对。同题多版本时必须先消歧，绝不盲选第一条搜索结果。

### 分支 A：论文已在 Zotero 库中

使用 `set-collections` 安全追加目标分类（绝不用 `update-item` 覆盖整个 `collections` 数组）：

```bash
python3 "<skill_dir>/scripts/zotero_write.py" set-collections \
  --key "<itemKey>" --add "<collectionKey>"
```

- 默认**只追加、不移除**原有分类；仅当用户明确要求从原分类（如 `Inbox` / `待读`）移出时，才附加 `--remove "<oldCollectionKey>"`。

### 分支 B：论文尚未入库 Zotero

若用户是直接用本地 PDF 或外部 URL 精读、Zotero 中尚无该书目：

1. 使用 `create-item` 创建规范书目并直接归入目标 Collection（可先加 `--dry-run` 核对 payload）：
   ```bash
   python3 "<skill_dir>/scripts/zotero_write.py" create-item \
     --type "<conferencePaper|journalArticle|preprint>" \
     --title "<论文完整原题>" \
     --author "<First Last>" \
     --date "<核实发表日期>" \
     --publication "<会议/期刊/预印本平台>" \
     --url "<论文链接>" \
     --collection "<collectionKey>"
   ```
   - 根据论文类型选择合适 `itemType`（如 `conferencePaper`、`journalArticle`、`preprint`）；字段不确定时留空，不编造发表日期或 DOI。
   - 会议论文若需填写 `proceedingsTitle` / `conferenceName` 等专有字段，可用 `--json` 传入标准 Zotero JSON 对象。
2. 若本地已有原 PDF（用户本地路径或预处理下载的 `./.append/{Paper Title}.pdf`），将其作为子附件上传到新建条目的 `<itemKey>` 下：
   ```bash
   python3 "<skill_dir>/scripts/zotero_write.py" upload-attachment \
     --file "<本地PDF路径>" --parent "<itemKey>"
   ```

---

## 步骤 4：在 Zotero 论文条目上打新标签

使用 `add-tags` 安全追加标签（绝不覆写论文已有标签）：

```bash
python3 "<skill_dir>/scripts/zotero_write.py" add-tags \
  --key "<itemKey>" \
  --tag "#task.<...>" \
  --tag "#method.<...>" \
  --tag "#role.<...>"
```

### 标签命名规范（英文 `.` 分隔）

所有新标签必须以 `#task.`、`#method.`、`#role.` 开头，使用英文点号 `.` 分隔前缀与取值：

| 前缀 | 含义 | 示例 |
| --- | --- | --- |
| `#task.<...>` | 论文解决的核心任务或问题场景 | `#task.personalization`、`#task.long-term-memory`、`#task.preference-alignment` |
| `#method.<...>` | 论文采用的关键方法或核心机制 | `#method.rag`、`#method.lora`、`#method.grpo`、`#method.prompting` |
| `#role.<...>` | 该论文在用户研究体系中的定位/作用 | `#role.baseline`、`#role.benchmark`、`#role.inspiration`、`#role.survey`、`#role.motivation` |

- **数量克制**：三个维度各至少打 1 个最准确的标签；确有多个清晰维度时同前缀可打 2 个，避免堆砌泛标签。
- **词表对齐**：若用户本次直接给出了标签，严格按用户指定写入；否则可先通过 Zotero 本地只读 API（如 `GET http://127.0.0.1:23119/api/users/0/tags`）参考库内已有的 `#task.`、`#method.`、`#role.` 标签风格，优先复用已有命名，减少同义分裂。
- 若为分支 B 新建条目，也可将这组标签一并在步骤 3 之后用 `add-tags` 追加，或在 `create-item` 时直接传入，并确认无重复。

---

## 安全护栏与验收回执

### 强制护栏

- **绝不覆盖已有标签与分类**：追加标签只用 `add-tags`，归类只用 `set-collections`。
- **严禁删除条目**：不调用永久删除；未经用户明确点名目标 key 确认，绝不调用 `trash-item`。
- **绝不泄露 Key**：不在对话、笔记或任何文件中打印完整 `Zotero-API-Key` 或复制 `auth.json`。
- **先核后报**：所有修改完成后回读关键字段再输出回执，不把脚本返回 0 直接等同于验收完成。

### 收尾回执内容

完成后给出简明回执，包含：

1. **`note.md`**：实际路径，确认 `status: done` 与 `finish_date` 已更新，目录未移动、正文未改。
2. **`map.md`**：实际路径、写入（或命中已有）的章节位置及新增行内容。
3. **Zotero 写入结果**：
   - 条目 `key` 与打开链接 `zotero://select/library/items/<key>`；
   - 目标 Collection 名称与 `key`（若为新建条目 + 附件上传，一并汇报附件 `attachment_key`）；
   - 本次新增的 `#task.*`、`#method.*`、`#role.*` 标签列表；
   - 返回的 `last_modified_version`。
