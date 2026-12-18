# Homelab 宿主机功耗与散热 (Homelab Host Power & Thermal)

> Last updated: 2026-12-18
> Status: 生效事实
> Scope: homelab 的物理宿主（Proxmox `pve`，Ryzen 5600H 笔记本）。homelab 温度/功耗/内存容量约束的
> **唯一真相源**，AGENTS/ARCHITECTURE/security 里的硬约束从这里引用，别在别处再写一份数字。

## 物理形态

- 宿主机是 Ryzen 5600H 笔记本（Proxmox VE `pve`，192.168.50.4 / TS 100.118.193.51），
  只跑一个 k8s-node VM（VMID 100，10 vCPU / 13GB，cputype=host）。
- ⚠️ **唯一上行是一块 USB 网卡**（Realtek RTL8153，`enx00e04c6803c7`，`vmbr0` 的唯一 bridge-port；板载 Wi-Fi 不用）。
  ifupdown2 只在开机那一刻配 bridge-ports，网卡晚到或运行中重新枚举都会让整机离网，靠
  `pve-uplink-attach@<网卡>.service` 在网卡每次出现时挂回网桥（`cd proxmox/ansible && just pve-network`，
  [事故记录](../records/2026-12-07-pve-usb-uplink-late-enumeration.md)）。它的 USB autosuspend 由 `just power-tune-pve1` 关掉。
  运行中还可能卡在 USB 协议错误（`r8152 … Tx status -71`）、不掉线也不重新枚举：`pve-uplink-watchdog@<网卡>.timer`
  在网关连续约 2 分钟不通且内核报这类错误时做 USB 复位（同一个 playbook），复位过就响 `PveUplinkWatchdogReset`
  （[事故记录](../records/2026-12-12-pve-usb-nic-tx-eproto.md)）。
- **风扇由 BIOS/EC 控制，不暴露给 OS**（hwmon 只有 `ADP0 / BAT0 / nvme / k10temp / amdgpu`），
  软件层改不了风冷曲线。
- 环境：新加坡，室温 ~30°C。

## 内存容量（宿主 → VM 的分配链）

| 层 | 值 | 出处 / 判据 |
|----|----|-----------|
| 物理 | 16GB（2×8GB SO-DIMM，两槽插满） | `dmidecode -t 17`；`-t 16` 报 `Maximum Capacity: 16 GB`。⚠️ 「5600H 通常能上 32GB」未针对本机型验证，下单前先核实 Lenovo 该型号规格（BIOS `GZCN14WW`, 2021-02-03） |
| OS 可见 | 15.0GB（`MemTotal`） | 差额是核显（Cezanne/Vega）UMA 显存，已在 BIOS 收到 512MB。无头服务器，核显显存纯属浪费 |
| k8s-node VM | 13312MB 硬分配，`balloon: 0` | 真值是 `proxmox/terraform/variables.tf` 的默认值。**不该开 balloon**：kubelet 按 MemTotal 算 allocatable，balloon 收走的它看不见 |
| 宿主余量 | 薄，别再挤 | ⚠️ 以 `free -m` 的 available 为准，别写死数字，也别信 `kubectl top node`（那是 requests 视角）。swap 常驻 1G 左右**不是抖动**：`/proc/pressure/memory` 全零、`vmstat` 无换入换出，是 pve 守护进程的冷页 |

> 加组件前的判据不是「VM 里还有多少 requests 没分配」，而是**宿主还剩多少 available**，
> 两者能差好几百 Mi。requests/limits 的原则见 [k8s-qos-resource-management.md](k8s-qos-resource-management.md)。

## 当前生效的省电配置

| 项 | 值 |
|----|----|
| 调频驱动 | `amd-pstate-epp`（active） |
| governor | `powersave` |
| energy_performance_preference | `power`（最省电档） |
| 频率 | min 1.108 GHz / max 封顶 2.8 GHz（5600H 原生 boost 4.2GHz） |
| iGPU | amdgpu DPM 强制 `low`，空闲 PPT 4–14W |

governor / EPP / min-freq 已是该平台的最优档位，**不需要再往下调**。持久化在 `proxmox/ansible/playbooks/power-tune-pve1.yaml`
（`cpu-epp-power` / `amdgpu-dpm-low` 两个 unit）与 `power-optimize.yaml`（关 turbo boost），
`cd proxmox/ansible && just power-tune-pve1` 可重复执行。

实测稳态（2026-12-18，2.8GHz 封顶 + 重负载分流至 `k8s-worker-106` / `oracle-k3s` 后）：CPU Tctl 稳态 ~55°C
（7 天均值 54.9°C、P95 58.4°C、峰值 69.9°C）、iGPU edge ~49–50°C、NVMe ~43°C；CPU RAPL package ~6–7W，
整机墙上估算 ≈ 25W。温度距 5600H 降频线（95°C）/ crit（105°C）余量充足，**已不构成日常瓶颈**——但前提是
保持 2.8GHz 封顶与工作负载显式 CPU limits；**当前首要硬件硬约束是 16GB 内存余量**（宿主 available 仅 ~560MB）。

## 降温度抓手（若未来温度反弹，按收益排序）

1. **物理散热**（收益最大，也是唯一能显著拉低空闲温度的手段）：清灰 + 换硅脂（用了几年，硅脂老化是主要
   嫌疑）、垫高并保证出风口通畅、开空调。
2. **软件**（削峰值负载，对空闲帮助有限）：
   - 频率上限 2.8 → ~2.2–2.4GHz：改 `power-tune-pve1.yaml` 里 `cpu-epp-power` 的 `2800000`。平均负载低，无体感
   - 限 k8s VM 瞬时突发：在 `pve` 上 `qm set 100 --cpulimit 500`（目前未设，kvm 会瞬时飙到 ~3 核）
   - 周期尖峰源（trivy 扫描 / restic 备份 / Prometheus 评估）错峰
3. **不用动**：iGPU / NVMe 不是热源。

## 监控

- 宿主温度/磁盘温度：node-exporter + smartctl（192.168.50.4）→ Grafana `Hardware` 看板。
- 功耗：`node_rapl_package_joules_total{cluster="homelab"}` → `Hardware` 的 Power Overview 看板。
  ☠️ `energy_uj` 自内核 5.10 起 root-only（PLATYPUS 缓解，CVE-2020-8694），node_exporter 以非特权用户跑，
  读不到时 `node_scrape_collector_success{collector="rapl"} 0`，一条 `node_rapl_*` 都不产出且完全静默。
  放权靠 udev 规则把 `energy_uj` 给 `node_exporter` 组（`proxmox/ansible/playbooks/node-exporter-deploy.yaml`
  两个 play 均有，playbook 内置断言防回归），别删。
  ⚠️ 排查同类问题**先看 `node_scrape_collector_success{collector="..."}`**，别只看指标有没有。
- ⚠️ Ryzen 的 powercap 只有 `package-0` + `core` 两个域，没有 dram/uncore（storage-106 是 Intel，四个域齐全）。
  查不到 pve 的 DRAM 功耗是硬件如此，不是故障。

## 相关

- [cost-and-rightsizing.md](cost-and-rightsizing.md) — 功耗定价模型（45W 占位、校准步骤）
- [security.md](security.md) — 安全组件「fail-open + 控 CPU」硬约束出处
- [networking-ingress.md](networking-ingress.md) — 宿主机地址速查
