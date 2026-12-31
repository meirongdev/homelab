# DNS & Network Failure Recovery

> **触发条件**：断网、路由器重启或 ISP 中断之后，homelab 的服务不自愈（症状清单见下）。
> **成功判定**：「5. 验收」全部通过。
> **回滚**：不适用：本文本身就是恢复流程（R3 对恢复类 runbook 豁免回滚段）。
> Last updated: 2026-12-31

## 症状

- `*.meirong.dev` 里 homelab 的子域名返回 **530**（隧道没连上边缘）
- 新起的 pod 停在 `ImagePullBackOff` / `ErrImagePull`
- `kubectl --context k3s-homelab get nodes` 超时
- 只有本机解析不出刚建的域名：不是集群问题，直接看「本机 Mac 解析不到新域名」

☠️ 530 也可能是 cloudflared 握着僵尸连接，和 DNS 无关：节点能解析公网域名时，按
[2026-08-26 复盘](../records/2026-08-26-cloudflared-zombie-connections-530.md) 处理。

## DNS 链路（先看懂再动手）

```text
pod → CoreDNS（forward . /etc/resolv.conf）→ 10.10.10.10:53（k8s-node 的 systemd-resolved）→ ISP 的 IPv6 解析器
```

- `10.10.10.0/24` 网段到公网解析器的 53 端口（UDP 与 TCP）不通，只有 ISP 经 RA/DHCPv6 下发的 IPv6 解析器可用；pod 没有 IPv6，
  所以由节点的 systemd-resolved 代为转发。
- 涉及的两个文件都由 [`node-dns.yaml`](../../k8s/ansible/tasks/node-dns.yaml) 写（`just fix-dns` 与 `just setup-k8s` 共用）：
  `/etc/rancher/k3s/resolv.conf`（内容是 `nameserver 10.10.10.10`，kubelet 经 `resolv-conf=` 交给 CoreDNS）、
  `/etc/systemd/resolved.conf.d/fallback.conf`（清空全局 `DNS=`，加 `DNSStubListenerExtra=10.10.10.10`）。

☠️ **别把 `8.8.8.8` / `1.1.1.1` 写进这两个文件，也别写进 Corefile**：这个网段到不了它们，写了等于断 DNS；覆盖 `fallback.conf` 还会
丢掉 `DNSStubListenerExtra`，CoreDNS 的上游随之消失。

☠️ **别整份重写 `/etc/rancher/k3s/config.yaml`**：里面还有 `kubelet-arg`、`flannel-backend: none`、`disable-kube-proxy` 等，
丢了集群网络起不来。只改需要的那一行。

## 恢复步骤

### 1. 登录节点

```bash
ssh -i ~/.ssh/vgio ubuntu@100.94.186.7        # Tailscale；在家里局域网也可以用 10.10.10.10
```

两条路都不通时，经 pve 的 QEMU agent 进去（[tailscale-network.md](../reference/tailscale-network.md) 排障一节）。

### 2. 查断在哪一跳

```bash
# 在 k8s-node 上
resolvectl status                                      # eth0 上应有 ISP 的 IPv6 解析器
dig @10.10.10.10 +time=4 +short registry-1.docker.io   # 有结果 = 节点这一跳正常
```

```bash
# 在运维终端上
kubectl --context k3s-homelab -n kube-system get cm coredns -o jsonpath='{.data.Corefile}' | grep forward   # 应是 forward . /etc/resolv.conf
kubectl --context k3s-homelab -n kube-system logs deploy/coredns --tail=50
```

- `eth0` 上没有 ISP 解析器：上游网络还没恢复，或 RA/DHCPv6 没重新下发。先修网络，再在节点上 `sudo networkctl renew eth0`。
- 节点能解析、pod 不能：看 Corefile 的 `forward`，被改成公网解析器就改回 `/etc/resolv.conf`，再重启 CoreDNS
  （`just helm homelab-recover` 的第 3 步会自动核对并改回）。

### 3. 重新下发 DNS 配置

```bash
cd k8s/ansible && just fix-dns      # 幂等；末尾会用 10.10.10.10 实际解析一次
kubectl --context k3s-homelab -n kube-system rollout restart deploy/coredns
```

### 4. 恢复 kubectl 与卡住的 pod

kubeconfig 的 `k3s-homelab` 应指向 Tailscale 地址（局域网断了也能用）：

```bash
kubectl config set-cluster k3s-homelab --server=https://100.94.186.7:6443
```

报 `x509: certificate is not valid for 100.94.186.7` 时，确认节点 `/etc/rancher/k3s/config.yaml` 的 `tls-san` 列表里有
`100.94.186.7`，缺了就只补这一行，再 `sudo systemctl restart k3s`。

DNS 恢复后，镜像拉取和 cloudflared 都会自己重试（cloudflared 的 liveness 探 `/ready`，失败由 kubelet 重启）。等不及就只重启卡住的工作负载：

```bash
kubectl --context k3s-homelab get pods -A | grep -E 'ImagePull|ErrImage|CrashLoop'
kubectl --context k3s-homelab -n <ns> rollout restart deploy/<name>
```

节点重启过的话 Vault 会是 sealed：跑 `just helm homelab-recover`。

### 5. 验收

```bash
curl -sI https://grafana.meirong.dev | head -1   # 302
curl -sI https://vault.meirong.dev | head -1     # 307
kubectl --context k3s-homelab get pods -A --field-selector='status.phase!=Running,status.phase!=Succeeded'   # 没有卡住的 pod
kubectl --context k3s-homelab get externalsecret -A | grep -v SecretSynced                                    # 只剩表头
```

cloudflared 为什么是单副本、重启期间的空窗由什么兜底，见
[cloudflare-tunnel-observability.md](../reference/cloudflare-tunnel-observability.md)。

## 本机 Mac 解析不到新域名

**症状**：新建的 DNS 记录用 `dig @1.1.1.1` 能查到，本机却是 NXDOMAIN。

**原因**：Tailscale MagicDNS（`100.100.100.100`）在记录建好之前缓存了 NXDOMAIN。负缓存时长取自 SOA MINIMUM（1800s），最长约 30 分钟。

等它过期，或临时绕开 Tailscale 的解析：

```bash
networksetup -setdnsservers Wi-Fi 1.1.1.1 8.8.8.8
sudo dscacheutil -flushcache && sudo killall -HUP mDNSResponder
# 用完恢复成 DHCP / Tailscale
networksetup -setdnsservers Wi-Fi "Empty"
```
