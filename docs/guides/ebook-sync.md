# calibre-web 电子书同步

> Last updated: 2026-12-18
>
> ☠️ **calibre 全家在 oracle-k3s**（2026-08-03 迁走），脚本默认 `--context oracle-k3s`；
> 别按「homelab 的书库」去规划。本文是这个流程的真相源，`scripts/README.md` 不再复制它。
> ✅ **2026-09-08 起只有一份实现**：`scripts/sync-ebooks.sh`。原先并存的
> `.claude/skills/sync-ebooks/scripts/sync_ebooks.py` 已删除，它的超时、Running 过滤、
> 全参数化与"失败带原因"都并进了 bash；技能壳只留指针。

自动将本地电子书同步到 calibre-web（ingest 目录 + 入库校验）。

## 快速开始

```bash
# 检查 ~/Downloads/books 中的新书
./scripts/sync-ebooks.sh --check

# 上传新书
./scripts/sync-ebooks.sh --upload
```

## 脚本

`scripts/sync-ebooks.sh` — 本地运行，把文件传到 calibre-web 的 ingest 目录（**唯一**传输
通道；NFS 直传路径已随书库迁 `local-path` 于 2026-07-12 删除）。全部参数跑 `--help`。

☠️ **传输走 `tar | kubectl exec -i`，不是 `kubectl cp`** —— 这不是风格问题：`kubectl cp`
会在非 ASCII 文件名上**退出码 0 却什么都没拷**（实测 1/41 个文件、32% 字节、产出无效 zip），
而书名里中文很常见。传完还逐个比对 sha256（2026-09-08 实测：内容不同 → 非零、
远端缺文件 → 非零、一致 → 0）。别"简化"成 `kubectl cp`。

执行与校验时必须记住的四条边界：

- ⚠️ **去重是启发式的**（文件名推标题 vs DB 标题，忽略 `(author)`/`[tag]` 与尾部 ` - author`）：曾把 11 本里的 5 本误判成重复，`--check` 的输出要人眼过一遍。
- ☠️ **数据库读不到即中止，绝不当成空书库**：没有标题列表 = 去重被绕过 = 整批重复入库，脚本在查询失败或 0 条标题时都会 abort。
- ⚠️ **ingest 目录空不代表传失败**：CWA 入库后会把文件从 ingest 移走，判据看书库 DB 的书数前后对比。
- ⚠️ **大写扩展名（如 `.PDF`）**：本脚本能识别，但 CWA 自己的 ingest 匹配区分大小写；进了 ingest 不识别时在 pod 内改成小写触发新 inotify 事件。

### ☠️ 2026-09-08 修掉的三个先前缺陷（都是静默的）

合并两份实现时才发现这个脚本**此前根本跑不通**，而四条 `just sync-ebooks*` 配方
一直在空转、没人发现：

| 缺陷 | 症状 | 判据 |
|---|---|---|
| `load_config` 末尾是 `[[ -f conf ]] && source`，配置文件不存在时返回 1 | `set -e` 下**在 main 第二行静默退出**，exit 1、零输出，看着像"没有新书" | `sync-ebooks.conf` 从来不在 git 里 → 任何全新克隆都中招 |
| `validate_epub` 把 `sys.exit(0)` 放在 `try` 里配裸 `except:` | 裸 except 捕获 `SystemExit`，把成功转成失败 → **每本合法 epub 都判"损坏"**，一本都传不上 | 看着像"下载的书全坏了" |
| `is_ebook` 的循环变量 `f` 没 `local`，而调用方 `do_check` 的循环变量也叫 `f` | 一返回 `$f` 就从全路径变成 `"epub"` → 校验报文件不存在；侥幸过关的会把字面量 `epub` 写进 pending.txt | 症状指向"文件坏了"，与真因无关 |

三条共同点：**没有任何一条会报错**，都只是让结果变空或变错。所以改这个脚本后
必须真跑一轮 `--check` 看分类数对不对，`bash -n` 通过不算验证过。

### ☠️ 2026-11-26 修掉的三个缺陷（一个静默中止、两个往书库里塞坏条目）

| 缺陷 | 症状 | 判据 |
|---|---|---|
| 远端 `tar -C ingest -xf -` **直接解包进 ingest** | 断流时 tar 照样关闭文件 → CWA 的 `inotifywait -e close_write` 照样触发 → **半截书入库**；重跑时它又因「已在 ingest」被跳过 | 断流后 ingest 里留下的是**同名、但比原文件小**的半截文件；书库里清出过的截断书就是这个形状 |
| `upload_and_verify …; rc=$?` 与 `remote_output=$(…)` 在 `set -e` 下是裸命令 | **第一次传输失败就整个脚本 exit 1、零输出**，重试循环和「❌ 失败」计数从没执行过 | 一批书传到中途有一本断流，脚本就静默退出，后面的全没传，输出里也没有失败行 |
| 本机 tar 没加 `COPYFILE_DISABLE=1 --no-xattrs` | macOS tar 给带隔离/来源 xattr 的下载文件多塞一个 `._<名>` AppleDouble 成员，被解进 ingest **当成另一本书入库** | 书库里出现标题以 `. ` 开头、作者 Unknown、只有几百字节的条目。**本机 `tar -t` 列不出 `._` 成员**（macOS tar 读包时把它并回原文件），要用 pod 里的 GNU tar 看 |

现在的做法：本机 tar 一律带 `COPYFILE_DISABLE=1 --no-xattrs --no-mac-metadata`；pod 里先写 `.<名>.part`（CWA `ingest_processor` 内置忽略 `.part` 扩展名、也不删它），
在 pod 内算 sha256 与本地比对，**一致才 `mv` 成真名**（同目录 rename 原子，触发 `moved_to`）；
不一致或断流就删掉 `.part`、按 `RETRY_COUNT` 重试。调用处一律 `|| rc=$?`。
验收（2026-11-26，对 pod 内临时目录）：正常 → rc=0 且只有真名文件；校验和不符 → rc=2、目录为空；
人为截断流 → rc=1、目录为空，且脚本继续跑下一本。

## K8s CronJob

⚠️ **calibre 全家 2026-08-03 迁到 oracle-k3s**，这个 CronJob 跟着走了：清单与集群都变了。

`cloud/oracle/manifests/personal-services/calibre-ebook-sync.yaml`（CronJob 名
`ebook-sync-monitor`，`personal-services` ns，**oracle-k3s**）— 每 6h 在 pod 内运行健康检查：

- 统计 ingest 堆积
- 查询数据库新增
- 上报磁盘用量
- ingest > 50 文件堆积时标记为失败

该文件由 ArgoCD **`oracle-personal-services`** App（目录源 `cloud/oracle/manifests/personal-services/`，2026-09-08 从 `oracle-k3s` 拆出，无需再登记 `kustomization.yaml`）管理，改动走 GitOps：

```bash
git add cloud/oracle/manifests/personal-services/calibre-ebook-sync.yaml
git commit -m "chore(calibre): 更新 ebook-sync 监控"
git push   # ArgoCD 3 分钟内自动同步

kubectl --context oracle-k3s -n personal-services get cronjob ebook-sync-monitor
```

⚠️ **不要手动 `kubectl apply`**：该目录归 `oracle-personal-services` App（prune+selfHeal+SSA），手动应用会被 ArgoCD 改回去。
⚠️ **别搞混同名脚本**：本文件内嵌的 `sync-ebooks.sh` 是 CronJob 在 pod 内跑的健康检查，与本机传输脚本 `scripts/sync-ebooks.sh` 是两个完全不同的脚本。

## 传输流程

```
本机 ~/Downloads/books/ ──(tar | kubectl exec -i)──→ pod /cwa-book-ingest/.<名>.part ──(pod 内 sha256 一致才 mv)──→ /cwa-book-ingest/<名> ──→ calibre-web 自动入库
```

## 去重

同一本书常以不同标题/格式反复入库（`:` 被文件名清洗成 `_`、副标题有无、EPUB 和 PDF 各一条）。

```bash
cd k8s/helm
just cleanup-calibre-dry-run      # 先看判定：谁保留、谁删除、哪些格式会合并
just cleanup-calibre-duplicates   # 交互确认后执行（会先校验 metadata.db 备份）
just cleanup-logs                 # 历史清理记录
```

`scripts/cleanup-duplicates.py` 做归一化标题匹配（不是完全同名）、把同一本书的 EPUB/PDF
合并成一个条目、用 pod 内的 `calibredb` 删除（会清 link 表，书移入 `.caltrash`，14 天可恢复）。

☠️ **「14 天可恢复」的前提是 `calibredb remove <id>` 不带 `--permanent`**。带上了就直接删书文件、
不进 `.caltrash`，上面那句承诺当场失效（2026-09-07 手删 3 条时踩到：`.caltrash` 里查无此书，
只能走 restic 夜备恢复整个书库目录，而 restic 是**整库回滚**粒度，捞单本书要把快照 restore 到别处再挑）。
手动删书请走 `just cleanup-calibre-duplicates`；真要手敲 `calibredb remove`，先确认不带 `--permanent`，
并且删前把 `id`/`title`/`pubdate` 打出来核对一遍——`remove` 是连目录一起删，写错 id 毁的是书不是行。

☠️ **两条只能靠人看的**：Manning `MEAP` 是预售草稿，要输给无版本标记的正式版（哪怕草稿文件大得多）；
`... Workbook` 这类配套分册标题前缀与主书完全一致，会被模糊匹配判成重复。
判据别只盯 pubdate：**「新下载的那本」完全可能就是草稿**，库里那条反而是成品（2026-09-07：
本地 `Grokking Machine Learning, Second Edition (MEAP v3)` 的 `toc.ncx` 只到第 10 章，
而库里那条尾号 513 页的 2021 年 PDF 是完整第 1 版——按「新版覆盖旧版」删旧的就亏了）。
数一下 TOC 章数 / 页数再决定删谁。
判定依据与踩坑全文 → [records/2026-08-18-calibre-dedup-stale-paths.md](../records/2026-08-18-calibre-dedup-stale-paths.md)。

## 元数据补全

导进来的书元数据往往不全（书名是文件名、无简介无标签、作者 Unknown）。
补全走 [calibre-metadata-enrichment.md](calibre-metadata-enrichment.md)：
四层手段、各自实测产出率、以及什么时候该停。

