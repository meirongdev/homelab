---
name: add-service
description: Add a new service to the homelab. Creates the K8s manifest, gateway HTTPRoute, homepage entry, and Uptime Kuma monitor. DNS is automatic (external-dns). Use when the user wants to deploy a new application or self-hosted service.
argument-hint: [service-name]
allowed-tools: Read, Edit, Write, Glob, Grep, Bash(kubectl *), Bash(dig *), Bash(curl *), Bash(cd /Users/matthew/projects/homelab && git *)
---

# Add New Homelab Service: $ARGUMENTS

**本文是技能入口壳，不是流程真相源。**完整 SOP 在
[docs/runbooks/add-service.md](../../../docs/runbooks/add-service.md) —— 先完整读它，再按步骤 1–8 执行。

☠️ **改流程改 runbook，不要改本文件**（由 `scripts/check-docs.py` 强制壳行数 ≤ 45 行，避免脱离 R1/R3/R5/R8 护栏）。

执行时最易漏的四条：

- **新子域名不动 DNS**：写 `HTTPRoute` 即自动建 DNS，不要改 `cloudflare/terraform`。
- **落点与目录源**：homelab 与 oracle 的业务目录（如 `personal-services/`）都是目录源，不用登记；只有 `oracle-k3s` 根树目录（`base/`、`databases/`、`homepage/` 等）、`monitoring/` 与 `calibre-metadata/` 要登记进对应 `kustomization.yaml`（见 `cloud/oracle/manifests/README.md`）。
- **CI 护栏**：新 PVC 必进 restic 备份白名单（H4）· 新 ns 必写 PSA 等级（H5）· ESO 引用的 SA 同文件带 `eso-token-<sa>` Role（H6）。
- **验收**：提交前跑 `just check`；线上看 `HTTPRoute` 的 `ResolvedRefs=True`，不看旧域名。
