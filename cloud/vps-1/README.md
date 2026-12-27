# vps-1 — 公网 VPS

公网 VPS（Ubuntu 26.04，2 vCPU / 2GB，amd64，美西洛杉矶），只经 tailnet 管理，在 tailnet 里是**无 tag 的用户设备**、不通告任何路由。
2026-12-20 起是 **oracle-k3s 的 edge agent**（节点 `vps-1`，带污点，默认不调度业务 pod；约束见 [`playbooks/k3s-agent.yaml`](ansible/playbooks/k3s-agent.yaml) 文件头）。
2026-12-27 起承载轻量 **`sing-box` 出口代理**：Tailnet 内 `:18080`（`mixed`，已共享给 DGX 所属账户）+ 公网 `:443`（`VLESS + Reality`，供 `DGX S1/S2` 绕开 Tailscale 公共 DERP 满速直连，同样受双重私网/SSRF 封禁）。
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
just egress-proxy <文件>         # 出口代理：sing-box（Tailscale :18080 + 可选公网 :443 Reality + 双重私网/SSRF 封禁）；凭据放 .private/vps-1-egress-proxy.yaml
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
> - `vps-1` 美国出口 IP 实测信誉干净（Google 搜索 `200` 零 `/sorry/` 验证码，归类为 `clean-*` 高信誉节点，勿挂高频爬虫）；`M5` 经 Tailscale UDP 直连 `vps-1:18080` 实测约 **`13.1 Mbps`**（1080p YouTube 流畅）。
> - **DGX 现行主通道为公网 `VLESS + Reality`（`:443`）直连**：彻底绕开 Tailscale 公共 `DERP(lax)`（旧 Tailscale 路径白天 ~25 KB/s、晚高峰 9–18 KB/s），两台 DGX 晚高峰实测单流达 **`3.1–6.0 MiB/s`（`26–50.7 Mbps`）**（同期经同一本机端口走国内直连分流为 **`24.2 MB/s`**），日常拉 HuggingFace / GitHub / 搜索均流畅。
> - ⚠️ 若日后 `vps-1` 再次更换公网 IP，需同步更新两台 DGX `/etc/sing-box/config.json` 中的 `server` 字段（或绑定灰云 DNS-only 域名，**严禁**挂 Cloudflare 橙云）。
> ✅ **2026-12-27 已在 `DGX S1`（`100.97.87.120`）与 `DGX S2`（`100.67.164.92`）本机部署 `sing-box v1.14.11`（`linux-arm64`）双出口节点**（主用美国洛杉矶 `vps1-us` + 备用日本大阪 `oracle-jp`，后者由 GitOps `oracle-egress-proxy` 托管，见 [ADR](../../docs/decisions/oracle-egress-proxy-inbound-443.md)；**不做测速自动切换**，走显式 `selector`）：
> - 监听三个仅本机回环端口（`sing-box.service`，`MemoryMax=256M` / `GOMEMLIMIT=96MiB`，实占 cgroup 内存约 `15–21 MiB`）外加回环管理口 `127.0.0.1:19090`：
>   - **`127.0.0.1:18080`（默认）**：海外域名白名单走 `selector`（默认固定 `vps1-us`，备用 `oracle-jp` 可通过 `proxy_switch jp` / `proxy_switch us` 免重启热切，服务重启后回到 `vps1-us`），国内站点与私网全部直连；
>   - **`127.0.0.1:18081`**：固定走备用日本大阪 `oracle-jp`（Google `0.93s` 无验证码、25 MiB 晚高峰实测 `3.21 MB/s`）；
>   - **`127.0.0.1:18082`**：固定走主用美国洛杉矶 `vps1-us`（25 MiB 晚高峰实测 `6.04 MiB/s`）。
> - 远端 Reality UUID / 公钥只存在 `/etc/sing-box/config.json`（`0600`，属主 `sing-box`），终端与业务容器**全程零口令**；
> - **防国内网络冲突策略**：`:18080` 规则将海外域名白名单（`huggingface.co` / `hf.co` / `github.com` / `google.com` / `youtube.com` / `openai.com` / `anthropic.com` 等）排在 `ip_is_private` 之前直发 `overseas`（不经本地 DNS 解析），其余所有国内站点、国内镜像源、回环、双机 `192.168.200.0/24` 与 Tailscale 网段一律走 `final: direct` 直连。

### 1. DGX 交互终端启用与关闭（已预装 `/etc/dgx-proxy.sh`）

不会自动写入 `.bashrc`（零侵入现有登录环境），按需开关：

- **当前会话启用与主备切换**：
  ```bash
  source /etc/dgx-proxy.sh && proxy_on        # 默认 :18080（海外默认走 US，国内直连）
  source /etc/dgx-proxy.sh && proxy_on jp     # 可选 :18081（当前会话固定走备用 JP）
  source /etc/dgx-proxy.sh && proxy_on us     # 可选 :18082（当前会话固定走 US）
  proxy_switch jp                             # 将本机 :18080 热切到备用 JP（不重启，供全机终端/容器）
  proxy_switch us                             # 切回默认 US
  proxy_status                                # 查看 :18080 当前生效出口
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
