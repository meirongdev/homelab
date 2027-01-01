# vps-1 — 公网 VPS

公网 VPS（Ubuntu 26.04，2 vCPU / 2GB，amd64，美西洛杉矶），只经 tailnet 管理，在 tailnet 里是**无 tag 的用户设备**、不通告任何路由。
2026-12-20 起是 **oracle-k3s 的 edge agent**（节点 `vps-1`，带污点，默认不调度业务 pod；约束见 [`playbooks/k3s-agent.yaml`](ansible/playbooks/k3s-agent.yaml) 文件头）。
2026-12-27 起承载 DGX 的主用出口 **`vps1-us`**（宿主 `sing-box`：公网 `:443` VLESS + Reality，tailnet `:18080` mixed + 账密）；
现状、DGX 侧用法、主备切换与撤权见 [docs/reference/egress-proxy.md](../../docs/reference/egress-proxy.md)。
公网 IP 不进仓库（`scripts/check-public-ips.py`）：tailnet 连不上时用配方的 `addr` 参数临时给，只在命令行、不落盘。

## 主机运维操作

```bash
cd cloud/vps-1/ansible
just ping
just setup-tailscale           # 已入网：只收敛参数；未入网：打印登录链接，用 meirongdev@ 批准
just sshd-harden               # sshd 只认 key，root 不许用密码
just firewall                  # ufw（入站默认拒绝，只放 22/tcp、41641/udp 与 tailscale0；443/tcp 由 egress-proxy 剧本按需放行）+ fail2ban 的 sshd jail
just auto-upgrades             # unattended-upgrades：只装 -security，不自动重启
just os-patch                  # 系统补丁预检；apply 装并按需重启 → 验收（流程见 docs/runbooks/os-patching.md）
just users <文件>                # 建普通登录用户 + 写公钥（sudo 逐用户显式开）；放在 gitignored 的 .private/
just verify                    # 只读健康验收：内核是已装最高版本、tailscaled / ufw / fail2ban 正常、无失败 unit、node_exporter 可抓
just node-exporter             # 主机指标：只监听 Tailscale 地址:9100，homelab 的 Prometheus 抓（job node-exporter-vps-1）
just host-security             # 宿主安全监控：补丁状态 / Lynis 采集器 + auditd（与其余五台共用 security/host/；先跑 node-exporter 与 host-hygiene）
just egress-proxy <文件>         # 出口代理 sing-box；<文件> 用绝对路径（配方在本目录执行），凭据放 .private/vps-1-egress-proxy.yaml
just k3s-agent                 # 加入 oracle-k3s 当 edge agent（先读剧本文件头；前置：DaemonSet 排除 edge 的 Git 改动已同步、ACL grant L/M/N 已 apply）
just host-hygiene              # 服务商镜像的残留（eth1 声明、内核参数 audit=0）；默认不重启，-e host_hygiene_reboot=true 才重启
```

根目录等价写法：`just vps-ansible <配方>`。升级一律走这些配方，不要在节点上手敲 `apt`。

⚠️ fail2ban 的封禁动作必须显式写 `iptables-multiport`：Ubuntu 26.04 的默认是 nftables，而这台没有 `nft` 命令，
jail 照常启动、`fail2ban-client status` 全绿，第一次真封人才报错。改动后用
`fail2ban-client set sshd banip 203.0.113.9`（文档保留地址）手动封一次再 `unbanip`，别只看 status。

⚠️ `just setup-tailscale true`（reregister）会清掉节点状态当新设备注册，Tailscale IP 随之改变，而它写在
`tailscale/terraform/main.tf` 的 ACL 与 `ansible/inventory/hosts.yaml` 里。

⚠️ `just egress-proxy` 在 unit、配置或二进制有变化时会重启 `sing-box`，DGX 的主出口断几秒：先在仓库根跑
`just vps-ansible egress-proxy "$(pwd)/.private/vps-1-egress-proxy.yaml" --check --diff` 看差异（剧本末尾的实测验收在 check 模式下跳过）。

⚠️ 换公网 IP（重装、换机房）后，两台 DGX 配置里 `vps1-us` 的 `server` 要同步改（[egress-proxy.md §2](../../docs/reference/egress-proxy.md#2-dgx-本机客户端)）。

## 真相源

- 出口代理现状、DGX 侧用法、监控与撤权：[docs/reference/egress-proxy.md](../../docs/reference/egress-proxy.md)
- Tailscale 入网、ACL 与无 tag 的取舍：[docs/reference/tailscale-network.md](../../docs/reference/tailscale-network.md)
- sshd 加固与 edge 信任边界：[docs/reference/security.md](../../docs/reference/security.md)
- 多国出口池的未完成部分（集群网关、Mac 本机客户端）：[docs/plans/2026-12-20-multi-country-egress-proxy-pool.md](../../docs/plans/2026-12-20-multi-country-egress-proxy-pool.md)
