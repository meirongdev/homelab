# vps-1 — 公网 VPS

公网 VPS（Ubuntu 26.04，2 vCPU / 2GB，amd64，美西洛杉矶），只经 tailnet 管理，在 tailnet 里是**无 tag 的用户设备**、不通告任何路由。
2026-12-20 起是 **oracle-k3s 的 edge agent**（节点 `vps-1`，带污点，默认不调度业务 pod；约束见 [`playbooks/k3s-agent.yaml`](ansible/playbooks/k3s-agent.yaml) 文件头）。
2026-12-27 起承载轻量 **`sing-box` 出口代理**（仅监听 Tailscale 地址 `:18080`，已通过 Tailscale Node Sharing + `autogroup:shared` 单端口白名单共享给 DGX 所属账户作小流量应急下载出口）。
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

> ⚠️ **容量与场景边界**：`vps-1` 位于美西，与国内硬 NAT 后的 DGX 无法建立 UDP 直连，流量走跨太平洋公共 `DERP(lax)`，**实测持续下载吞吐约 `22–25 KB/s`**。仅用于拉取配置文件、GitHub API / 小脚本、轻量包或连通性应急，**切勿用于下载数 GB 的 HuggingFace 模型权重**。
> ☠️ **严禁把代理变量写进 DGX 的全局 `/etc/environment` 或常驻无 `NO_PROXY` 的 `.bashrc`**：缺 `NO_PROXY` 会把本机 `:8000`/`:8001` 推理请求和双机 `192.168.200.0/24` 背靠背通信误送进代理并被 `502` 拒绝。

### 1. 首次准备（在 DGX 上落一份 `0600` 凭据配置，避免口令进命令行 `ps`）

凭据真值在控制机 `M5` 的 `.private/vps-1-egress-proxy.yaml`（`username: dgx-dl`）。在 DGX 登录用户下创建 `~/.config/vps1-proxy.env`（权限 `0600`）：

```bash
install -d -m 700 ~/.config
umask 077
cat > ~/.config/vps1-proxy.env <<'EOF'
# 按需 source 启用，勿自动挂进登录启动项；<PASSWORD> 填 .private/vps-1-egress-proxy.yaml 中 dgx-dl 的口令
_VPS1_PROXY_URL="http://dgx-dl:<PASSWORD>@100.127.205.116:18080"

proxy_on() {
  export HTTP_PROXY="$_VPS1_PROXY_URL"
  export HTTPS_PROXY="$_VPS1_PROXY_URL"
  export http_proxy="$_VPS1_PROXY_URL"
  export https_proxy="$_VPS1_PROXY_URL"
  # 必须保留回环、局域网、双机背靠背网段与 Tailscale 网段直连
  export NO_PROXY="localhost,127.0.0.1,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,100.64.0.0/10"
  export no_proxy="$NO_PROXY"
  echo "proxy enabled -> 100.127.205.116:18080"
}

proxy_off() {
  unset HTTP_PROXY HTTPS_PROXY ALL_PROXY http_proxy https_proxy all_proxy
  echo "proxy disabled (direct connection restored)"
}
EOF
```

### 2. 在 DGX 上启用代理

- **方式 A（推荐，只在当前终端临时开启）**：
  ```bash
  source ~/.config/vps1-proxy.env && proxy_on
  curl -I https://huggingface.co
  ```
- **方式 B（仅对单条 `curl` 命令生效，不污染当前 shell 环境）**：
  写一份 `0600` 的 `~/.config/vps1-proxy.curlrc`（内容两行：`proxy = "http://100.127.205.116:18080"` 与 `proxy-user = "dgx-dl:<PASSWORD>"`），按需调用：
  ```bash
  curl -K ~/.config/vps1-proxy.curlrc -fsSL https://api.github.com/zen
  ```

### 3. 在 DGX 上关闭代理

- 在启用过 `proxy_on` 的终端执行：
  ```bash
  proxy_off
  ```
  或直接关闭该 SSH 会话（环境变量不跨会话持久化）。
- **验证已关闭**：`env | grep -i '_proxy'` 应无 `HTTP_PROXY` / `HTTPS_PROXY` 输出。

### 4. 从服务端一键停用或撤销授权（运维侧）

- **临时停用代理进程（保留共享关系）**：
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
