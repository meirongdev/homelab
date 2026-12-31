# Cloud — 云厂商基础设施

含 **Oracle Cloud** 的 oracle-k3s 集群（承载节点 node0 是 Ampere A1 / ARM64），以及作为 edge agent 加入 oracle-k3s 的公网 VPS
（[vps-1](vps-1/README.md)）。oracle-k3s 承载 ArgoCD 控制面、Loki/Tempo、ZITADEL、LiteLLM 网关和一批公网服务
（名单见 [services.md](../docs/reference/services.md)）。

**目录说明与完整流程都在 [cloud/oracle/README.md](oracle/README.md)**，这里只放两条容易踩的：

- `cloud/oracle/terraform/` 有自己的 `justfile`，刻意不提供 `destroy`。
- ⚠️ 节点不可恢复时照 [runbooks/oracle-k3s-rebuild.md](../docs/runbooks/oracle-k3s-rebuild.md) 走：
  oracle 全部 PVC 是 `local-path`（无冗余、无快照），唯一安全网是 106 上的 restic 夜备。

## 快速上手

```bash
cd cloud/oracle/terraform && just init && just apply   # 预配 VM
# 之后先用 ansible 装 K3s，再 cd cloud/oracle && just bootstrap（Cilium + ESO + 清单 + tunnel）；
# 顺序与前置依赖以 docs/runbooks/oracle-k3s-rebuild.md 为准，别直接照这两行跑
```
