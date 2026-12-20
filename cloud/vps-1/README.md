# vps-1 — 公网 VPS

公网 VPS（Ubuntu 26.04，2 vCPU / 2GB，amd64），只经 tailnet 管理，在 tailnet 里是**无 tag 的用户设备**、不通告任何路由。
2026-12-20 起是 **oracle-k3s 的 edge agent**（节点 `vps-1`，带污点，默认不调度业务 pod；约束见 [`playbooks/k3s-agent.yaml`](ansible/playbooks/k3s-agent.yaml) 文件头）。
公网 IP 不进仓库（`scripts/check-public-ips.py`）：tailnet 连不上时用配方的 `addr` 参数临时给，只在命令行、不落盘。

## 操作

```bash
cd cloud/vps-1/ansible
just ping
just setup-tailscale   # 已入网：只收敛参数；未入网：打印登录链接，用 meirongdev@ 批准
just sshd-harden       # sshd 只认 key，root 不许用密码
just firewall          # ufw（入站默认拒绝，只放 22/tcp、41641/udp 与 tailscale0）+ fail2ban 的 sshd jail
just auto-upgrades     # unattended-upgrades：只装 -security，不自动重启
just os-patch          # 系统补丁预检；apply 装并按需重启 → 验收（流程见 docs/runbooks/os-patching.md）
just users <文件>        # 建普通登录用户 + 写公钥（sudo 逐用户显式开）；用户名与公钥放被 gitignore 的 .private/ 变量文件，不进仓库（格式见 playbooks/users.yaml 文件头）
just verify            # 只读健康验收：内核是已装最高版本、tailscaled / ufw / fail2ban 正常、无失败 unit、node_exporter 可抓
just node-exporter     # 主机指标：只监听 Tailscale 地址:9100，homelab 的 Prometheus 抓（job node-exporter-vps-1）
just k3s-agent         # 加入 oracle-k3s 当 edge agent（先读剧本文件头；前置：DaemonSet 排除 edge 的 Git 改动已同步、ACL grant L/M/N 已 apply）
just host-hygiene      # 服务商镜像的残留（eth1 声明让 networking.service 每次开机失败）
```

根目录等价写法：`just vps-ansible <配方>`。升级一律走这些配方，不要在节点上手敲 `apt`。

⚠️ fail2ban 的封禁动作必须显式写 `iptables-multiport`：Ubuntu 26.04 的默认是 nftables，而这台没有 `nft` 命令，
jail 照常启动、`fail2ban-client status` 全绿，第一次真封人才报错。改动后用
`fail2ban-client set sshd banip 203.0.113.9`（文档保留地址）手动封一次再 `unbanip`，别只看 status。

⚠️ `just setup-tailscale true`（reregister）会清掉节点状态当新设备注册，Tailscale IP 随之改变，而它写在
`tailscale/terraform/main.tf` 的 ACL 与 `ansible/inventory/hosts.yaml` 里。

## 真相源

- Tailscale 入网、ACL 与无 tag 的取舍：[docs/reference/tailscale-network.md](../../docs/reference/tailscale-network.md)
- sshd 加固：[docs/reference/security.md](../../docs/reference/security.md)「主机 SSH 与防火墙」
