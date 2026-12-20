# Cilium 节点间加密（WireGuard）：暂不开启

> 日期: 2026-12-20
> 状态: ❌ 暂不开启：代价横跨两个集群；oracle 网络策略 2026-12-20 已翻 enforce，重评条件已具备，等 7 天观察期满（[ROADMAP #24](../ROADMAP.md)）后两集群同时重评
> 关联：[reference/security.md](../reference/security.md)（edge 节点的信任边界）·
> [reference/tailscale-network.md](../reference/tailscale-network.md)（ACL grant L / M / N）

## 上下文

2026-12-20 公网 VPS `vps-1` 作为 edge agent 加入 oracle-k3s。问题是：它被攻破后能对集群做什么，
Cilium 节点间加密（`encryption.type=wireguard`）能不能收窄这一点。

事实（均在 2026-12-20 核对）：

- **机密性已经有了**：vps-1 的节点 IP 就是它的 Tailscale 地址，VXLAN 外层包走 `tailscale0`；到 node0 的 VCN 地址也是经 tailnet
  通告的子网路由。两个集群之间的 ClusterMesh 同样只经 tailnet。跨机器离开本机的集群流量，全程已在 Tailscale 的 WireGuard 里。
- **写这份 ADR 时 oracle 的网络策略还是全局 audit**（`policy-audit-mode: "true"`），不拦任何东西，「伪造谁的身份」当时没有价值。**同一天稍后翻了 enforce**（[方案](../plans/2026-11-10-cilium-network-policy.md) §7.4），这一条前提已经变了，见「理由」第 2 条。
- Cilium 1.20.5 文档（`encryption-wireguard`）：启用 WireGuard 的集群接入 ClusterMesh 时，**所有参与集群都必须开，不支持混合模式**；
  不同集群节点之间要放行 UDP 51871；隧道模式下 pod 流量会被封装两次（先 VXLAN 再 WireGuard）。
  chart 的 `encryption.strictMode.ingress` 才是「丢弃一切未加密的 pod 间入站流量」，它依赖 WireGuard。

## 决定

**暂不开**。重评条件：oracle 翻 enforce 并过完观察期之后，若 edge 节点仍在群里，两个集群**同时**评估
`encryption.type=wireguard` + `strictMode.ingress`。

## 理由

1. **不增加机密性**：见上，链路已被 Tailscale 加密，再套一层只是双重加密。
2. **它真正能加的是「发送方认证」**：WireGuard 用 AllowedIPs 把每个节点限定为只能发出自己 pod 网段的源地址；配合 strict ingress，
   经 VXLAN 注入的未加密包会被丢弃。按 Cilium 的机制推断（**未实测**），这能堵住「root 在 vps-1 的人伪造别的节点上 pod 的身份」。
   写 ADR 时 audit 不拦流量、这个收益兑现不了；**翻 enforce 之后它开始有意义**：按身份写的入口白名单（apps-pg 等）原则上能被伪造的身份绕过（仍要过数据库自己的认证）。
   但它依旧**拦不住**对方从 vps-1 自己的 pod 网段正常发包到 oracle 的 pod，而 enforce 后实测 vps-1 对没有入口策略的 ns 仍是敞开的（security.md §7），所以更直接的收益来自给这些 ns 补入口策略。
3. **代价横跨两个集群**：ClusterMesh 要求两边一起开，两边的 Cilium 都是 manual-helm，各要 `deploy-cilium` + 重跑 `connect-clustermesh`；
   ACL 要补 UDP 51871；WireGuard 是全网状，homelab 的节点也会去和 vps-1 建对等体，而 `vps-1 → homelab` 这条边是**刻意没放**的
   （握手要双向，按文档推断，未实测）；pod 的 MTU 本来就是从 Tailscale 的 1280 里扣掉 VXLAN（见 [tailscale-network.md 的 MTU 一节](../reference/tailscale-network.md)，2026-07-07 踩过黑洞），再扣一层 WireGuard 只会更小。
4. **更便宜的收益已先落地**：节点注册白名单 + 不可篡改的污点隔离（见 security.md），堵的是「拿 token 注册一台无污点节点把业务 pod 引过去」
   与「摘标签把 DaemonSet 引过来」——这两条**现在就有后果**，而伪造身份现在没有。

## 后果

- vps-1 被攻破的剩余暴露面见 [security.md](../reference/security.md)：Cilium agent 的 ServiceAccount 令牌（能创建 CiliumIdentity、
  改 CiliumEndpoint）、对没有入口策略的 oracle ns 的 IP 层可达性（enforce 后实测：apps-pg 挡住、loki-gateway 连得上）。
- 若不愿接受上面的暴露面，更直接的选择是给其余 ns 补入口白名单，或不让公网机器进集群，而不是给它加密。
