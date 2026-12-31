# Homelab 文档组织规则 (R1–R8)

> Last updated: 2027-01-01
> [docs/README.md](README.md)（门户）只做导航，写文档的规则集中在本页。
>
> 以下 8 条是强制的。新增或改动文档前先对照，违反的按下面的处理方式修。

## 怎么检查

```bash
python3 scripts/check-docs.py          # 有违规则 exit 1
python3 scripts/check-docs.py --list   # 看哪几条能自动查
python3 scripts/check-docs.py --health # 月度体检：逾期 plans / 挂起待重评 / 久未更新 / 偏大子目录 README（非阻断）
```

CI 在每次 PR 与 push to main 时跑（`.github/workflows/docs-check.yml`）。

> 另有 `.github/workflows/static-checks.yml` 管代码侧的静态检查（YAML 语法+重复键 /
> `just --list` 可解析 / `terraform fmt` / shellcheck / 全量渲染），与本文的文档规则互不重叠。

| | 规则 | 谁来查 |
|---|---|---|
| R2 | 命名 | ✅ 脚本 |
| R3 | H1 位置 + 文首必填字段（`reference` / `decisions` / `plans` / `runbooks` / `records`） | ✅ 脚本（ADR 三段正文由人看） |
| R4 | 状态标记 | ✅ 脚本 |
| R5 | 目录索引双向完整 | ✅ 脚本 |
| R8 | 索引 / `ROADMAP` / `CHANGELOG` 行长度上限 + 根/局部 `AGENTS.md` 字节预算 + 自有技能壳行数上限 | ✅ 脚本 |
| SKILL | 技能实体统一落 `.agents/skills/` + `.claude/skills/` 单向软链 | ✅ 脚本 |
| SYNC | `argocd/applications/` ↔ `argocd-app-patterns.md` · `scripts/` ↔ `scripts/README.md` | ✅ 脚本 |
| — | 全仓非 vendored Markdown 相对链接与 `#锚点` + 非 docs 文件（含 `.py`）对 `docs/` 的引用 | ✅ 脚本 |
| — | 现状文档与 README 里写成代码的 `just <配方>` 真实存在 | ✅ 脚本 |
| — | 非 docs README 的目录树只画真实存在的子目录 | ✅ 脚本 |
| — | `Last updated` 工作区未提交改动预检 + 不早于最后一次内容提交 | ✅ 脚本 |
| R1 | 目录归属 | ⚠️ 人 |
| R6 | 唯一真相源（除 SYNC 机械对账外） | ⚠️ 人 |
| R7 | 命令带执行上下文 | ⚠️ 人 |

> ⚠️ **脚本只看结构与机械对账，看不出内容是否与集群实态一致。**改了架构仍须手动核对文档并实测。
> **改规则时必须同步改 `scripts/check-docs.py`**，两边必须一一对应。

**锚点与 `just` 配方**：
- 锚点按 GitHub 规则从标题生成（小写、保留字母/数字/下划线/连字符，空格变 `-`，重名加 `-1`）。
- `just` 只查写成代码的命令，认 `just <模块> <配方>`；`records/`、`decisions/`、`CHANGELOG` 与它的按年归档 `changelog/` 不查；占位写法跳过；计划中或历史配方在同一行写 `<!-- just-ok: 理由 -->`。

## R1 目录归属：一篇文档只属于一类

先问「这篇文档回答什么问题」，再决定放哪。

| 目录 | 回答的问题 | 收 | 不收 |
|------|-----------|-----|---------|
| `reference/` | 现在是什么样？ | 当前生效的架构事实，长期维护 | 带日期的建议、执行过程、一次性排障 |
| `decisions/` | 为什么选 A 不选 B？ | 选型场景、被否决的选项、取舍 | 怎么做（步骤） |
| `runbooks/` | 出事了怎么办？ | 针对本基础设施、可照抄执行的 SOP | 一次性迁移记录、非基础设施的工具说明 |
| `guides/` | 这个跨领域任务怎么走？ | 非故障处置的流程（含本地工具） | 单组件故障 SOP |
| `records/` | 那次到底怎么回事？ | 已发生的故障/排障复盘 | 计划、建议 |
| `plans/` | 打算怎么做？ | **还没做完**的带日期方案 | 已完成 / 已放弃的方案 · 长期架构事实 |
| `ROADMAP.md` | 还剩什么没做？为什么不做？ | 唯一开放项清单 + 不做结论 + 待重评表 | 实施细节（链到 plans/decisions）· 已完成条目 |
| `CHANGELOG.md` | 做过什么？ | 已完成条目，一条一行（按年滚动，跨年归档到 `docs/changelog/YYYY.md`） | 开放项 · 展开细节 |

- **非 `docs/` 的子目录 `README.md` 只作局部入口**（管什么、入口命令、本目录硬坑、指向 `docs/reference/` 真相源的链接），不承载长篇架构参考（`--health` 对超 12 KB 的子目录 README 预警）。
- **`plans/` 扁平化、做完即删不归档**：删前严格按三步：① 稳定结论回写常青文档（`reference/` / `decisions/` / `records/`）；② `git grep <文件名>` 改掉全仓引用；③ 删文件并更新 `plans/README.md`。放弃方案同删，「为什么不做」进 ROADMAP 或否决 ADR。

## R2 命名

| 位置 | 格式 | 例 |
|------|------|-----|
| `plans/`、`records/` | `YYYY-MM-DD-<topic>.md` | `2026-08-03-offsite-backup.md` |
| `reference/`、`decisions/`、`runbooks/`、`guides/` | `<topic>.md`，文件名不带日期 | `tailscale-network.md` |

全部小写 kebab-case。常青文档的文件名带日期是 R1 违规信号。

## R3 文首必填字段

所有 `docs/` 文档：H1 标题必须是文件第一行（banner/warning 放 H1 之后）。

| 目录 | 必填字段（脚本强制） | 补充要求（人审） |
|---|---|---|
| `reference/` | `Last updated:` + `Status:` | — |
| `decisions/` | `日期`/`Date` + `状态`/`Status` | Context / Decision / Consequences |
| `plans/` | `日期`/`Date` + `状态`/`Status` + `结论`/`目标` | — |
| `runbooks/` | 触发条件/目标 + 成功判定/验证 + 回滚（恢复类注明豁免） | — |
| `records/` | 日期/时间 + 影响/现象 + 根因 | — |

**改了内容就要改 `Last updated`**（脚本强制）：同时检查工作区未提交内容改动（须更新为当天）与 `git log` 最后一次内容提交日期（只改 `Last updated` 行的提交不算；CI 用 `fetch-depth: 0`）。

## R4 状态标记

`plans/` 与 `decisions/` 的状态行必须以这五个标记之一开头（脚本只查 emoji，后面措辞不限）：

`✅` 做完了 · `🚧` 在做 · `📐` 只有设计 · `⚠️` 部分完成 / 已被取代 · `❌` 没做 / 已取消 / 已退役

`⚠️` 和 `❌` 必须链到取代它的文档，或说明原因。

## R5 每个目录的 README 是完整索引

`reference/` `decisions/` `runbooks/` `guides/` `records/` `plans/` 都必须有 `README.md`，**列出本目录全部文档**且不跨目录索引。`records/README.md` 额外维护「域」列便于按故障域检索。

## R6 唯一真相源

一个事实只在一处维护，别处只链接。已确立的真相源：

| 事实 | 唯一位置 |
|------|---------|
| 服务清单 | [reference/services.md](reference/services.md) |
| Application 清单 | [reference/argocd-app-patterns.md](reference/argocd-app-patterns.md)（CI `SYNC` 对账 `argocd/applications/`） |
| 开放项 / 待办 | [ROADMAP.md](ROADMAP.md) |
| 安全逐层状态 | [reference/security.md](reference/security.md) |
| 凭据地图 | [reference/credentials.md](reference/credentials.md) |
| Mac 舰队架构与实测 | [reference/mac-fleet.md](reference/mac-fleet.md) |
| 脚本索引 | [scripts/README.md](../scripts/README.md)（CI `SYNC` 对账 `scripts/`） |
| 资源实际数值 | `k8s/helm/values/` · `cloud/oracle/values/` · 集群本身；文档只写原则与判据 |

## R7 命令必须可执行

写明执行目录与集群 context（`cd k8s/helm && just …`、`kubectl --context oracle-k3s …`）。过期内容迁走有用结论后**删除**并改掉指向它的链接，不留 `Deprecated` 墓碑（否决 / 退役的 ADR 除外，见 `decisions/README.md`）。

## R8 长度与上下文预算

全部由 `scripts/check-docs.py` 强制：

| 对象 | 上限 | 目的 |
|---|---|---|
| 6 个目录索引行、`ROADMAP.md` 与 `CHANGELOG.md` 表格行 | **≤ 300 字符** | 导航与清单不是正文，细节留进链接文档 |
| 仓库根 `AGENTS.md`（实体，`CLAUDE.md` 等软链到此） | **≤ 8000 字节** | 全局常驻上下文保持精薄，只留跨仓红线与路由表 |
| 子树局部 `*/AGENTS.md`（`k8s/`、`cloud/oracle/`、`vault/`、`macbook/`、`docs/`） | **≤ 3000 字节** | 按目录作用域按需加载，不互相稀释 |
| 项目自有技能壳 `.agents/skills/<name>/SKILL.md`（非 `skills-lock.json` vendored） | **≤ 45 行** | 流程真相源必须留在 `docs/`，壳只留发现入口与硬约束 |

---

入口与阅读顺序见 [docs/README.md](README.md)。
