#!/usr/bin/env python3
"""把一台 Mac 上 OMLX 的「模型清单 + 一小撮运行时设置」同步成 vars/omlx-models.yaml 里声明的样子。

由 playbooks/omlx-models.yaml 用 ansible.builtin.script 在目标机上执行（系统自带 /usr/bin/python3，3.9，
只用标准库）。声明用 --desired 传入（JSON，不含密钥）；API key 在本机从 ~/.omlx/settings.json 现读，
不经命令行、不打印。

做什么（只增不删）：
  1. 声明了但磁盘上没有的模型：经 OMLX 自己的 admin API 下载（POST /admin/api/hf/download），
     下完把 <models>/<org>/<name>/ 改成平铺的 <models>/<id>/（下载器固定落两层，对外 ID 会变成裸名，
     而网关与 Open Notebook 用的是平铺的 org__name），再 POST /admin/api/reload。
  2. 声明了的每模型设置（ttl、采样、dflash …）与全局设置（内存档位/上限、并发）：和线上当前值逐键比，
     不一致才写回，写回后再读一遍确认。没声明的键一概不碰，所以 admin 面板里改过但这里没写的东西不会被动。
  3. 磁盘上有、声明里没有的模型只列出来（unmanaged），绝不删：删模型是人的决定。

不做：升级 OMLX（omlx.yaml 的事，且 state=present）；下载 DFlash 草稿模型（OMLX 没有这个 API，
只校验 dflash_draft_model 指的目录存在）；碰 gated 仓库（没配 HF token）。

--check 只算差异、不写任何东西。最后一行是 `RESULT {json}`，playbook 靠它判断 changed / failed。
"""
import argparse
import json
import os
import shutil
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

POLL_SECONDS = 10
DOWNLOAD_TIMEOUT = 90 * 60
MIN_FREE_GIB = 20


def log(msg):
    print(msg, flush=True)


class Api:
    def __init__(self, port, key):
        self.base = "http://127.0.0.1:%d" % port
        self.key = key

    def call(self, method, path, body=None, timeout=60):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(
            self.base + path, method=method, data=data,
            headers={"Authorization": "Bearer " + self.key, "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as e:
            raise RuntimeError("%s %s -> HTTP %d: %s" % (method, path, e.code, e.read().decode(errors="replace")[:300])) from None
        return json.loads(raw) if raw else {}


def wait_up(api):
    for _ in range(30):
        try:
            api.call("GET", "/api/status", timeout=5)
            return
        except Exception:  # noqa: BLE001 — 服务可能刚重启
            time.sleep(2)
    raise RuntimeError("OMLX 在 127.0.0.1 上 60s 内没有响应（服务没起来？先跑 just omlx）")


def model_id(m):
    return m.get("id") or m["repo"].replace("/", "__")


def list_models(api):
    d = api.call("GET", "/admin/api/models")
    items = d.get("models", d) if isinstance(d, dict) else d
    return {it["id"]: it for it in items}


def download(api, repo):
    task = api.call("POST", "/admin/api/hf/download", {"repo_id": repo})["task"]
    tid = task["task_id"]
    end = time.time() + DOWNLOAD_TIMEOUT
    last = None
    while time.time() < end:
        # 必须按 task_id 找：已完成的旧任务一直留在列表里，按仓库名找会把上一次的「completed」当成这一次。
        tasks = api.call("GET", "/admin/api/hf/tasks").get("tasks", [])
        t = next((x for x in tasks if x.get("task_id") == tid), None)
        if t:
            if t["status"] == "completed":
                return
            if t["status"] in ("failed", "error", "cancelled"):
                raise RuntimeError("下载 %s %s：%s" % (repo, t["status"], t.get("error") or ""))
            pct = int(t.get("progress") or 0)
            if pct != last and pct % 10 == 0:
                log("    %s %s%%" % (repo, pct))
                last = pct
        time.sleep(POLL_SECONDS)
    raise RuntimeError("下载 %s 超过 %d 分钟仍未完成" % (repo, DOWNLOAD_TIMEOUT // 60))


def flatten(models_dir, repo, mid):
    org, name = repo.split("/", 1)
    nested = os.path.join(models_dir, org, name)
    flat = os.path.join(models_dir, mid)
    if os.path.isdir(flat):
        return
    if not os.path.isdir(nested):
        raise RuntimeError("下载完成但找不到 %s（也没有 %s）：下载器的落点变了？" % (nested, flat))
    os.rename(nested, flat)
    try:
        os.rmdir(os.path.join(models_dir, org))  # 空了才删，不空 rmdir 会拒绝
    except OSError:
        pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--desired", required=True, help="JSON：{global: {section: {key: value}}, models: [{repo, id?, settings?}]}")
    ap.add_argument("--check", action="store_true", help="只算差异，不改任何东西")
    args = ap.parse_args()
    want = json.loads(args.desired)

    settings = json.load(open(os.path.expanduser("~/.omlx/settings.json")))
    models_dir = settings.get("model", {}).get("model_dir") or os.path.expanduser("~/.omlx/models")
    api = Api(int(settings["server"]["port"]), settings["auth"]["api_key"])
    del settings  # 里面有 key，不再留着

    changed, errors = [], []
    wait_up(api)

    # ── 1. 模型文件 ──────────────────────────────────────────────
    declared = [(model_id(m), m) for m in want.get("models", [])]
    reload_needed = False
    for mid, m in declared:
        if os.path.isdir(os.path.join(models_dir, mid)):
            continue
        changed.append("download %s -> %s" % (m["repo"], mid))
        if args.check:
            continue
        free_gib = shutil.disk_usage(models_dir).free / 2**30
        if free_gib < MIN_FREE_GIB:
            errors.append("%s：磁盘只剩 %.0f GiB（< %d），不下载" % (mid, free_gib, MIN_FREE_GIB))
            continue
        try:
            log("  下载 %s" % m["repo"])
            download(api, m["repo"])
            flatten(models_dir, m["repo"], mid)
            reload_needed = True
        except Exception as e:  # noqa: BLE001
            errors.append("%s：%s" % (mid, e))
    if reload_needed:
        # ☠️ reload 会把所有已加载的模型立即卸载（日志 `Unloading model: … (immediate abort)`，2026-12-29 实测），
        # 生产模型也在内，下一个请求要等它重新载入。只在真下载了新模型时才调。
        api.call("POST", "/admin/api/reload")

    # ── 2. 每模型设置 ────────────────────────────────────────────
    current = list_models(api)
    for mid, m in declared:
        wanted = m.get("settings") or {}
        draft = wanted.get("dflash_draft_model")
        if draft and not os.path.isdir(draft):
            errors.append("%s：dflash_draft_model 指向的目录不存在：%s（OMLX 没有下载草稿的 API，需手工放好）" % (mid, draft))
        if not wanted:
            continue
        item = current.get(mid)
        if item is None:
            if not args.check:
                errors.append("%s：模型不在 OMLX 的列表里（重新扫描后仍没有），设置没法写" % mid)
            else:
                changed.append("settings %s: 模型尚未下载，设置待下载后再比" % mid)
            continue
        have = item.get("settings") or {}
        drift = {k: v for k, v in wanted.items() if have.get(k) != v}
        if not drift:
            continue
        changed.append("settings %s: %s" % (mid, ", ".join("%s %r→%r" % (k, have.get(k), v) for k, v in drift.items())))
        if args.check:
            continue
        # PUT 是合并语义（2026-12-22 在 0.8.8 上实测：只发 ttl_seconds，之前设的 temperature 保留），
        # 请求体按 schema 严格校验（additionalProperties: false）。所以只发有差异的声明键：
        # 不能把 GET 回来的整份设置原样送回去，里面的 display_name / description / active_profile_name 是只读字段，会 422。
        try:
            api.call("PUT", "/admin/api/models/%s/settings" % urllib.parse.quote(mid, safe=""), drift)
            after = list_models(api).get(mid, {}).get("settings") or {}
            bad = [k for k, v in drift.items() if after.get(k) != v]
            if bad:
                errors.append("%s：写回后回读仍不一致：%s" % (mid, ", ".join(bad)))
        except Exception as e:  # noqa: BLE001
            errors.append("%s：写设置失败：%s" % (mid, e))

    # ── 3. 全局设置 ──────────────────────────────────────────────
    gs = api.call("GET", "/admin/api/global-settings")
    flat_drift = {}
    for sec, kv in (want.get("global") or {}).items():
        for k, v in kv.items():
            if (gs.get(sec) or {}).get(k) != v:
                flat_drift[k] = (sec, (gs.get(sec) or {}).get(k), v)
    if flat_drift:
        changed.append("global: " + ", ".join("%s.%s %r→%r" % (s, k, o, n) for k, (s, o, n) in flat_drift.items()))
        if not args.check:
            try:
                api.call("POST", "/admin/api/global-settings", {k: n for k, (_, _, n) in flat_drift.items()})
                gs2 = api.call("GET", "/admin/api/global-settings")
                bad = [k for k, (s, _, n) in flat_drift.items() if (gs2.get(s) or {}).get(k) != n]
                if bad:
                    errors.append("全局设置写回后回读仍不一致：%s" % ", ".join(bad))
            except Exception as e:  # noqa: BLE001
                errors.append("写全局设置失败：%s" % e)

    # ── 4. 声明里没有的模型：只报告 ───────────────────────────────
    known = {mid for mid, _ in declared}
    unmanaged = sorted(i for i in list_models(api) if i not in known)

    result = {"changed": changed, "unmanaged": unmanaged, "errors": errors, "check": args.check}
    print("RESULT " + json.dumps(result, ensure_ascii=False))
    return 1 if errors else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # noqa: BLE001
        print("RESULT " + json.dumps({"changed": [], "unmanaged": [], "errors": [str(e)], "check": False}, ensure_ascii=False))
        sys.exit(1)
