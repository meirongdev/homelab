# Agent 工具链与仓库边界 (Agent Tooling)

> Last updated: 2027-01-01
> Status: 生效事实
> 本文回答三件事：**AI 助手的上下文如何分层加载**、**哪些 agent 文件进 git**、
> **哪些是本机每套 agent 各装一份的工具（不进 git）**，以及技能与边界的强制护栏。
> 写文档的规则在 [RULES.md](../RULES.md)，清单规则在
> [manifest-safety-checks.md](manifest-safety-checks.md)，本文只管 agent 侧。

## 上下文入口：薄全局 + 子树局部 `AGENTS.md`

根 [AGENTS.md](../../AGENTS.md) 是**唯一的全局常驻上下文**，各工具入口全部软链到它（`git ls-files -s` mode `120000`），所有相对链接统一从仓库根解析：

| 入口 | 指向 | 角色 |
|---|---|---|
| `AGENTS.md`（实体） | — | 全局硬约束 + 触发路由表 + 验收纪律（R8 预算 **≤ 8000 B**） |
| `CLAUDE.md` · `.gemini.md` | `AGENTS.md` | 同级软链，供 Claude Code / Gemini 读取 |
| `.github/copilot-instructions.md` | `../AGENTS.md` | 软链，供 GitHub Copilot 读取 |
| `k8s/` · `cloud/oracle/` · `vault/` · `macbook/` · `docs/` 下的 `AGENTS.md` | 各自实体 | 按目录作用域加载的局部硬约束（每份 R8 预算 **≤ 3000 B**） |

⚠️ 别把根软链换成普通文件写第二份真相源；不要再往根 `AGENTS.md` 塞局部细节——按作用域下沉到对应子树 `AGENTS.md` 或 `docs/reference/`，根文件只留跨全仓红线与路由表。
（2026-12-18 从单文件 `docs/AGENTS.md` 14 KB 预算重构而来：此前单文件在 11-25 压回 10 KB 后仅 3 周又反弹至 13.5 KB，且 23/24 个相对链接在仓库根路径下无法直接解析。）

## 四类来源与 git 边界

| 类别 | 位置 | 进 git？ | 例 |
|---|---|---|---|
| **项目自有的流程** | `docs/runbooks/`、`docs/guides/`、`docs/reference/` | ✅ | 新增服务、备份恢复、电子书/音乐入库 |
| **项目自有技能壳** | `.agents/skills/<name>/SKILL.md`（实体）+ `.claude/skills/<name>`（软链） | ✅ | `add-service`、`sync-ebooks`、`music-ingest` |
| **vendored 第三方技能** | `.agents/skills/<name>/`（在 `skills-lock.json` 登记）+ `.claude/skills/<name>`（软链） | ✅ | `humanizer` |
| **per-agent 本机配置** | `.claude/settings.local.json` · `.qwen/{skills,tmp}` | ❌ `.gitignore` | 本地权限白名单、auto-skill |

- **流程的真相源必须在 `docs/`**。技能壳只负责被 agent 发现，正文放 `docs/` 才受 R1/R3/R5/R8 约束。
- **跨 agent 统一单向软链（2026-12-18 统一）**：所有技能实体一律落在开放标准目录 `.agents/skills/<name>/`（Codex / Antigravity / Gemini 等直接发现），`.claude/skills/<name>` 单向软链到 `../../.agents/skills/<name>`。禁止反向软链或复制多份。
- **自有技能壳受 `scripts/check-docs.py` 强制**：`check-docs.py` 只豁免 `skills-lock.json` 里登记的第三方 vendored 技能；项目自有 `SKILL.md` 必须通过链接检查、术语检查，且正文 **≤ 45 行**（R8）。
- ☠️ **一个流程只允许一份实现**。两份并存时「另一份也能用」必须实测，不能假定（电子书同步曾因 bash 版静默损坏 8 个月才发现，现唯一实现为 `scripts/sync-ebooks.sh`）。
- `.claude/settings.local.json` / `.qwen/settings.local.json` 刻意 gitignore：允许列表可能内联真实凭据，规则必须写在仓库 `.gitignore`。

## opsx / OpenSpec 已整套移除

移除的是 `.agent/` `.codex/` `.gemini/` `openspec/` 整目录，加上 `.claude/{commands,skills/openspec-*}`
`.github/{prompts,skills}` `.qwen/{commands,skills/openspec-*}`（全部 gitignore，ROADMAP 原 #14 停用，见 [CHANGELOG 2026](../changelog/2026.md) 2026-09-08）。

停用原因：
- ☠️ **产物不落库**：`openspec/` 被 gitignore，提案写完即丢。本仓库设计产物只走 `docs/plans/` 与 `docs/decisions/`。
- 同批 `SKILL.md` 在 6 个目录复制 6 份，造成重复发现与各自漂移。
- ⚠️ **`.agent/`（已删）与 `.agents/`（保留）差一个 s**：后者是跨 agent 技能唯一实体目录，进 git，与 opsx 无关。

## 新增一个项目自有技能

1. 先写 `docs/`（`runbooks/` 或 `guides/`），按 R1 选目录、按 R3 补齐文首字段、进该目录 README 索引。
2. 再建 `.agents/skills/<name>/SKILL.md` 薄壳（≤ 45 行）：只留 frontmatter + 指向 `docs/` 的指针 + 3–4 条最易漏硬约束，并写明「改流程改 `docs/`，不要改本文件」。
3. 建单向软链：`ln -s ../../.agents/skills/<name> .claude/skills/<name>`。
4. 第三方技能用安装器装进 `.agents/skills/` 并登记 `skills-lock.json`，再建 `.claude/skills/<name>` 软链，不手工拷贝。
