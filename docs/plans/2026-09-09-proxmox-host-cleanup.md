# Proxmox 宿主层收尾（2026-09-09 体检遗留）

> 日期: 2026-09-09
> 状态: 📐 待拍板（六件互不阻塞，均涉及凭据或策略拍板；ROADMAP #16）
> 结论: 逐项按需推进，不捆绑变更；动 provider 版本或网络基线时单独立变更窗口验证。

## 遗留清单

1. **`pve` 的 Terraform 凭据从 root 密码换专属 API token**：三步操作写在 `proxmox/terraform/provider.tf` 注释里，因涉及新建凭据刻意未自动化。
2. **PVE 管理面加固**：两台宿主 `root@pam` 均未开 TFA，且 PVE 防火墙为空、Web UI 暴露在 LAN；先开 TOTP，再考虑 datacenter 级仅放行 LAN 与 tailnet。
3. **106 `sanoid` 配置与 `vzdump` 保留策略**：`sanoid` 目前为 106 上手工文件、不在 IaC；VM 100 的 `vzdump` 目标落在 `mrstorage` 根数据集、被递归快照钉着 9 份归档而 `keep-last` 写的是 3（见 [storage.md](../reference/storage.md)）。需拍板：单独建数据集并从 sanoid 排除，或显式接受「快照也在保护备份本身」。
4. **`pve` 宿主网络与基线纳入 IaC**：网桥、`10.10.10.1/24` 第二地址、MASQUERADE、apt 源与 token 全是手工配置，重建靠记忆；补一份 `pve-baseline.yaml`（顺带删掉 `/etc/network/interfaces` 注释里的 Wi-Fi 明文密码）。
5. **升级 `bpg/proxmox` provider（0.85.1 → 0.112.x）**：单独升级、不混配置改动；升完以「既有盘的 `discard`/`ssd`/`iothread` 改动能否送达 PVE」做回归验证（0.85.1 实测送不出去，见 `proxmox/terraform/main.tf`）。
6. **106 CPU governor 改 `schedutil`**：当前为 `performance`（`power-optimize.yaml` 拆分前卡在关 AMD Turbo 未跑完）；J4105 空闲封装仅 3.8W，收益小，顺手调整即可。
