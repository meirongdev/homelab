---
name: sync-ebooks
description: Sync local ebook files into the homelab calibre-web (cwa) ingest folder running on Kubernetes — validates integrity, de-dupes against the library, transfers into the pod with sha256 verification, and keeps a backup. Use when the user wants to sync/upload/import ebooks or books into calibre-web, or mentions calibre ingest, "同步电子书", "上传电子书到 calibre", or the book.meirong.dev library.
---

# Sync ebooks → calibre-web

**本文是技能入口壳，不是流程真相源。改流程请改 [docs/guides/ebook-sync.md](../../../docs/guides/ebook-sync.md)，不要改本文件。**
唯一传输实现：`scripts/sync-ebooks.sh`（默认目标 `oracle-k3s` 的 calibre-web，完整参数看 `--help`）。

## 快速命令

```bash
./scripts/sync-ebooks.sh --check     # 只分类与启发式去重，不传
./scripts/sync-ebooks.sh --upload    # 交互确认后传输并逐个校验 sha256
```

## 必须守住的约束

- ☠️ **传输必须走 `tar | kubectl exec -i` + pod 内 sha256 校验后再原子 `mv`**，严禁改用 `kubectl cp`（非 ASCII 文件名会静默丢文件）。
- ☠️ **数据库读不到即中止**：绝不当空书库跳过查重；`--check` 启发式去重结果须人眼核对。
- ⚠️ **判据看 DB 书数前后对比**：CWA 入库后会清空 ingest 目录；大写后缀（`.PDF`）在 CWA 内区分大小写。
- ⚠️ 别混淆 `scripts/sync-ebooks.sh`（本机上传）、CronJob `ebook-sync-monitor`（pod 内健康检查）与 `scripts/cleanup-duplicates.py`（库内去重）。
