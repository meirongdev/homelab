# calibre-web 电子书同步

> Last updated: 2026-12-31
>
> ☠️ **calibre 全家在 oracle-k3s**，脚本默认 `--context oracle-k3s`。
> 只有一份实现：`scripts/sync-ebooks.sh`；本文是这个流程的真相源，技能壳与 `scripts/README.md` 只留指针。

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
通道）。全部参数跑 `--help`。

☠️ **传输走 `tar | kubectl exec -i`，不是 `kubectl cp`** —— 这不是风格问题：`kubectl cp`
会在非 ASCII 文件名上**退出码 0 却什么都没拷**（实测 1/41 个文件、32% 字节、产出无效 zip），
而书名里中文很常见。传完还逐个比对 sha256（2026-09-08 实测：内容不同 → 非零、
远端缺文件 → 非零、一致 → 0）。别"简化"成 `kubectl cp`。

执行与校验时必须记住的四条边界：

- ⚠️ **去重是启发式的**（文件名推标题 vs DB 标题，忽略 `(author)`/`[tag]` 与尾部 ` - author`）：曾把 11 本里的 5 本误判成重复，`--check` 的输出要人眼过一遍。
- ☠️ **数据库读不到即中止，绝不当成空书库**：没有标题列表 = 去重被绕过 = 整批重复入库，脚本在查询失败或 0 条标题时都会 abort。
- ⚠️ **ingest 目录空不代表传失败**：CWA 入库后会把文件从 ingest 移走，判据看书库 DB 的书数前后对比。
- ⚠️ **大写扩展名（如 `.PDF`）**：本脚本能识别，但 CWA 自己的 ingest 匹配区分大小写；进了 ingest 不识别时在 pod 内改成小写触发新 inotify 事件。

### ☠️ 改这个脚本前先知道：它坏的时候通常不报错

以前踩过的缺陷都只让结果变空或变错，没有一条会报错。改完**必须真跑一轮 `--check`**，看分类数对不对，
`bash -n` 通过不算验证过。

| 别改回去的写法 | 为什么 |
|---|---|
| `load_config` 末尾显式 `return 0` | `sync-ebooks.conf` 不在 git 里；末尾若是 `[[ -f conf ]] && source`，`set -e` 下会在开头静默退出，exit 1、零输出，看着像「没有新书」 |
| 可能失败的调用一律 `… \|\| rc=$?` | 写成 `cmd; rc=$?` 或裸的 `x=$(cmd)`，`set -e` 下第一次传输失败就整个脚本退出，重试和「❌ 失败」计数都不执行 |
| 循环变量都 `local` | 被调函数里没 `local` 的 `f` 会改掉调用方的 `f`，全路径变成 `"epub"`，症状却指向「文件坏了」 |
| Python 校验里不用裸 `except:` | 它会捕获 `SystemExit`，把每本合法 epub 都判成损坏 |
| pod 里先写 `.<名>.part`，算完 sha256 一致才 `mv` 成真名 | 直接解包进 ingest 的话，断流时 tar 照样关闭文件，触发 CWA 的 `inotifywait`，**半截书入库**，重跑又因「已在 ingest」被跳过。`.part` 是 CWA 忽略的扩展名，同目录 rename 是原子的 |
| 本机 tar 带 `COPYFILE_DISABLE=1 --no-xattrs --no-mac-metadata` | macOS tar 会给带隔离 xattr 的文件多塞一个 `._<名>`，**被当成另一本书入库**（标题以 `. ` 开头、作者 Unknown、只有几百字节）。本机 `tar -t` 列不出它，要用 pod 里的 GNU tar 看 |

校验和不符或断流时，`.part` 会被删掉并按 `RETRY_COUNT` 重试，然后继续传下一本。

## K8s CronJob

`cloud/oracle/manifests/personal-services/calibre-ebook-sync.yaml`（CronJob 名
`ebook-sync-monitor`，`personal-services` ns，**oracle-k3s**）— 每 6h 在 pod 内运行健康检查：

- 统计 ingest 堆积
- 查询数据库新增
- 上报磁盘用量
- ingest > 50 文件堆积时标记为失败

该文件由 ArgoCD **`oracle-personal-services`** App（目录源 `cloud/oracle/manifests/personal-services/`，无需登记 `kustomization.yaml`）管理，改动走 GitOps：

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

