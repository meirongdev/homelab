#!/usr/bin/env python3
"""daily-digest — 每天一条 Telegram：全部主机过去 24h 的负载 + 各推理引擎的使用量 + 各子域名的疑似真人访客 + Cloudflare 流量。

数据全来自 homelab 的 Prometheus（外加 Alertmanager 的活跃告警），本脚本只查不采：
    · 9 台机器的 node_exporter 早就都汇到这里（集群内 2 台、pve/106 宿主、oracle 经
      remote write、DGX ×2 与两台 Mac 经 Tailscale 拉取），见 observability-multicluster.md。
    · 访客数来自 cf-analytics-exporter 的 cf_analytics_daily_client_ips_human，
      口径见 public-traffic-analysis.md。
    · 流量（回给访客的字节、请求数、缓存命中、各域名的字节）来自同一个 exporter 的
      cf_analytics_daily_zone_* 与 cf_analytics_daily_host_bytes（2026-12-20 起）。
    · 推理引擎用量：DGX（job=dgx-inference，TensorFold 或 vLLM）的请求 / token / 缓存命中 / 延迟，
      两台 Mac 的 OMLX 按模型的累计计数器（omlx_alltime_*，口径见 omlx-inference-metrics.md）。
      网关（LiteLLM）没有 Prometheus 指标，Mac 上的 mlx-serve 也没有，这两处不在这一节里。
零新增采集器、零新增抓取目标；再加一台机器只要它进了 Prometheus，日报自动带上。

☠️ 写这类报告最容易静默说谎的几处（每条都在线上实测过）：
  1. 主机清单必须从 `up` 的 7 天窗口里列出来，不能从 node_* 指标列：掉线的主机没有样本，
     从指标列会让它直接从报告里消失，看起来「一切正常」。
  2. 集群内的 node-exporter（k8s-node / worker / oracle）指标上**没有 nodename 标签**
     （只有外部主机的 job 逐 target 写了），一律按 instance 关联 node_uname_info 取名。
  3. kube_node_status_allocatable / kube_pod_container_resource_requests 被 opencost
     **重复导出了一份**，不钉 job="kube-state-metrics" 数值翻倍；requests 还要只算
     Running/Pending 的 pod，否则已完成的 Job pod 会把占比顶到 100% 以上（oracle 实测 113%）。
  4. Darwin 的 node_exporter 没有 MemAvailable，Mac 的「已用」按
     active + wired + compressed 近似（≈ 活动监视器的「已使用内存」）。
  5. DGX（GB10 128G 统一内存）的 MemAvailable 被常驻模型长期压在 10% 以下，
     **对会不会 OOM 没有预测力**（见 prometheus-rules.yaml 的 DgxSparkMemoryPressure 注释）。
     所以「需要注意」里的内存判据是 PSI 停顿 + OOM 次数，占比只当参考数字展示。
  6. 峰值一律是「最忙的 5 分钟」（rate[5m] 再取 24h 内最大），不是瞬时采样：
     瞬时值对 GPU、CPU 几乎总能采到 100%，没有信息量。
  7. 访客数是「完整的 UTC 自然日」，exporter 每 6h 刷一次，早上发时最新的一天
     多半是前天（UTC）。所以消息里写的是数据本身的日期，而不是假定「昨天」。
  8. 流量一节的两路口径不能互相对账：总量（字节 / 请求 / 缓存命中）来自 Cloudflare 的日汇总
     数据集，各域名的字节来自 adaptive 数据集的**采样估值**，各域名之和与总量会有小偏差。
     所以只用总量算缓存命中率与「前 7 天均值」，域名那一行只回答「谁最吃流量」。
     缓存命中**按字节**与**按请求**差很多（线上实测 12-19：字节 87%、请求 26%：大文件命中、
     小请求大多回源），两个都列，别只挑一个好看的。日期取总量序列里最新的一天，
     域名行只取同一天，那天没有就不显示这一行。
  9. 推理引擎的指标前缀随换栈变（vllm ↔ tensorfold，12-19/20 就换过一次），两族都查，哪族 24h 内
     有请求就出哪族一行；两族都没有 = 前缀又变了或引擎停了，必须在「需要注意」里点出来，
     否则这一节会静默消失，看起来像「没有推理」。OMLX 的 24h 用量来自 stats.json 的快照（300s 才落盘、
     60s 渲染一次），采集器死了数字只会偏低不会报错，所以单独检查快照渲染时刻。
     「请求数」不能跨引擎相加：DGX 数的是进来的请求，OMLX 的 embedding / ASR / TTS 也算请求但没有 token。

失败策略：每个分节各自 try，查不到就在消息里写一行原因，绝不让一节拖垮整条消息
（报告发不出去比报告缺一节严重得多）。只有 Telegram 发送失败才以非零退出 ——
CronJob 失败 + DailyDigestStale 告警才能接得住。

用法：
    PROM_URL=… AM_URL=… BOT_TOKEN=… CHAT_ID=… THREAD_ID=… python daily-digest.py
    DRY_RUN=1 只打印消息、不发送（本地调试：PROM_URL 指向 Tailscale 上的 :31090）。
"""

from __future__ import annotations

import datetime as dt
import html
import json
import math
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

PROM_URL = os.environ.get(
    "PROM_URL", "http://kube-prometheus-stack-prometheus.monitoring.svc.cluster.local:9090"
).rstrip("/")
AM_URL = os.environ.get(
    "AM_URL", "http://kube-prometheus-stack-alertmanager.monitoring.svc.cluster.local:9093"
).rstrip("/")
CHAT_ID = os.environ.get("CHAT_ID", "")
THREAD_ID = os.environ.get("THREAD_ID", "")
DRY_RUN = os.environ.get("DRY_RUN", "") == "1"
# 镜像是 python:alpine，不带 tzdata，zoneinfo 用不了；固定偏移足够（上海/新加坡都无夏令时）
TZ = dt.timezone(dt.timedelta(hours=float(os.environ.get("TZ_OFFSET_HOURS", "8"))))

NODE = 'job=~"node-exporter.*"'
KSM = 'job="kube-state-metrics"'

# 主机分组：cluster 标签 → (组键, 标题)。没登记的 cluster 自成一组排在最后，不会丢。
GROUPS = {
    "homelab": ("homelab", "🏠 <b>homelab</b>"),
    "oracle-k3s": ("oracle", "☁️ <b>oracle</b>"),
    "dgx-spark": ("dgx", "🧠 <b>DGX Spark</b>"),
    "mac-studio": ("mac", "🍎 <b>Mac</b>"),
    "macbook": ("mac", "🍎 <b>Mac</b>"),
}
GROUP_ORDER = ["homelab", "oracle", "dgx", "mac"]
# 有 K8s 的组在标题行带集群级数字
GROUP_K8S = {"homelab": "homelab", "oracle": "oracle-k3s"}
# uname 主机名与 K8s 节点名不一致的（worker VM 的主机名还是旧名）
ALIASES = {"k3s-exp": "k8s-worker-106"}
# 已下线的主机（uname 主机名）：日报不再列。主机清单取自 `up` 的 7 天窗口（见下 ☠️1），
# 下线后它还会「离线」满 7 天，OMLX 一节也还留着它 24h 内的计数器；这里是有意让它提前消失。
# 这是显式摘除、不是静默消失：别拿它去藏真故障。窗口滚过之后（M2：2026-12-29 起）这行可以删。
RETIRED_NODES = {"macbook-pro"}   # M2 Pro MacBook，2026-12-22 损坏下线，M3 Pro 顶替

# 「需要注意」的阈值。依据都是 7 天实测分布，改之前先回放一遍。
CPU_AVG_WARN = 0.60          # 24h 平均 CPU
MEM_PSI_WARN = 0.05          # 最忙 5 分钟里等内存的时间占比（实测正常最高 oracle 1.1%）
MEM_PEAK_WARN = 0.95         # 内存占比峰值：只用于没有 PSI 的 Mac
DISK_WARN = 0.85
DISK_GROWTH_WARN = 0.05      # 7 天涨 5 个百分点
TEMP_WARN = {"dgx": 100.0, "mac": 100.0}   # DGX 推理满载实测 92–96°C 属正常
TEMP_WARN_DEFAULT = 85.0                   # pve(5600H) / 106 7 天峰值 70°C / 64°C
REQ_MEM_WARN = 0.90          # 集群内存 requests / 可分配
VISITOR_SPIKE_RATIO = 3.0    # 某子域真人 IP ≥ 7 日均值 ×3 且多出 ≥100 → 提示
VISITOR_SPIKE_ABS = 100
VISITOR_TOP_N = 10
# 全站流量比前 7 天均值高 ×3 且多出 ≥5 GB 才提示。依据是线上 14 天实测：日流量 0.9–5.1 GB，
# 最高那天（12-19）是前 7 天均值的 2.5 倍，不该触发；改之前先回放一遍 zone_bytes。
TRAFFIC_SPIKE_RATIO = 3.0
TRAFFIC_SPIKE_ABS = 5e9
TRAFFIC_TOP_N = 5            # 「最大头」列几个域名
OMLX_STALE_S = 1800          # OMLX 快照 30 分钟没渲染 = 采集器停了（正常 60s 一次）
OMLX_TOP_MODELS = 3          # 每台 Mac 最多展开几个有 token 产出的模型
IGNORED_ALERTS = {"Watchdog", "InfoInhibitor"}

WEEKDAY = "一二三四五六日"


# ── 数据源 ──────────────────────────────────────────────────────────────────

def _get_json(url: str, timeout: int = 60):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.load(r)


def prom(expr: str) -> list[tuple[dict, float]]:
    try:
        d = _get_json(f"{PROM_URL}/api/v1/query?" + urllib.parse.urlencode({"query": expr}))
    except urllib.error.HTTPError as e:
        # 4xx 的 body 里才有真正的原因（哪条表达式、错在哪），HTTPError 本身只有状态码
        err = json.loads(e.read() or b"{}").get("error", "")
        raise RuntimeError(f"prometheus {e.code}: {err} ← {expr[:120]}") from None
    if d.get("status") != "success":
        raise RuntimeError(f"prometheus: {d.get('error', d)}")
    out = []
    for s in d["data"]["result"]:
        v = float(s["value"][1])
        if not math.isnan(v):
            out.append((s["metric"], v))
    return out


def vec(expr: str, key: str = "instance") -> dict[str, float]:
    return {m.get(key, ""): v for m, v in prom(expr)}


# ── 格式化 ──────────────────────────────────────────────────────────────────

def esc(s: str) -> str:
    return html.escape(s, quote=False)


def pct(v: float | None) -> str:
    return "—" if v is None else f"{v * 100:.0f}"


def human(n: float) -> str:
    if n >= 1e6:
        return f"{n / 1e6:.1f}M"
    if n >= 1e3:
        return f"{n / 1e3:.1f}k"
    return f"{n:.0f}"


def gib(b: float) -> str:
    return f"{b / 2**30:.0f}G"


def size(b: float) -> str:
    # 十进制（1 GB = 1e9 字节），与 Cloudflare 面板的「Data Served」同口径，方便对照
    if b >= 1e9:
        return f"{b / 1e9:.1f} GB"
    if b >= 1e6:
        return f"{b / 1e6:.0f} MB"
    return f"{b / 1e3:.0f} KB"


def ts(epoch: float) -> str:
    return dt.datetime.fromtimestamp(epoch, TZ).strftime("%m-%d %H:%M")


# ── 主机 ────────────────────────────────────────────────────────────────────

def cpu_expr() -> str:
    return f'(1 - avg by (instance) (rate(node_cpu_seconds_total{{{NODE}, mode="idle"}}[5m])))'


def mem_expr() -> str:
    # ZFS ARC 可回收却不算进 MemAvailable（106 上严重低估，同 StorageNodeMemoryLow 的口径）。
    # clamp_min：pve 的 arc_size 常低于 c_min，差值为负会把占比反向推高；没有 ZFS 的主机补 0。
    arc = (f"(clamp_min(node_zfs_arc_size{{{NODE}}} - node_zfs_arc_c_min{{{NODE}}}, 0)"
           f" or node_memory_MemTotal_bytes{{{NODE}}} * 0)")
    linux = (f"max by (instance) (1 - (node_memory_MemAvailable_bytes{{{NODE}}} + {arc})"
             f" / node_memory_MemTotal_bytes{{{NODE}}})")
    darwin = (f"max by (instance) ((node_memory_active_bytes{{{NODE}}}"
              f" + node_memory_wired_bytes{{{NODE}}} + node_memory_compressed_bytes{{{NODE}}})"
              f" / node_memory_total_bytes{{{NODE}}})")
    return f"({linux} or {darwin})"


def disk_expr(offset: str = "") -> str:
    off = f" offset {offset}" if offset else ""
    parts = []
    # APFS 同一容器的各卷 size/avail 相同，只取数据卷，免得报出 /System/Volumes/VM 这种名字。
    # /boot 不看：它装满是「内核装不上」，kube-prometheus 的 NodeFilesystem* 告警已经在盯，
    # 放进来反而常把真正的数据盘挤掉（k8s-node 的 /boot 比 / 还满几个点）。
    # ⚠️ DGX 两台的 node_exporter 跑在 docker 里、没挂宿主根目录（--path.rootfs），
    #    filesystem collector「成功」但一条都不报，所以那两行显示「盘 —」。修在 nv-dgx-spark 仓库。
    for sel in (f'{NODE}, fstype=~"ext4|xfs|btrfs|zfs", mountpoint!~"/boot.*"',
                f'{NODE}, fstype="apfs", mountpoint="/System/Volumes/Data"'):
        parts.append(f"max by (instance, mountpoint) (1 - node_filesystem_avail_bytes{{{sel}}}{off}"
                     f" / node_filesystem_size_bytes{{{sel}}}{off})")
    return " or ".join(parts)


def collect_hosts(now: float) -> list[dict]:
    hosts: dict[str, dict] = {}
    for m, _ in prom(f"max by (instance, job, cluster) (max_over_time(up{{{NODE}}}[7d]))"):
        h = hosts.setdefault(m["instance"], {"instance": m["instance"]})
        h["job"] = m.get("job", "")
        h["cluster"] = m.get("cluster", "")
    names = {m["instance"]: m.get("nodename", "")
             for m, _ in prom(f"max by (instance, nodename) (last_over_time(node_uname_info{{{NODE}}}[7d]))")}

    up_now = vec(f"max by (instance) (up{{{NODE}}})")
    avail = vec(f"max by (instance) (avg_over_time(up{{{NODE}}}[24h]))")
    last_up = vec(f"max by (instance) (max_over_time(timestamp(up{{{NODE}}} == 1)[7d:5m]))")
    cores = vec(f"count by (instance) (count by (instance, cpu) (node_cpu_seconds_total{{{NODE}}}))")
    mem_total = vec(f"max by (instance) (node_memory_MemTotal_bytes{{{NODE}}} or node_memory_total_bytes{{{NODE}}})")
    cpu_avg = vec(f"avg_over_time({cpu_expr()}[24h:5m])")
    cpu_max = vec(f"max_over_time({cpu_expr()}[24h:5m])")
    mem_avg = vec(f"avg_over_time({mem_expr()}[24h:5m])")
    mem_max = vec(f"max_over_time({mem_expr()}[24h:5m])")
    mem_psi = vec(f"max by (instance) (max_over_time(rate(node_pressure_memory_waiting_seconds_total{{{NODE}}}[5m])[24h:5m]))")
    oom = vec(f"max by (instance) (increase(node_vmstat_oom_kill{{{NODE}}}[24h]))")
    temp = vec(f'max by (instance) (max_over_time(node_hwmon_temp_celsius{{{NODE}, chip!~"nvme.*|ieee80211.*"}}[24h]))')
    boot = vec(f"max by (instance) (node_boot_time_seconds{{{NODE}}})")

    disk_now = prom(disk_expr())
    disk_old = {(m["instance"], m.get("mountpoint", "")): v for m, v in prom(disk_expr("7d"))}

    # 以下按 nodename 关联：macmon 是另外的 job，instance 端口不同
    # CPU 与 GPU 温度分两次查再取大：用 {__name__=~…} 一次查，max_over_time 会丢掉 __name__，
    # 两条序列标签撞车直接 422。（macbook 的 CPU 温度是坏读数，抓取时已丢，那台只有 GPU 的。）
    mac_temp: dict[str, float] = {}
    for metric in ("macmon_cpu_temp_celsius", "macmon_gpu_temp_celsius"):
        for k, v in vec(f"max by (nodename) (max_over_time({metric}[24h]))", "nodename").items():
            mac_temp[k] = max(v, mac_temp.get(k, v))
    gpu_avg = vec("max by (nodename) (avg_over_time(macmon_gpu_active_ratio[24h]))", "nodename")
    gpu_max = vec("max by (nodename) (max_over_time(avg_over_time(macmon_gpu_active_ratio[5m])[24h:5m]))", "nodename")

    out = []
    for inst, h in hosts.items():
        nodename = names.get(inst) or inst.split(":")[0]
        if nodename in RETIRED_NODES:
            continue
        h["nodename"] = nodename
        h["name"] = ALIASES.get(nodename, nodename)
        h["group"], _ = GROUPS.get(h["cluster"], (h["cluster"] or "other", ""))
        h["up"] = up_now.get(inst) == 1
        h["avail"] = avail.get(inst)
        h["last_up"] = last_up.get(inst)
        h["cores"] = cores.get(inst)
        h["mem_total"] = mem_total.get(inst)
        h["cpu_avg"], h["cpu_max"] = cpu_avg.get(inst), cpu_max.get(inst)
        h["mem_avg"], h["mem_max"] = mem_avg.get(inst), mem_max.get(inst)
        h["mem_psi"], h["oom"] = mem_psi.get(inst), oom.get(inst)
        h["temp"] = temp.get(inst, mac_temp.get(nodename))
        h["gpu_avg"], h["gpu_max"] = gpu_avg.get(nodename), gpu_max.get(nodename)
        b = boot.get(inst)
        h["rebooted"] = b if b and now - b < 86400 else None
        fs = [(m.get("mountpoint", ""), v) for m, v in disk_now if m.get("instance") == inst]
        if fs:
            mp, v = max(fs, key=lambda x: x[1])
            h["disk"], h["disk_mp"] = v, mp
            old = disk_old.get((inst, mp))
            h["disk_delta"] = None if old is None else v - old
        out.append(h)
    # 组内：集群内节点在前，宿主/外部主机在后
    out.sort(key=lambda h: (h["job"] != "node-exporter", h["name"]))
    return out


def host_flags(h: dict) -> list[str]:
    n = esc(h["name"])
    if not h["up"]:
        when = f"，最后在线 {ts(h['last_up'])}" if h.get("last_up") else ""
        return [f"{n} 离线{when}"]
    f = []
    if h["avail"] is not None and h["avail"] < 0.99:
        f.append(f"{n} 24h 在线率 {pct(h['avail'])}%")
    if h["rebooted"]:
        f.append(f"{n} {ts(h['rebooted'])} 重启过")
    if h["cpu_avg"] is not None and h["cpu_avg"] >= CPU_AVG_WARN:
        f.append(f"{n} CPU 24h 平均 {pct(h['cpu_avg'])}%")
    if h["oom"]:
        f.append(f"{n} 发生 {h['oom']:.0f} 次 OOM kill")
    if h["mem_psi"] is not None:
        if h["mem_psi"] >= MEM_PSI_WARN:
            f.append(f"{n} 内存停顿峰值 {pct(h['mem_psi'])}%（PSI）")
    elif h["mem_max"] is not None and h["mem_max"] >= MEM_PEAK_WARN:
        f.append(f"{n} 内存峰值 {pct(h['mem_max'])}%")
    if h.get("disk") is not None:
        mp = esc(h["disk_mp"])
        if h["disk"] >= DISK_WARN:
            f.append(f"{n} {mp} 已用 {pct(h['disk'])}%")
        elif h.get("disk_delta") is not None and h["disk_delta"] >= DISK_GROWTH_WARN:
            f.append(f"{n} {mp} 7 天涨了 {pct(h['disk_delta'])} 个点")
    limit = TEMP_WARN.get(h["group"], TEMP_WARN_DEFAULT)
    if h["temp"] is not None and h["temp"] >= limit:
        f.append(f"{n} 温度峰值 {h['temp']:.0f}°C")
    return f


def host_lines(h: dict) -> list[str]:
    spec = []
    if h["cores"]:
        spec.append(f"{h['cores']:.0f}C")
    if h["mem_total"]:
        spec.append(gib(h["mem_total"]))
    head = f"<b>{esc(h['name'])}</b>" + (f" <i>{'·'.join(spec)}</i>" if spec else "")
    if not h["up"]:
        when = f"，最后在线 {ts(h['last_up'])}" if h.get("last_up") else ""
        return [f"{head} ❌ 离线{when}"]
    if h["rebooted"]:
        head += f" 🔄{ts(h['rebooted'])}"
    m = [f"CPU {pct(h['cpu_avg'])}/{pct(h['cpu_max'])}%",
         f"内存 {pct(h['mem_avg'])}/{pct(h['mem_max'])}%"]
    if h["gpu_avg"] is not None:
        m.append(f"GPU {pct(h['gpu_avg'])}/{pct(h['gpu_max'])}%")
    if h.get("disk") is None:
        m.append("盘 —")
    else:
        d = f"盘 {pct(h['disk'])}%"
        if h["disk_mp"] not in ("/", "/System/Volumes/Data"):
            d += f" {esc(h['disk_mp'])}"
        if h.get("disk_delta") is not None and abs(h["disk_delta"]) >= 0.005:
            d += f"({h['disk_delta'] * 100:+.1f})"
        m.append(d)
    if h["temp"] is not None:
        m.append(f"{h['temp']:.0f}°C")
    return [head, " · ".join(m)]


# ── 集群 / 告警 / 访客 ──────────────────────────────────────────────────────

def collect_k8s() -> dict[str, dict]:
    def req(res: str) -> dict[str, float]:
        return vec(
            f'sum by (cluster) (kube_pod_container_resource_requests{{{KSM}, resource="{res}"}}'
            f" * on (cluster, namespace, pod) group_left ()"
            f' (max by (cluster, namespace, pod) (kube_pod_status_phase{{{KSM}, phase=~"Running|Pending"}}) == 1))'
            f' / sum by (cluster) (kube_node_status_allocatable{{{KSM}, resource="{res}"}})', "cluster")

    cpu, mem = req("cpu"), req("memory")
    restarts = vec(f"round(sum by (cluster) (increase(kube_pod_container_status_restarts_total{{{KSM}}}[24h])))", "cluster")
    bad: dict[str, set[str]] = {}
    for m, _ in prom(f'max by (cluster, namespace, pod) (kube_pod_status_phase{{{KSM}, phase=~"Pending|Failed|Unknown"}}) == 1'
                     f" or max by (cluster, namespace, pod) (kube_pod_container_status_waiting_reason{{{KSM},"
                     f' reason=~"CrashLoopBackOff|ImagePullBackOff|ErrImagePull|CreateContainerConfigError"}}) == 1'):
        bad.setdefault(m.get("cluster", ""), set()).add(f"{m.get('namespace')}/{m.get('pod')}")
    out = {}
    for c in set(cpu) | set(mem):
        out[c] = {"cpu": cpu.get(c), "mem": mem.get(c), "restarts": restarts.get(c, 0),
                  "bad": sorted(bad.get(c, ()))}
    return out


def collect_alerts() -> list[tuple[str, str, int]]:
    q = urllib.parse.urlencode({"active": "true", "silenced": "false", "inhibited": "false"})
    counts: dict[tuple[str, str], int] = {}
    for a in _get_json(f"{AM_URL}/api/v2/alerts?{q}", timeout=30):
        name = a.get("labels", {}).get("alertname", "?")
        if name in IGNORED_ALERTS:
            continue
        key = (name, a.get("labels", {}).get("severity", ""))
        counts[key] = counts.get(key, 0) + 1
    return sorted(((n, s, c) for (n, s), c in counts.items()), key=lambda x: (x[1] != "critical", x[0]))


def collect_visitors() -> dict:
    rows = prom("max by (host, date) (cf_analytics_daily_client_ips_human)")
    by_date: dict[str, dict[str, float]] = {}
    for m, v in rows:
        by_date.setdefault(m["date"], {})[m["host"]] = v
    dates = sorted(d for d in by_date if "__total__" in by_date[d])
    if not dates:
        raise RuntimeError("cf_analytics_daily_client_ips_human 没有数据")
    latest, prev = dates[-1], dates[-8:-1]

    def avg(host: str) -> float | None:
        # 某天没有这个 host 的序列 = 那天它一个请求都没有，按 0 算
        return sum(by_date[d].get(host, 0) for d in prev) / len(prev) if prev else None

    hosts = []
    for host, v in by_date[latest].items():
        # `meirong.dev:443` 这类带端口的 Host 头是少数客户端的写法，不是独立的子域
        if host == "__total__" or ":" in host:
            continue
        hosts.append((host, v, avg(host)))
    hosts.sort(key=lambda x: -x[1])
    return {"date": latest, "total": by_date[latest]["__total__"], "total_avg": avg("__total__"),
            "hosts": hosts, "ok": cf_ok()}


def cf_ok() -> bool:
    """cf-analytics-exporter 最近一轮是否完整成功（访客与流量两节共用）。"""
    health = vec("max(cf_analytics_scrape_success)", "")
    failed = vec("max(cf_analytics_host_days_failed)", "")
    return health.get("") == 1 and not failed.get("")


def collect_traffic() -> dict:
    def by_date(metric: str) -> dict[str, float]:
        return {m["date"]: v for m, v in prom(f"max by (date) ({metric})")}

    byt = by_date("cf_analytics_daily_zone_bytes")
    if not byt:
        raise RuntimeError("cf_analytics_daily_zone_bytes 没有数据")
    reqs = by_date("cf_analytics_daily_zone_requests")
    c_byt = by_date("cf_analytics_daily_zone_cached_bytes")
    c_reqs = by_date("cf_analytics_daily_zone_cached_requests")
    dates = sorted(byt)
    latest, prev = dates[-1], dates[-8:-1]

    def avg(series: dict[str, float]) -> float | None:
        # 与访客不同：这里缺一天是「那天没取到」而不是「那天是 0」，只对有值的天求均值
        vals = [series[d] for d in prev if d in series]
        return sum(vals) / len(vals) if vals else None

    hosts = sorted(((m["host"], v) for m, v in
                    prom(f'max by (host) (cf_analytics_daily_host_bytes{{date="{latest}"}})') if v > 0),
                   key=lambda x: -x[1])
    return {"date": latest, "bytes": byt[latest], "bytes_avg": avg(byt),
            "requests": reqs.get(latest), "requests_avg": avg(reqs),
            "cached_bytes": c_byt.get(latest), "cached_requests": c_reqs.get(latest),
            "hosts": hosts, "ok": cf_ok()}


# ── 推理引擎 ────────────────────────────────────────────────────────────────

# DGX 推理引擎的指标前缀随换栈变（见文件头第 9 条），两族都查，哪族 24h 内有请求就出哪族。
# @J@ 在查询前替换成 job 选择器（这里不用 f-string，PromQL 自己的花括号会撞）。
DGX_JOB = 'job="dgx-inference"'
DGX_ENGINES = {
    "TensorFold": {
        "requests": "sum(increase(tensorfold:requests_started_total{@J@}[24h]))",
        "prompt": "sum(increase(tensorfold:prompt_tokens_total{@J@}[24h]))",
        "cached": "sum(increase(tensorfold:prompt_tokens_cached_total{@J@}[24h]))",
        "gen": "sum(increase(tensorfold:generation_tokens_total{@J@}[24h]))",
        "ttft": "tensorfold:time_to_first_token_seconds_bucket",
        "e2e": "tensorfold:e2e_request_latency_seconds_bucket",
        "running": "max(max_over_time(tensorfold:requests_running{@J@}[24h]))",
        "kv": "max(max_over_time(tensorfold:kv_cache_usage_ratio{@J@}[24h]))",
        "failed": ("sum by (reason) (increase(tensorfold:request_failures_total{@J@}[24h]))", "reason"),
        "refused": ("sum by (reason) (increase(tensorfold:request_refusals_total{@J@}[24h]))", "reason"),
        "model": ("max by (model) (tensorfold:server_info{@J@})", "model"),
    },
    "vLLM": {
        "requests": "sum(increase(vllm:request_success_total{@J@}[24h]))",
        "prompt": "sum(increase(vllm:prompt_tokens_total{@J@}[24h]))",
        "cached": "sum(increase(vllm:prompt_tokens_cached_total{@J@}[24h]))",
        "gen": "sum(increase(vllm:generation_tokens_total{@J@}[24h]))",
        "ttft": "vllm:time_to_first_token_seconds_bucket",
        "e2e": "vllm:e2e_request_latency_seconds_bucket",
        "running": "max(max_over_time(vllm:num_requests_running{@J@}[24h]))",
        "kv": "max(max_over_time(vllm:kv_cache_usage_perc{@J@}[24h]))",
        "failed": ('sum by (finished_reason) (increase(vllm:request_success_total{@J@,finished_reason="error"}[24h]))',
                   "finished_reason"),
        "refused": ("sum(increase(vllm:admission_rejections_total{@J@}[24h]))", ""),
        # 退役的引擎在 5 分钟回看窗外就查不到了，用 last_over_time 才带得出模型名
        "model": ("max by (model_name) (last_over_time(vllm:request_success_total{@J@}[24h]))", "model_name"),
    },
}
# 这几类是客户端自己发错了（参数不合法等），不是引擎的毛病，不进「失败 / 拒绝」
DGX_CLIENT_ERRORS = {"invalid_request"}


def scalar(expr: str) -> float | None:
    """单值查询；没有序列返回 None（与「值是 0」区分：前者是指标不在，后者是真的没有）。"""
    r = prom(expr)
    return r[0][1] if r else None


def counts_by(expr: str, key: str) -> dict[str, float]:
    """按标签取 24h 增量，只留 ≥ 0.5 的（increase 是外推值，会有 0.0002 这类零头）。"""
    return {m.get(key, ""): v for m, v in prom(expr) if v >= 0.5}


def collect_dgx() -> list[dict]:
    out = []
    for engine, spec in DGX_ENGINES.items():
        def q(x, spec=spec):
            return (x[0] if isinstance(x, tuple) else x).replace("@J@", DGX_JOB)

        req = scalar(q(spec["requests"]))
        if req is None:
            continue

        def quant(p: float, bucket: str) -> float | None:
            return scalar(f"histogram_quantile({p}, sum by (le) (increase({bucket}{{{DGX_JOB}}}[24h])))")

        models = [m.get(spec["model"][1]) for m, _ in prom(q(spec["model"]))]
        failed = counts_by(q(spec["failed"]), spec["failed"][1])
        refused = {k: v for k, v in counts_by(q(spec["refused"]), spec["refused"][1]).items()
                   if k not in DGX_CLIENT_ERRORS}
        out.append({
            "engine": engine, "model": next((m for m in models if m), None),
            "requests": req, "prompt": scalar(q(spec["prompt"])), "cached": scalar(q(spec["cached"])),
            "gen": scalar(q(spec["gen"])),
            "ttft50": quant(0.5, spec["ttft"]), "ttft95": quant(0.95, spec["ttft"]),
            "e2e95": quant(0.95, spec["e2e"]),
            "running": scalar(q(spec["running"])), "kv": scalar(q(spec["kv"])),
            "failed": failed, "refused": refused,
        })
    return out


def collect_omlx() -> dict:
    """两台 Mac 的 OMLX 按模型的 24h 用量。返回 {"nodes": {节点: [模型行…]}, "stale": {节点: 快照年龄秒}}。"""
    node_reqs = vec("sum by (nodename) (increase(omlx_alltime_requests_total[24h]))", "nodename")

    def per(metric: str) -> dict[tuple[str, str], float]:
        return {(m.get("nodename", ""), m.get("model", "")): v
                for m, v in prom(f"sum by (nodename, model) (increase({metric}[24h]))")}

    reqs = per("omlx_alltime_model_requests_total")
    prompt = per("omlx_alltime_model_prompt_tokens_total")
    cached = per("omlx_alltime_model_cached_prompt_tokens_total")
    gen = per("omlx_alltime_model_completion_tokens_total")
    gen_s = per("omlx_alltime_model_generation_seconds_total")
    nodes: dict[str, list[dict]] = {}
    for node in sorted(set(node_reqs) - RETIRED_NODES):
        rows = [{"model": model.rsplit("__", 1)[-1], "requests": r,
                 "prompt": prompt.get((n, model)), "cached": cached.get((n, model)),
                 "gen": gen.get((n, model)) or 0, "gen_s": gen_s.get((n, model))}
                for (n, model), r in reqs.items() if n == node and round(r) >= 1]
        rows.sort(key=lambda x: -x["requests"])
        nodes[node] = rows
    stale = vec("time() - max by (nodename) (omlx_alltime_stats_collected_timestamp_seconds)", "nodename")
    return {"nodes": nodes, "stale": stale}


def collect_inference() -> dict:
    return {"dgx": collect_dgx(), "omlx": collect_omlx()}


def secs(v: float | None) -> str:
    if v is None:
        return "—"
    return f"{v * 1000:.0f}ms" if v < 1 else f"{v:.1f}s"


def inference_lines(inf: dict, attention: list[str]) -> list[str]:
    """推理一节的正文；需要人看的异常追加进 attention。"""
    body = ["", "🤖 <b>推理</b> · 过去 24h"]

    if not inf["dgx"]:
        attention.append("DGX 推理引擎没有指标（引擎停了，或换栈后指标前缀变了）")
    for d in inf["dgx"]:
        head = f"<b>DGX</b> {d['engine']}" + (f" · {esc(d['model'])}" if d["model"] else "")
        body.append(head)
        if not round(d["requests"]):
            body.append("24h 无请求")
            continue
        line = f"请求 {human(d['requests'])}"
        if d["prompt"]:
            line += f" · 输入 {human(d['prompt'])}"
            if d["cached"] is not None:
                line += f"（缓存命中 {pct(d['cached'] / d['prompt'])}%）"
        if d["gen"] is not None:
            line += f" · 输出 {human(d['gen'])} tok"
        body.append(line)
        lat = [f"首 token p50 {secs(d['ttft50'])} / p95 {secs(d['ttft95'])}", f"整请求 p95 {secs(d['e2e95'])}"]
        if d["running"] is not None:
            lat.append(f"并发峰值 {d['running']:.0f}")
        if d["kv"] is not None:
            lat.append(f"KV 峰值 {pct(d['kv'])}%")
        body.append(" · ".join(lat))
        for label, bad in (("请求失败", d["failed"]), ("被引擎拒绝", d["refused"])):
            if bad:
                why = "、".join(f"{esc(k)}×{v:.0f}" for k, v in sorted(bad.items(), key=lambda x: -x[1]) if k)
                attention.append(f"DGX {d['engine']} 24h 内 {sum(bad.values()):.0f} 次{label}" + (f"（{why}）" if why else ""))

    omlx = inf["omlx"]
    if not omlx["nodes"]:
        attention.append("OMLX 没有累计用量指标（Mac 上的快照采集链路断了？）")
    for node, rows in omlx["nodes"].items():
        age = omlx["stale"].get(node)
        if age is not None and age > OMLX_STALE_S:
            attention.append(f"{esc(node)} 的 OMLX 用量快照 {age / 3600:.1f} 小时没更新（上面的数字偏低）")
        llm = [r for r in rows if round(r["gen"]) >= 1][:OMLX_TOP_MODELS]
        other = [r for r in rows if round(r["gen"]) < 1]
        if not rows:
            body.append(f"<b>{esc(node)}</b> OMLX · 24h 无请求")
            continue
        for r in llm:
            body.append(f"<b>{esc(node)}</b> OMLX · {esc(r['model'])}")
            line = f"请求 {human(r['requests'])}"
            if r["prompt"]:
                line += f" · 输入 {human(r['prompt'])}"
                if r["cached"] is not None:
                    line += f"（缓存命中 {pct(r['cached'] / r['prompt'])}%）"
            line += f" · 输出 {human(r['gen'])} tok"
            if r["gen_s"]:
                line += f" · 解码 {r['gen'] / r['gen_s']:.0f} tok/s"
            body.append(line)
        if other:
            # 没有 token 产出的是 embedding / rerank / ASR / TTS：只数请求
            tail = " · ".join(f"{esc(r['model'])} ×{r['requests']:.0f}" for r in other[:4])
            if len(other) > 4:
                tail += f" 等 {len(other)} 个"
            body.append((f"另有 {tail}" if llm else f"<b>{esc(node)}</b> OMLX · {tail}"))
    return body


def short_host(h: str) -> str:
    return h[: -len(".meirong.dev")] if h.endswith(".meirong.dev") else h


# ── 拼装 ────────────────────────────────────────────────────────────────────

def build(now: float) -> str:
    today = dt.datetime.fromtimestamp(now, TZ)
    attention: list[str] = []
    body: list[str] = []
    errors: list[str] = []

    hosts: list[dict] = []
    try:
        hosts = collect_hosts(now)
    except Exception as e:  # noqa: BLE001
        errors.append(f"主机负载查询失败：{esc(type(e).__name__)}: {esc(str(e))[:200]}")
    k8s: dict = {}
    try:
        k8s = collect_k8s()
    except Exception as e:  # noqa: BLE001
        errors.append(f"集群 requests 查询失败：{esc(type(e).__name__)}")
    alerts: list | None = None
    try:
        alerts = collect_alerts()
    except Exception as e:  # noqa: BLE001
        errors.append(f"Alertmanager 查询失败：{esc(type(e).__name__)}")
    visitors: dict | None = None
    try:
        visitors = collect_visitors()
    except Exception as e:  # noqa: BLE001
        errors.append(f"访客数据查询失败：{esc(type(e).__name__)}: {esc(str(e))[:200]}")
    inference: dict | None = None
    try:
        inference = collect_inference()
    except Exception as e:  # noqa: BLE001
        errors.append(f"推理用量查询失败：{esc(type(e).__name__)}: {esc(str(e))[:200]}")
    traffic: dict | None = None
    try:
        traffic = collect_traffic()
    except Exception as e:  # noqa: BLE001
        errors.append(f"流量数据查询失败：{esc(type(e).__name__)}: {esc(str(e))[:200]}")

    # 主机
    groups: dict[str, list[dict]] = {}
    for h in hosts:
        groups.setdefault(h["group"], []).append(h)
        attention += host_flags(h)
    order = GROUP_ORDER + sorted(g for g in groups if g not in GROUP_ORDER)
    titles = {g: t for g, t in GROUPS.values()}
    for g in order:
        if g not in groups:
            continue
        title = titles.get(g, f"🖥 <b>{esc(g)}</b>")
        c = k8s.get(GROUP_K8S.get(g, ""))
        if c:
            title += f" · requests CPU {pct(c['cpu'])}% 内存 {pct(c['mem'])}% · 容器重启 {c['restarts']:.0f}"
            if c["mem"] is not None and c["mem"] >= REQ_MEM_WARN:
                attention.append(f"{esc(GROUP_K8S[g])} 内存 requests 已占可分配的 {pct(c['mem'])}%")
            if c["bad"]:
                shown = ", ".join(esc(p) for p in c["bad"][:3])
                more = f" 等 {len(c['bad'])} 个" if len(c["bad"]) > 3 else ""
                attention.append(f"{esc(GROUP_K8S[g])} 异常 pod：{shown}{more}")
        body.append("")
        body.append(title)
        for h in groups[g]:
            body += host_lines(h)

    # 推理
    if inference:
        body += inference_lines(inference, attention)

    # 访客
    if visitors:
        body.append("")
        stale = "" if visitors["ok"] else " ⚠️ 采集不完整"
        body.append(f"🌐 <b>访客</b> · {visitors['date']}（UTC 日，疑似真人 IP）{stale}")
        t, ta = visitors["total"], visitors["total_avg"]
        body.append(f"全站 {t:,.0f}" + (f"（前 7 天均值 {ta:,.0f}）" if ta is not None else ""))
        shown = [x for x in visitors["hosts"] if x[1] > 0][:VISITOR_TOP_N]
        for host, v, a in shown:
            line = f"{esc(short_host(host))} {v:,.0f}"
            if a:
                r = v / a
                if r >= 1.5 or r <= 0.5:
                    line += f" {'↑' if r > 1 else '↓'}{r:.1f}×"
            body.append(line)
            if a is not None and v >= a * VISITOR_SPIKE_RATIO and v - a >= VISITOR_SPIKE_ABS:
                attention.append(f"{esc(short_host(host))} 访客 {v:,.0f}，是前 7 天均值的 {v / max(a, 1):.1f} 倍（可能是爬虫）")
        rest = [x for x in visitors["hosts"] if x[1] > 0][VISITOR_TOP_N:]
        zero = sum(1 for x in visitors["hosts"] if x[1] == 0)
        tail = []
        if rest:
            tail.append(f"其余 {len(rest)} 个子域各 ≤ {rest[0][1]:,.0f}")
        if zero:
            tail.append(f"{zero} 个子域只有监控/爬虫访问")
        if tail:
            body.append(f"<i>{'；'.join(tail)}</i>")

    # 流量
    if traffic:
        body.append("")
        stale = "" if traffic["ok"] else " ⚠️ 采集不完整"
        body.append(f"📡 <b>流量</b> · {traffic['date']}（UTC 日，Cloudflare 边缘）{stale}")
        b, ba = traffic["bytes"], traffic["bytes_avg"]
        r, ra = traffic["requests"], traffic["requests_avg"]
        line = f"回给访客 {size(b)}" + (f"（前 7 天均值 {size(ba)}）" if ba is not None else "")
        if r is not None:
            line += f" · 请求 {human(r)}" + (f"（均值 {human(ra)}）" if ra is not None else "")
        body.append(line)
        cache = []
        if traffic["cached_bytes"] is not None and b:
            cache.append(f"字节 {pct(traffic['cached_bytes'] / b)}%")
        if traffic["cached_requests"] is not None and r:
            cache.append(f"请求 {pct(traffic['cached_requests'] / r)}%")
        if cache:
            body.append("缓存命中：" + " / ".join(cache))
        top = traffic["hosts"][:TRAFFIC_TOP_N]
        if top:
            body.append("最大头：" + " · ".join(f"{esc(short_host(h))} {size(v)}" for h, v in top))
        if ba and b >= ba * TRAFFIC_SPIKE_RATIO and b - ba >= TRAFFIC_SPIKE_ABS:
            big = f"，大头是 {esc(short_host(top[0][0]))} {size(top[0][1])}" if top else ""
            attention.append(f"全站流量 {size(b)}，是前 7 天均值的 {b / ba:.1f} 倍{big}")

    # 头部
    n_up = sum(1 for h in hosts if h["up"])
    head = [f"📊 <b>每日概览</b> · {today:%m-%d} 周{WEEKDAY[today.weekday()]}"]
    status = [f"主机 {n_up}/{len(hosts)} 在线"] if hosts else []
    if alerts is not None:
        status.append(f"告警 {sum(c for _, _, c in alerts)}")
    head.append(" · ".join(status))
    if alerts:
        head.append("🔔 " + "、".join(f"{esc(n)}" + (f"×{c}" if c > 1 else "") for n, _, c in alerts[:6])
                    + ("…" if len(alerts) > 6 else ""))
    head.append("")
    if attention or errors:
        head.append("⚠️ <b>需要注意</b>")
        head += [f"• {a}" for a in attention + errors]
    else:
        head.append("✅ 没有需要注意的")
    foot = ["", "<i>CPU/内存/GPU：24h 均值/最忙 5 分钟 · 盘：最满分区（7 天变化，百分点）· 温度：24h 峰值</i>"]
    return "\n".join(head + body + foot)


# ── 发送 ────────────────────────────────────────────────────────────────────

def chunks(text: str, limit: int = 4000) -> list[str]:
    """Telegram 单条上限 4096 字符；超了按空行切，不把一台主机的两行拆开。"""
    out, cur = [], ""
    for block in text.split("\n\n"):
        cand = f"{cur}\n\n{block}" if cur else block
        if len(cand) > limit and cur:
            out.append(cur)
            cur = block
        else:
            cur = cand
    out.append(cur)
    return [c[:limit] for c in out]


def send(text: str) -> None:
    token = os.environ.get("BOT_TOKEN", "")
    if not token or not CHAT_ID:
        raise SystemExit("BOT_TOKEN / CHAT_ID 未设置")
    for part in chunks(text):
        data = {"chat_id": CHAT_ID, "text": part, "parse_mode": "HTML",
                "link_preview_options": json.dumps({"is_disabled": True})}
        if THREAD_ID:
            data["message_thread_id"] = THREAD_ID
        # ☠️ token 只在进程内拼进 URL，不进 argv（Tetragon 把 argv 送进 Loki）；
        #    出错时也只打印 Telegram 返回的 description，不打印 URL。
        req = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage",
                                     data=urllib.parse.urlencode(data).encode())
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                print(f"telegram HTTP {r.status}, {len(part)} chars")
        except urllib.error.HTTPError as e:
            desc = json.loads(e.read() or b"{}").get("description", "")
            raise SystemExit(f"telegram HTTP {e.code}: {desc}")


def main() -> None:
    now = dt.datetime.now(dt.timezone.utc).timestamp()
    text = build(now)
    if DRY_RUN:
        print(text)
        print(f"\n[{len(text)} chars]", file=sys.stderr)
        return
    send(text)


if __name__ == "__main__":
    main()
