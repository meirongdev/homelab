# 出口代理（DGX 双出口：vps1-us / oracle-jp）

> Last updated: 2026-12-28
> Status: 生效事实
> Scope: 两台 DGX（`S1` / `S2`）访问海外站点用的两个出口、DGX 本机客户端、`vps-1` 在 tailnet 内的 `:18080`，以及切换、变更、监控与撤权。
> 安全边界以 [security.md §7](security.md#7-cis-合规与节点加固) 为准，凭据与轮换见 [credentials.md](credentials.md)，`node0` 开 `443` 的取舍与上线实测见
> [ADR](../decisions/oracle-egress-proxy-inbound-443.md)。多国出口池的其余部分（集群网关、Mac 本机客户端）还在
> [方案](../plans/2026-12-20-multi-country-egress-proxy-pool.md) 里，没有上线。

## 1. 速览

| 出口 | 位置 | 跑在哪 | 入站 | 配置真相源 |
|---|---|---|---|---|
| `vps1-us`（主用） | 洛杉矶，`vps-1` | 宿主 systemd `sing-box.service`（无特权用户 `sing-box`） | 公网 `:443` VLESS + Reality（DGX 用）；tailnet `100.127.205.116:18080` mixed + 账密（§6） | [`egress-proxy.yaml`](../../cloud/vps-1/ansible/playbooks/egress-proxy.yaml) |
| `oracle-jp`（备用） | 大阪，oracle `node0` | Pod `egress-proxy/sing-box`（App `oracle-egress-proxy`） | 公网 `:443`（Cilium `hostPort`，只绑 `10.0.0.26`）VLESS + Reality | [`cloud/oracle/manifests/egress-proxy/`](../../cloud/oracle/manifests/egress-proxy/) |

- 两个出口都只出公网 TCP：先在出口解析目标域名，再拒绝私网 / Tailscale / IMDS 目标，外面还有一层内核（`vps-1`）或 Cilium（`oracle-jp`）兜底；UDP 一律拒绝。
- 没有有效凭据的连接会被转给真实的 TLS 站点完成握手，对外看不出是代理。
- DGX 默认走 `vps1-us`；`oracle-jp` 是备用，平时只承接显式走 `:18081` 的流量。主备是手动切换（§3），不做探活自动切换。

## 2. DGX 本机客户端

两台 DGX 各跑一份本机 `sing-box`（`v1.14.11`，`sing-box.service`），配置在 `/etc/sing-box/config.json`（`0600`，属主 `sing-box`），两台内容相同。

⚠️ 这一侧是手工部署的，不在任何 IaC 里（DGX 主机的 IaC 在 `nv-dgx-spark` 仓）。改配置要两台同改：改前
`sudo -u sing-box /usr/local/bin/sing-box check -c /etc/sing-box/config.json`，改完 `sudo systemctl restart sing-box.service`，再比对两台的 `sha256sum`。

| 本机端口（只听 `127.0.0.1`） | 走向 |
|---|---|
| `:18080`（默认） | 海外白名单域名（`domain_suffix`：`huggingface.co`、`github.com`、`google.com`、`openai.com`、`anthropic.com`，以及 PyPI、npm、Docker Hub 等）→ `selector`（默认 `vps1-us`）；其余一律直连（国内站点、国内镜像源、私网、Tailscale 网段） |
| `:18081` | 全部走 `oracle-jp` |
| `:18082` | 全部走 `vps1-us` |

- 白名单排在私网规则之前，命中的域名不在本地解析，原样交给出口解析。
- `:18081` / `:18082` 不分流：内网地址也会被送去出口、再被出口拒绝，只拿它们访问海外。
- 两个出口的公网地址写死在 DGX 配置里：任一出口换公网 IP，两台 DGX 的 `server` 字段都要同步改（或改用灰云 DNS-only 域名，**别**挂 Cloudflare 橙云）。

### 2.1 交互终端（`/etc/dgx-proxy.sh`）

不写进 `.bashrc`，按需在当前会话里开关：

```bash
source /etc/dgx-proxy.sh && proxy_on        # 当前会话走 :18080（海外走默认出口，国内直连）
source /etc/dgx-proxy.sh && proxy_on jp     # 当前会话固定走 :18081
source /etc/dgx-proxy.sh && proxy_on us     # 当前会话固定走 :18082
proxy_off                                   # 关闭；env | grep -i '_proxy=' 无输出即恢复直连
curl -x http://127.0.0.1:18080 -fsSL https://api.github.com/zen   # 只给单条命令用
```

### 2.2 单个服务（容器 / systemd）

只给确实要访问海外接口的服务挂 `/etc/dgx-proxy.env`（`HTTP(S)_PROXY=http://127.0.0.1:18080` 加内网 / Tailscale 的 `NO_PROXY`，不含口令）：

- Docker（`network_mode: host`）：在该 service 加 `env_file: [/etc/dgx-proxy.env]`，去掉这行重建即关闭。
- systemd：在 `/etc/systemd/system/<服务>.service.d/proxy.conf` 写 `[Service]` + `EnvironmentFile=/etc/dgx-proxy.env`，`daemon-reload` 后重启；删掉该文件再重启即关闭。
- 不要挂给推理容器 `dsv41`、`spark-dashboard`、`node-exporter`，当前阶段也不挂给 `dockerd`。
- Python / Go / `curl` / `git` 会读 `HTTPS_PROXY`；Node 原生 `fetch`（undici）还要加 `NODE_USE_ENV_PROXY=1`。

加白名单域名：两台 DGX 改 `domain_suffix` → `sing-box check` → 重启服务（重启会让 `:18080` 回到默认出口，见 §3）。

## 3. 切换出口（vps1-us 出问题时）

```bash
# 两台 DGX 各执行一次
source /etc/dgx-proxy.sh
proxy_status            # :18080 现在走哪个出口
proxy_switch jp         # 经本机管理接口改 selector：:18080 立即改走 oracle-jp，不重启服务
proxy_switch us         # 恢复后切回
```

- 切换只存在内存里（配置没开 `cache_file`）：DGX 上的 `sing-box` 或机器重启后回到默认 `vps1-us`。`vps-1` 长时间不可用时，重启过的 DGX 要再切一次。
- 只是临时用一下日本出口，直接走 `:18081`，不必切换。
- 发现故障靠 §5 的告警，但告警只看服务端进程；怀疑线路本身有问题时，在 DGX 上实测
  `curl -fsS -x http://127.0.0.1:18082 https://www.cloudflare.com/cdn-cgi/trace | grep -E '^(colo|loc)='`（`:18081` 同理），看 `loc=` 是否还是 `US` / `JP`。

## 4. 变更与部署

| 改什么 | 怎么做 | 影响 |
|---|---|---|
| `vps1-us`（版本、配置、unit、内核守卫） | 在仓库根先 `just vps-ansible egress-proxy "$(pwd)/.private/vps-1-egress-proxy.yaml" --check --diff` 看差异，再去掉 `--check --diff` 正式跑。剧本末尾实测监听、守卫规则、BBR，并以 `sing-box` 身份直连 IMDS（必须立即被拒）；这些验收在 check 模式下跳过 | unit、配置或二进制有变化才重启 `sing-box`：DGX 主出口断几秒，进行中的下载会断 |
| `vps-1` 的指标采集 | 在仓库根 `just vps-ansible node-exporter`。`sing-box` / `sing-box-egress-guard` 必须留在 unit-include 里，否则 `EgressProxyVps1Unmonitored` 会报 | 参数有变化时重启 node_exporter，不影响代理 |
| `oracle-jp` | 改 `cloud/oracle/manifests/egress-proxy/`，推 `main` 后 ArgoCD 同步 | `Recreate`，日本出口断几秒；改了 ExternalSecret 模板，ESO 重新渲染后 Reloader 会再重建一次 |
| 凭据轮换 | 见 [credentials.md](credentials.md)（两个出口各一行） | 服务端换完要同步两台 DGX 的配置 |
| DGX 客户端 | 见 §2（手工、两台同改） | 重启后 `:18080` 回到默认出口 |

## 5. 监控与告警

规则在 [`egress-proxy-alerts.yaml`](../../k8s/helm/manifests/monitoring/alerts/egress-proxy-alerts.yaml)，单测在 `scripts/alert-rule-tests/egress-proxy-alerts.test.yaml`（`just test-alert-rules`）：

| 告警 | 含义 |
|---|---|
| `EgressProxyVps1NotActive` | `vps-1` 上 `sing-box` 或守卫 unit 在 10 分钟里 active 的时间不足九成（崩溃循环也算在内） |
| `EgressProxyVps1Unmonitored` | node_exporter 在线，却没有 `sing-box.service` 的序列，上一条因此不可能触发 |
| `OracleNode0EgressBudgetHigh` | 按近 7 天的速度推算，`node0` 月出站超过 4 TB（ADR 的重评线是 5 TB） |

- `oracle-jp` 由通用的 `KubePodCrashLooping` / `KubeDeploymentReplicasMismatch` 覆盖（oracle 的 kube-state-metrics 经 remote-write 进 homelab），没有单独的规则；Pod 刻意不配探针，理由写在清单注释里。
- 服务端指标反映不了线路本身：出口不可达、出口国家漂移都要从 DGX 侧低频探测，待办见 [方案 §7.1](../plans/2026-12-20-multi-country-egress-proxy-pool.md#71-dgx-双出口的遗留项)（同列 `vps-1` 月流量额度告警）。

## 6. `vps-1` 的 tailnet 入口 `:18080`

`100.127.205.116:18080`（`mixed`，账密认证）给本 tailnet 的 M5 和共享账户里的设备直接使用；共享账户在 ACL 里只放这一个端口（grant O，见 [tailscale-network.md](tailscale-network.md) 的 grant 表）。

- 浏览器用 ZeroOmega 时协议**选 `HTTP`** 并填账密（Chrome 的 SOCKS5 不支持认证）。
- 全机分流可用 Clash Verge Rev / Mihomo Party / Shadowrocket，并把 `100.64.0.0/10` 设为直连。
- 看视频是否流畅，取决于该设备与 `vps-1:41641` 能否打通 UDP 直连（走 DERP 中继就很慢）。

## 7. 停用与撤权

- **DGX 停用本机客户端**：`sudo systemctl disable --now sing-box.service`，DGX 回到纯直连。
- **临时停 `vps1-us`**（保留共享关系）：`ssh -i ~/.ssh/vgio root@100.127.205.116 'systemctl stop sing-box.service'`，恢复用 `systemctl start`。停几分钟以上就会触发 `EgressProxyVps1NotActive`；停之前先把两台 DGX 切到 `jp`。
- **关掉 `vps-1` 的公网 Reality**：在 `.private/vps-1-egress-proxy.yaml` 里把 `egress_proxy_reality.enabled` 设成 `false` 后重跑剧本（§4），ufw 的 `443/tcp` 会一并收回；DGX 的 `vps1-us` 随之不可用。
- **撤销外部账户对 `:18080` 的访问**（秒级生效）：Tailscale 控制台 → Machines → `vps-1` → Share… 移除该账户；再删
  [`tailscale/terraform/main.tf`](../../tailscale/terraform/main.tf) 里的 grant O（`autogroup:shared → vps-1 tcp:18080`），`cd tailscale/terraform && just validate && just apply`。
- **下线 `oracle-jp`**：按 [ADR](../decisions/oracle-egress-proxy-inbound-443.md) 的「回滚与重评条件」。目录里有 `namespace.yaml`，删目录会连 `egress-proxy` 整个 ns 一起删；这里没有 PVC，删光是预期行为（删前照例 `grep '^kind:'` 核对一遍）。
