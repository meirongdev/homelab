# docs/ — 文档编写局部 Agent 上下文

> 适用于新增、修改或清理 `docs/` 及各目录 `README.md`。完整规则见 [RULES.md](RULES.md)，术语正典见 [reference/terminology.md](reference/terminology.md)，全局红线见 [../AGENTS.md](../AGENTS.md)。

## 1. 必守规则（R1–R8，`scripts/check-docs.py` 强制）

- **R1 目录归属**：现状事实进 `reference/` · 选型取舍进 `decisions/` · 故障/运维 SOP 进 `runbooks/` · 跨领域流程进 `guides/` · 故障复盘进 `records/` · **未做完**的带日期方案进 `plans/`。
- **R1 plan 生命周期**：**做完或放弃即删，不归档**。顺序不能反：① 稳定结论回写 `reference/` / `decisions/` / `records/`；② `git grep <文件名>` 把全仓引用改指常青文档；③ 删文件并更新 `plans/README.md`。
- **R2 命名**：全部小写 kebab-case；仅 `plans/` 与 `records/` 带 `YYYY-MM-DD-` 前缀，常青目录不得带日期。
- **R3 文首与时效**：H1 必须在第一行；按目录补齐文首必填字段（见 [RULES.md §R3](RULES.md#r3-文首必填字段)）。**改了带 `Last updated:` 文档的正文，必须顺手把日期改成当天**（`check-docs.py` 同时检查工作区未提交改动与 git 提交历史）。
- **R4 状态标记**：`plans/` 与 `decisions/` 状态行必须以 `✅` / `🚧` / `📐` / `⚠️` / `❌` 开头；`⚠️` / `❌` 须说明原因或链向取代文档。
- **R5 完整索引**：6 个内容目录的 `README.md` 与目录文件双向一致，只列本目录。
- **R6 / R7 唯一真相源与可执行命令**：同一事实只维护一处，别处只链接；命令写清目录与 `--context`；过期内容迁走有用结论后删除，不留 `Deprecated` 墓碑（否决/退役 ADR 除外）。
- **R8 长度与字节预算**：6 个目录索引行、`ROADMAP.md` 开放项表格行、`CHANGELOG.md` 表格行均 **≤ 300 字符**；根 `AGENTS.md` **≤ 8000 字节**，各子树 `*/AGENTS.md` **≤ 3000 字节**；自有技能壳 **≤ 45 行**。

## 2. 子目录 README 与检验

- 非 `docs/` 的目录 `README.md` 只作**局部入口（操作命令 + 目录硬坑 + 真相源链接）**，不写长篇架构参考（参考事实统一放 `docs/reference/`）。
- 改完文档必跑 `just check`（跑 `check-docs.py` + `check-terminology.py`）；月度清理可跑 `python3 scripts/check-docs.py --health` 查逾期方案与久未重评项。
