# PVE 宿主邮件不配认证中继，宿主通知走 Alertmanager → Telegram

> 日期: 2026-12-08
> 状态: ❌ 已取消 —— 不给宿主邮件配中继；邮件通道保持现状，不做为通知渠道
> 关联: [multica-email-delivery](multica-email-delivery.md)（应用级发信，**不受本决策影响**）·
> [alerting-telegram-migration](alerting-telegram-migration.md)（宿主通知实际走的那条链路）·
> [reference/dead-mans-switch.md](../reference/dead-mans-switch.md)

## Context

两台 PVE 宿主（pve-1 / storage）上 postfix 是装机自带。`/etc/pve/user.cfg` 给 `root@pam` 配了
外部邮箱，`/usr/libexec/proxmox-mail-forward` 会把投给 root 的信转发到那里 —— 这是宿主唯一的
「主动通知」出口，PVE 自己的任务报告与告警邮件都走它。

2026-12-08 排查发现它**从来没真正工作过**，而且是三道互相独立的坎，前两道的表现都是
「邮件没收到」，却和第三点毫无关系：

| # | 坎 | 状态 | 判据 |
|---|---|---|---|
| ① | `/etc/aliases.db` 从来不存在 → 本地投递整批判 deferred | 已修 | `hash:/etc/aliases is unavailable`，`dsn=4.3.0`，一封退信在队列里卡了 4.4 天 |
| ② | postfix 的 chroot jail 里 `resolv.conf` 停在旧解析器 → 外发解析全失败 | 已修 | pve-1 那份是 2026-02-17 的 `192.168.50.1`，`dig @` 它对 MX 和 A 都 timeout，而 shell 里 `dig` 正常 |
| ③ | 出口 IP 是住宅/动态地址，收件方拒收直投 | **修不了** | 见下 |

①② 修完后真发一封测试信，postfix 成功解析出 `gmail-smtp-in.l.google.com` 并连上（② 确实好了），
但被 Google 硬退：

```
550-5.7.1 [<家里的公网 IP>] The IP you're using to send mail is not authorized to send
email directly to our servers. Please use the SMTP relay at your service provider instead.
```

`dsn=5.7.1 status=bounced` 是**硬退**，不进重试队列，消息直接消失（不会退信风暴，退信 DSN
被 postfix 自己 cancel 掉了）。③ 是出口 IP 的属性，**本地怎么配都修不了**，只有认证中继能出去。

## Decision

**不配中继。** 宿主级通知一律走已有的 Prometheus → Alertmanager → Telegram；邮件通道保持现状
（本地投递可用、外发无声失败），**不作为通知渠道，也不为它排查**。

### 否决「给宿主邮件配认证中继」

技术上完全可行，仓库里还有现成先例：Multica 的验证码就是 Gmail SMTP
（`smtp.gmail.com:465` + 应用专用密码，凭据走 Vault → ESO，见
[multica-email-delivery](multica-email-delivery.md)）。照搬即可：`main.cf` 配 `relayhost` +
`smtp_sasl_*`，口令进 Vault。否决的理由是收益不成比例：

- **要覆盖的场景已经有更好的通道。** 宿主会出的事（磁盘满、温度、节点失联）都在
  node_exporter → Alertmanager 的口径里；整机失明另有死人开关兜，而它的判定方在 oracle-k3s
  的 Uptime Kuma 上，**不与被监控方共命运**。邮件在这里只是第二条冗余通道，而这条冗余通道
  恰好更不可靠 —— 它依赖宿主自己的 postfix 活着。
- **代价是一套长期凭据加一个会持续失效的风险面。** Gmail 应用专用密码不只允许发信（同一串密码
  也能 IMAP 读该邮箱全部邮件，爆炸半径见 multica ADR）；而且 ③ 说明收件方对「住宅 IP + 这类
  账号」的态度会变，中继一配就得盯着别哪天又静默失效。
- **载体本身在宿主场景是弱通知。** 宿主真出事时最可能一起挂的正是它的出网与 DNS，而邮件恰好
  同时依赖这两样。

### 未做的事

`main.cf` 一个字没改。也没设 `inet_protocols = ipv4`（那是省掉每次外发先试 IPv6 再回落的约
1 秒；实测那条 `Network is unreachable` 无害，既然不发信就不必动）。

## Consequences

- 宿主 postfix 继续运行但不外发。PVE 自己的邮件（任务报告、`root@pam` 转发）会静默失败。
- 只留一条守卫 `just postfix-aliases`（本地投递不整批 deferred，队列不积垃圾；手动跑、幂等、
  不发信）。**② 不留守卫** —— jail 里那份 `resolv.conf` 只影响远程投递，既然不发信就没有持续
  价值。pve-1 那份已手工同步到与宿主一致，但**没有东西阻止它再漂**：宿主换解析器时它会停在旧
  内容，而 `syncfiles.pl` 保留源 mtime，所以连「副本比源文件旧」这种肉眼判据都不可靠。
- ☠️ **将来真要宿主邮件，先修的是 ③（出口 IP）**，①② 已经好了。别从头再查一遍 DNS；但第一件事
  是把 jail 那份重新同步成宿主的样子（`configure-instance.sh` 或手工 cp）再重启 postfix。
- 应用级发信不受影响 —— Multica 那条 Gmail SMTP 本身就是认证中继，仍在用。本决策只管宿主。

## 重评触发条件

出现任一条回来重看：① 宿主搬到有静态 IP 的环境（③ 自动消失，届时中继是唯一剩下的事）；
② Telegram 或监控栈出现可靠性问题，需要第二条**独立**通道；③ 需要一个不依赖集群存活的
通知出口 —— 邮件的中立性是它在这个场景里唯一的优势。