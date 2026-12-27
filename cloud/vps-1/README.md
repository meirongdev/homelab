# vps-1 — 公网 VPS

公网 VPS（Ubuntu 26.04，2 vCPU / 2GB，amd64，美西洛杉矶），只经 tailnet 管理，在 tailnet 里是**无 tag 的用户设备**、不通告任何路由。
2026-12-20 起是 **oracle-k3s 的 edge agent**（节点 `vps-1`，带污点，默认不调度业务 pod；约束见 [`playbooks/k3s-agent.yaml`](ansible/playbooks/k3s-agent.yaml) 文件头）。
2026-12-27 起承载轻量 **`sing-box` 出口代理**（仅监听 Tailscale 地址 `:18080`，已通过 Tailscale Node Sharing + `autogroup:shared` 单端口白名单共享给 DGX 所属账户作小流量应急出口）。
公网 IP 不进仓库（`scripts/check-public-ips.py`）：tailnet 连不上时用配方的 `addr` 参数临时给，只在命令行、不落盘。

## 主机运维操作

```bash
cd cloud/vps-1/ansible
just ping
just setup-tailscale           # 已入网：只收敛参数；未入网：打印登录链接，用 meirongdev@ 批准
just sshd-harden               # sshd 只认 key，root 不许用密码
just firewall                  # ufw（入站默认拒绝，只放 22/tcp、41641/udp 与 tailscale0）+ fail2ban 的 sshd jail
just auto-upgrades             # unattended-upgrades：只装 -security，不自动重启
just os-patch                  # 系统补丁预检；apply 装并按需重启 → 验收（流程见 docs/runbooks/os-patching.md）
just users <文件>                # 建普通登录用户 + 写公钥（sudo 逐用户显式开）；放在 gitignored 的 .private/
just verify                    # 只读健康验收：内核是已装最高版本、tailscaled / ufw / fail2ban 正常、无失败 unit、node_exporter 可抓
just node-exporter             # 主机指标：只监听 Tailscale 地址:9100，homelab 的 Prometheus 抓（job node-exporter-vps-1）
just egress-proxy <文件>         # 出口代理：sing-box 仅监听 Tailscale 地址:18080 + 双重私网/SSRF 封禁；凭据放 .private/vps-1-egress-proxy.yaml
just k3s-agent                 # 加入 oracle-k3s 当 edge agent（先读剧本文件头；前置：DaemonSet 排除 edge 的 Git 改动已同步、ACL grant L/M/N 已 apply）
just host-hygiene              # 服务商镜像的残留（eth1 声明让 networking.service 每次开机失败）
```

根目录等价写法：`just vps-ansible <配方>`。升级一律走这些配方，不要在节点上手敲 `apt`。

⚠️ fail2ban 的封禁动作必须显式写 `iptables-multiport`：Ubuntu 26.04 的默认是 nftables，而这台没有 `nft` 命令，
jail 照常启动、`fail2ban-client status` 全绿，第一次真封人才报错。改动后用
`fail2ban-client set sshd banip 203.0.113.9`（文档保留地址）手动封一次再 `unbanip`，别只看 status。

⚠️ `just setup-tailscale true`（reregister）会清掉节点状态当新设备注册，Tailscale IP 随之改变，而它写在
`tailscale/terraform/main.tf` 的 ACL 与 `ansible/inventory/hosts.yaml` 里。

## DGX 侧如何启用与关闭代理（及服务端关停）

> ⚠️ **带宽与信誉边界**：
> - `vps-1` 美国出口 IP 实测信誉干净（Google 搜索 `200` 零 `/sorry/` 验证码，归类为 `clean-*` 高信誉节点，勿挂高频爬虫）；`M5` 经 UDP 直连 `vps-1` 实测约 **`13.1 Mbps`**（1080p YouTube 流畅）。
> - `vps-1` 位于美西，与国内硬 NAT 后的 DGX 走跨太平洋公共 `DERP(lax)`，实测持续速率仅 **`9–25 KB/s`**（白天 ~25 KB/s、晚高峰 ~9–18 KB/s；同期经同一本机端口走国内直连分流为 **`24.2 MB/s`**）。DGX 上仅用于海外 API、网页/搜索、GitHub 元数据或小文件应急，**勿用于拉取数 GB 模型权重或给 `dockerd` 全局拉镜像**。
> ✅ **2026-12-27 已在 `DGX S1`（`100.97.87.120`）与 `DGX S2`（`100.67.164.92`）本机部署 `sing-box v1.14.11`（`linux-arm64`）**：
> - 监听 **`127.0.0.1:18080`**（`sing-box.service`，`MemoryMax=256M` / `GOMEMLIMIT=96MiB`，实占 cgroup 内存约 `11–12 MiB`）；
> - 远端 `dgx-dl` 账密只存在 `/etc/sing-box/config.json`（`0600`，属主 `sing-box`），终端与业务容器**全程零口令**；
> - **防国内网络冲突策略**：规则将海外域名白名单（`huggingface.co` / `hf.co` / `github.com` / `google.com` / `youtube.com` / `openai.com` / `anthropic.com` 等）排在 `ip_is_private` 之前直发 `vps1-us`（`connect_timeout: 15s`，防跨洋 DERP 冷启超时且不经本地 DNS 解析），其余所有国内站点、国内镜像源、回环、双机 `192.168.200.0/24` 与 Tailscale 网段一律走 `final: direct` 直连。

### 1. DGX 交互终端启用与关闭（已预装 `/etc/dgx-proxy.sh`）

不会自动写入 `.bashrc`（零侵入现有登录环境），按需开关：

- **当前会话启用**：
  ```bash
  source /etc/dgx-proxy.sh && proxy_on
  curl -I https://huggingface.co
  ```
- **仅单条命令启用（不改环境变量）**：
  ```bash
  curl -x http://127.0.0.1:18080 -fsSL https://api.github.com/zen
  ```
- **关闭代理**：
  ```bash
  proxy_off
  ```
  或直接退出当前 SSH 会话；核对 `env | grep -i '_proxy='` 无输出即已恢复纯直连。

### 2. DGX 上的单个业务服务对外请求（Docker 容器 / systemd）

只给**确实需要访问海外接口**的单个服务挂载已预置的无密文件 `/etc/dgx-proxy.env`（内容为 `HTTP_PROXY`/`HTTPS_PROXY=http://127.0.0.1:18080` + 内网/Tailscale `NO_PROXY`；**不要加给 `dsv41` 推理容器、`spark-dashboard`、`node-exporter` 或当前阶段的 `dockerd`**）：

- **Docker 容器**（`network_mode: host`）：在对应 service 加 `env_file: [/etc/dgx-proxy.env]`；关闭即去掉该行重建容器。
- **systemd 服务**：在 `/etc/systemd/system/<服务名>.service.d/proxy.conf` 写 `[Service]` + `EnvironmentFile=/etc/dgx-proxy.env` 后重载重启；关闭即删该文件重启。
- **Node.js 服务提醒**：Python / Go / `curl` / `git` 自动读 `HTTPS_PROXY`，Node 原生 `fetch`（`undici`）需额外加 `NODE_USE_ENV_PROXY=1`。
- **扩充海外白名单域名**：编辑 DGX 上 `/etc/sing-box/config.json` 的 `domain_suffix` → `sudo -u sing-box /usr/local/bin/sing-box check -c /etc/sing-box/config.json` → `sudo systemctl restart sing-box.service`。
- **DGX 所属账户下的个人电脑/手机浏览上网**：保持 Tailscale 在线即可访问 `100.127.205.116:18080`（浏览器 ZeroOmega **须选 `HTTP` 协议**填账密，勿选 Chrome 不支持认证的 SOCKS5；全机分流可用 Clash Verge Rev / Mihomo Party / Shadowrocket 并把 `100.64.0.0/10` 设直连；流畅看视频取决于该设备能否与 `vps-1:41641` 打通 UDP 直连）。

### 3. 停用本机服务或从服务端一键撤权

- **在 DGX 上停掉本机 `sing-box` 服务**：
  ```bash
  sudo systemctl disable --now sing-box.service
  ```
- **在 `vps-1` 上临时停用出口服务（保留共享关系）**：
  ```bash
  ssh -i ~/.ssh/vgio root@100.127.205.116 'systemctl stop sing-box.service'
  # 恢复：systemctl start sing-box.service
  ```
- **彻底撤销跨账户访问（秒级生效）**：
  1. Tailscale 控制台 → **Machines** → `vps-1` → **Share...** → 移除外部共享账户；
  2. 在 [`tailscale/terraform/main.tf`](../../tailscale/terraform/main.tf) 删掉 grant O（`autogroup:shared → vps-1 tcp:18080`），执行 `cd tailscale/terraform && just validate && just apply`。

## 真相源

- 出口代理池整体架构与演进方案：[docs/plans/2026-12-20-multi-country-egress-proxy-pool.md](../../docs/plans/2026-12-20-multi-country-egress-proxy-pool.md)
- Tailscale 入网、ACL 与无 tag 的取舍：[docs/reference/tailscale-network.md](../../docs/reference/tailscale-network.md)
- sshd 加固与 edge 信任边界：[docs/reference/security.md](../../docs/reference/security.md)
