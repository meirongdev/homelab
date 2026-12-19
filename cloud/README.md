# Cloud — 云厂商基础设施

含 **Oracle Cloud** 的 oracle-k3s 集群（承载节点 node0 是 Ampere A1 / ARM64），以及作为 edge agent 加入 oracle-k3s 的公网 VPS（[vps-1](vps-1/README.md)）。oracle-k3s 不再只是
「轻量采集端」：2026-08-02 起承载 **ArgoCD 控制面 + Loki/Tempo + ZITADEL**，外加全部
无状态个人服务。

**目录说明与完整流程都在 [cloud/oracle/README.md](oracle/README.md)**，这里只放两条容易踩的：

- `cloud/oracle/terraform/` 有自己的 `justfile`（2026-09-06 前是全仓库唯一用 `make` 的 root）。
- ⚠️ 节点不可恢复时照 [runbooks/oracle-k3s-rebuild.md](../docs/runbooks/oracle-k3s-rebuild.md) 走：
  oracle 全部 PVC 是 `local-path`（无冗余、无快照），唯一安全网是 106 上的 restic 夜备。

## 快速上手

```bash
cd cloud/oracle/terraform && just init && just apply   # 预配 VM
cd cloud/oracle && just bootstrap                       # 装 K3s + Cilium + ESO + tunnel
```
