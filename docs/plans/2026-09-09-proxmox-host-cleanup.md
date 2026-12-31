# Proxmox 宿主层收尾（2026-09-09 体检遗留）

> 日期: 2026-09-09
> 状态: 📐 待拍板（六件互不阻塞，均涉及凭据或策略拍板；ROADMAP #16）
> 结论: 逐项按需推进，不捆绑变更；动 provider 版本或网络基线时单独立变更窗口验证。

## 遗留清单

1. **`pve` 的 Terraform 凭据从 root 密码换专属 API token**：三步操作写在 `proxmox/terraform/provider.tf` 注释里，因涉及新建凭据刻意未自动化。
2. **PVE 管理面加固**：登录二次验证（TOTP）与 datacenter 级防火墙基线（仅放行 LAN 与 tailnet），先做前者。
3. **106 `sanoid` 配置与 `vzdump` 保留策略**：`sanoid` 目前为 106 上手工文件、不在 IaC；VM 100 的 `vzdump` 目标落在 `mrstorage` 根数据集、被递归快照钉着，实际留存份数比 `keep-last` 多（见 [storage.md](../reference/storage.md)）。需拍板：单独建数据集并从 sanoid 排除，或显式接受「快照也在保护备份本身」。
4. **`pve` 宿主网络与基线纳入 IaC**：`pve-network.yaml` 已管 `/etc/hosts`、USB 上行网卡的挂回与看门狗、NAT 后 VM 的 NFS 限制；网桥本身、`10.10.10.1/24` 第二地址、MASQUERADE、apt 源与 token 仍是手工配置，重建靠记忆。补一份 `pve-baseline.yaml`，并顺手清理 `/etc/network/interfaces` 里的旧注释。
5. **升级 `bpg/proxmox` provider（钉在 0.85.1，已落后上游很多）**：目标版本现查；单独升级、不混配置改动；升完以「既有盘的 `discard`/`ssd`/`iothread` 改动能否送达 PVE」做回归验证（0.85.1 实测送不出去，见 `proxmox/terraform/main.tf`）。
6. **106 CPU governor 改 `schedutil`**：当前为 `performance`（`power-optimize.yaml` 拆分前卡在关 AMD Turbo 未跑完）；J4105 空闲封装仅 3.8W，收益小，顺手调整即可。
