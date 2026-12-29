#!/usr/bin/env python3
"""三台 Mac 的 Qwen Code 与 codex 客户端配置统一：自建模型经 LiteLLM 网关，唯一例外是 codex 的默认（直连 DGX）。

由 playbooks/llm-clients.yaml 用 ansible.builtin.script 在每台上执行（解释器是 Homebrew 的
python3，要 tomllib，≥3.11）。也能在本机直接跑：python3 llm_clients.py [--dry-run]

家人的机器（family 组）只配 Qwen Code、只给它那把 key 白名单里的模型，系统自带的 python3（3.9）就够：
  llm_clients.py --qwen-only --models studio/main
只改 codex、Qwen Code 原样不动：llm_clients.py --codex-only

codex 除了配置文件还写一份模型清单（~/.codex/homelab-models.json），系统提示取自同目录的
codex-fallback-instructions.txt；经 playbook 跑时脚本旁边没有它，由 playbook 先拷进 ~/.codex。

只改「模型 / 网关」那部分，工具自己写回的状态原样保留（qwen 的 ui / ide / hooks，codex 的项目信任、
tui、hooks.state、插件）。改之前备份，没变化就不写。最后一行输出 JSON：{"changed": bool, "actions": [...]}。

为什么不整份下发文件：codex 会把项目信任等状态写回**当前用的那份** profile 文件，整份覆盖 =
每跑一次就要重新点一遍信任。所以 codex 的文件只管顶部那段带标记的托管区，标记以下不碰。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import time
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:  # < 3.11（family 机上的系统 python3）：只有 --qwen-only 能跑，codex 那半要它
    tomllib = None

GATEWAY = "https://llm.meirong.dev/v1"
KEY_ENV = "LITELLM_VK"  # 三台由 chezmoi 写进 ~/.secrets.sh，同一把虚拟 key；不往配置文件里写密钥
CTX = 262144

# 三台完全一致。第一条是默认：studio/main，LITELLM_VK 带 aliases，改道到 homelab/studio-first（Studio → DGX）。
# dgx/main 只打 DGX、不降级。实际是哪个模型看响应头 x-litellm-model-name。
# 2026-12-05 前默认是 DeepSeek-V4.1-Flash-1017（同日从网关删掉；对这把 key 它本来也改道到同一组）。
# 第三项是 Qwen Code 的 generationConfig.modalities（None = 不写）。不写时 qwen 按模型名猜：先去掉最后一个 /
# 及之前的部分（studio/main、dgx/main 都成了 main），一个都猜不中，就当纯文本模型，图片被换成
# 「[Unsupported image file …]」占位文本发出去。2026-12-06 经网关发图实测：Studio（Qwen4-35B-A3B）和
# DGX（Qwen3.8-Flash-Next）都认得出颜色；2026-12-29 Studio 换成 Muse Glimmer 1.5，直连复测也认得出。
# 只开 image，video 没测过。换模型时重测这一列。
MODELS = [
    ("studio/main", "Mac Studio 当前主力（网关：Studio → DGX 自动降级）", {"image": True}),
    ("dgx/main", "DGX 当前主力（网关，只打 DGX、不降级）", {"image": True}),
]
# 网关自己会降级，客户端没必要再重试 8 次：上游真全挂时，8 次指数退避会让每个请求先卡约 35 秒才报错。
QWEN_GEN = {"contextWindowSize": CTX, "timeout": 300000, "maxRetries": 3}


def qwen_gen(modalities: dict | None) -> dict:
    return {**QWEN_GEN, "modalities": dict(modalities)} if modalities else dict(QWEN_GEN)

# codex：默认（不带 -p）**直连 DGX**、推理档位 max；-p litellm|studio 经网关打 studio/main。
# 2026-12-19 用户定：先是默认改走网关的 dgx/main（max 档；此前默认是 11-15 定的 ChatGPT 登录），同日又改成直连。
# 为什么直连：homelab → DGX 那一跳没有 Tailscale 直连、走 DERP 中继，上传很慢；DGX 的 TensorFold 读请求体有时限，
# codex 长会话的大请求经网关传不完，间歇 400 `incomplete request body`。M5 → DGX 同样走中继，但少了最慢的那一跳，
# 余量大了些，不是根治。同日 DGX 那侧上了 nginx 缓冲入口 :8001（先收完请求体再转给引擎），这里改打 :8001，
# 读体时限不再触发；直连仍保留（用户定的），实测与判别方法见 docs/reference/litellm-upstreams.md。
# 直连的代价：不进网关的 spend log、不受 key 白名单与限流管、DGX 宕机不降级。
# 档位原样发成 Responses 的 reasoning.effort：非法值被 DGX 400 打回（12-19 实测）。
# DGX 不看请求里的 model（任何名字都由当前模型作答，12-19 实测），所以 slug 沿用 dgx/main，DGX 换模型这里不用改；
# 只有 DGX 主节点换地址才改 DGX_DIRECT（真相源：cloud/oracle/manifests/litellm/litellm.yaml 里 dgx/main 的 api_base）。
# 换栈时引擎端口变了也不用改：:8001 由 DGX 那边的 `make ingress-install` 跟上。
DGX_DIRECT = "http://100.97.87.120:8001/v1"
CODEX_PROVIDERS = {  # provider 名 → (显示名, base_url, env_key；None = 不发 Authorization，DGX 不鉴权)
    "litellm": ("LiteLLM (llm.meirong.dev)", GATEWAY, KEY_ENV),
    "dgx": ("DGX 直连（不经网关）", DGX_DIRECT, None),
}
CODEX_DEFAULT = ("dgx/main", "max", "dgx")
CODEX_PROFILES = {  # profile 名 → (模型, reasoning_effort, provider)
    "litellm": ("studio/main", "high", "litellm"),   # 与 studio 相同；名字留着，免得改肌肉记忆
    "studio": ("studio/main", "high", "litellm"),
}
# 退役的 profile：DGX 直连（12-07 退役；12-19 起直连 DGX 是默认，不再单开 profile）、DGX 单机实验端点、M2 直连、
# 本机 OMLX，以及经网关指名 M2 的 mac（2026-12-07，M2 不再有对话模型）。信任记录并进 litellm。
CODEX_RETIRED_PROFILES = ["dgx", "fndgx", "m2", "local", "mac"]

# codex 的模型清单（model_catalog_json）。没有清单时 codex 对网关别名报「Model metadata for … not found」，
# 改用内置的保底元数据。清单一旦给出就是全部：codex 不再用自带的 GPT 清单、只按 slug 精确匹配，所以网关别名
# 都要列上（ChatGPT 的模型从此也查不到元数据，默认已不走 ChatGPT）。字段照抄保底元数据（codex-rs/models-manager/
# src/model_info.rs 的 model_info_from_slug），只改名字、说明、上下文与档位：12-19 的实测就是在保底元数据下跑的。
# 系统提示也是保底模式实际发出的那份：codex-fallback-instructions.txt = openai/codex 的
# codex-rs/models-manager/prompt.md（Apache-2.0；rust-v0.172.0 / 0.174.0 / 0.179.0 逐字相同）去掉
# 「## Planning」「## `update_plan`」两节。没有清单时 codex 自己删这两节（update_plan 工具没开），有清单就当
# 自定义提示原样发（core/src/session/mod.rs 的 get_prompt_base_instructions）。12-19 原样发整份时，DS 改文件
# 那次把 apply_patch 当正文吐了出来、文件没动；删掉后连跑两次都对。升 codex 后对一下上游 prompt.md 改没改。
CODEX_CATALOG = "homelab-models.json"
CODEX_INSTRUCTIONS = "codex-fallback-instructions.txt"
EFFORTS = ["none", "minimal", "low", "medium", "high", "xhigh", "max"]  # DGX（12-19）与 Studio（12-05）七档都收
CODEX_MODELS = {  # slug → (说明, 上下文, 自动压缩阈值；None = codex 默认的上下文 90%)
    "dgx/main": ("DGX 当前主力（直连，不经网关、不降级）", 524288, None),  # 与网关的声明一致：512k（12-19）
    "studio/main": ("Mac Studio 当前主力（网关：Studio → DGX 自动降级）", CTX, 200000),  # 沿用改前的 profile 值
}
# ChatGPT 的 apps/connectors 工具名带 . 和 /，开着它打 DGX 整轮 400（12-19 实测），三个文件都关。
APPS_OFF = "apps = false  # llm-clients：apps 的工具名自建上游不收（400）"

BEGIN = "# >>> homelab llm-clients >>>"
END = "# <<< homelab llm-clients <<<"
NOTE = ("# 由 homelab 仓库 macbook/ansible/playbooks/llm-clients.yaml 管理（just llm-clients），"
        "这段会被下次运行覆盖；标记以下归 codex 自己写。")

HOME = Path.home()
STAMP = time.strftime("%Y%m%d-%H%M%S")
DRY = "--dry-run" in sys.argv
QWEN_ONLY = "--qwen-only" in sys.argv
CODEX_ONLY = "--codex-only" in sys.argv
actions: list[str] = []


def backup(path: Path, root: Path) -> None:
    dest = root / f"backup-llm-clients-{STAMP}"
    if not DRY:
        dest.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, dest / path.name)


def write(path: Path, text: str, root: Path) -> None:
    old = path.read_text() if path.exists() else None
    if old == text:
        return
    if old is not None:
        backup(path, root)
    if not DRY:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    actions.append(f"wrote {path}")


def retire(path: Path, root: Path) -> None:
    if not path.exists():
        return
    backup(path, root)
    if not DRY:
        path.unlink()
    actions.append(f"removed {path} (backed up)")


# ── Qwen Code ──────────────────────────────────────────────────────────────────
def qwen() -> None:
    path = HOME / ".qwen" / "settings.json"
    d = json.loads(path.read_text()) if path.exists() else {"$version": 4}
    before = json.dumps(d, sort_keys=True)

    d.setdefault("modelProviders", {})["openai"] = [
        {"id": mid, "name": name, "baseUrl": GATEWAY, "envKey": KEY_ENV, "generationConfig": qwen_gen(mods)}
        for mid, name, mods in MODELS
    ]
    d["model"] = {"name": MODELS[0][0], "baseUrl": GATEWAY, "generationConfig": qwen_gen(MODELS[0][2])}
    # 启动时真正决定打哪的是 security.auth.baseUrl，不是 model.baseUrl
    auth = d.setdefault("security", {}).setdefault("auth", {})
    auth["selectedType"] = "openai"
    auth["baseUrl"] = GATEWAY
    auth.pop("apiKey", None)  # 占位 key 会盖过 envKey（401）；真 key 也不该躺在这里

    env = d.get("env", {})
    for k in [k for k, v in env.items() if v == "dummy" or k == KEY_ENV]:
        env.pop(k)  # 占位 key 都已无条目引用；LITELLM_VK 从 ~/.secrets.sh 来，不留文件副本
    if "env" in d and not env:
        d.pop("env")

    servers = d.get("mcpServers", {})
    for name in [n for n, s in servers.items() if s.get("cwd") and not Path(s["cwd"]).is_dir()]:
        servers.pop(name)  # cwd 已不存在的 MCP 每次启动都报失败
        actions.append(f"qwen: dropped MCP server {name!r} (cwd gone)")
    if "mcpServers" in d and not servers:
        d.pop("mcpServers")

    if json.dumps(d, sort_keys=True) != before:
        write(path, json.dumps(d, ensure_ascii=False, indent=2) + "\n", path.parent)


# ── codex（TOML 按文本处理，写回前用 tomllib 校验）─────────────────────────────
HEADER = re.compile(r"^\[\[?\s*([^\]]+?)\s*\]\]?\s*(#.*)?$")


def strip_managed(text: str) -> str:
    return re.sub(rf"(?s){re.escape(BEGIN)}.*?{re.escape(END)}\n?", "", text)


def split(text: str) -> tuple[list[str], list[tuple[str, list[str]]]]:
    """(顶层行, [(表名, 表的全部行)])；表名按原文去掉方括号。"""
    pre: list[str] = []
    tables: list[tuple[str, list[str]]] = []
    for line in text.splitlines():
        m = HEADER.match(line)
        if m:
            tables.append((m.group(1), [line]))
        elif tables:
            tables[-1][1].append(line)
        else:
            pre.append(line)
    return pre, tables


def join(tables: list[tuple[str, list[str]]]) -> str:
    return "\n".join(line for _, lines in tables for line in lines).strip("\n")  # 原样保留表间空行


def under(name: str, prefix: str) -> bool:
    return name == prefix or name.startswith(prefix + ".")


def assemble(managed: str, rest: str) -> str:
    text = managed.rstrip("\n") + "\n"
    if rest.strip():
        text += "\n" + rest.strip("\n") + "\n"
    tomllib.loads(text)  # 不合法就在这里抛错，文件不会被写
    return text


# 托管区写的顶层键；托管区外若还有同名键（旧版托管区留下的、手写的）一律去掉，否则 TOML 重复键
CODEX_TOP_KEYS = {"model", "model_provider", "model_reasoning_effort", "model_catalog_json", "web_search",
                  "model_context_window", "model_auto_compact_token_limit"}


def codex_block(model: str, effort: str, provider: str, features: bool) -> str:
    """基础配置与各 profile 共用的托管区。上下文、压缩阈值交给模型清单，这里不写。"""
    name, base_url, env_key = CODEX_PROVIDERS[provider]
    lines = [
        BEGIN, NOTE,
        f'model = "{model}"',
        f'model_provider = "{provider}"',
        f'model_reasoning_effort = "{effort}"',
        f'model_catalog_json = "{HOME / ".codex" / CODEX_CATALOG}"',
        'web_search = "disabled"',  # OpenAI 托管的工具，自建上游不认
        "",
        f"[model_providers.{provider}]",
        f'name = "{name}"',
        f'base_url = "{base_url}"',
        *([f'env_key = "{env_key}"'] if env_key else []),
        'wire_api = "responses"',
    ]
    if features:
        lines += ["", "[features]", APPS_OFF]
    return "\n".join([*lines, END])


def codex_catalog(root: Path) -> None:
    beside = Path(__file__).resolve().with_name(CODEX_INSTRUCTIONS)
    src = beside if beside.exists() else root / CODEX_INSTRUCTIONS
    if not src.exists():
        sys.exit(f"缺 {CODEX_INSTRUCTIONS}：本机跑放在脚本旁边，经 playbook 跑由它先拷进 ~/.codex")
    instructions = src.read_text()
    efforts = {CODEX_DEFAULT[0]: CODEX_DEFAULT[1], **{m: e for m, e, _ in CODEX_PROFILES.values()}}
    models = []
    for priority, (slug, (desc, ctx, compact)) in enumerate(CODEX_MODELS.items(), 1):
        m = {
            "slug": slug, "display_name": slug, "description": desc,
            "default_reasoning_level": efforts.get(slug, "high"),
            "supported_reasoning_levels": [{"effort": e, "description": e} for e in EFFORTS],
            # 以下照抄 model_info_from_slug 的保底值
            "shell_type": "unified_exec", "visibility": "list", "supported_in_api": True, "priority": priority,
            "availability_nux": None, "upgrade": None,
            "model_messages": {"instructions_template": instructions},
            "include_skills_usage_instructions": False, "include_plugin_usage_instructions": False,
            "include_apps_usage_instructions": False, "default_reasoning_summary": "auto",
            "support_verbosity": False, "default_verbosity": None, "apply_patch_tool_type": None,
            "web_search_tool_type": "text", "truncation_policy": {"mode": "bytes", "limit": 10000},
            "context_window": ctx, "max_context_window": ctx, "effective_context_window_percent": 95,
            "experimental_supported_tools": [], "input_modalities": ["text", "image"],
        }
        if compact:
            m["auto_compact_token_limit"] = compact
        models.append(m)
    write(root / CODEX_CATALOG, json.dumps({"models": models}, ensure_ascii=False, indent=2) + "\n", root)


def codex() -> None:
    root = HOME / ".codex"  # 还没跑过 codex 的机器（Studio）也先把配置放好，首次启动就是对的

    # 1) 收集要退役的 profile 的信任记录与它们引用的 catalog
    migrated: dict[str, list[str]] = {}
    catalogs: set[Path] = set()
    for name in CODEX_RETIRED_PROFILES:
        p = root / f"{name}.config.toml"
        if not p.exists():
            continue
        data = tomllib.loads(p.read_text())
        if data.get("model_catalog_json"):
            catalogs.add(Path(os.path.expanduser(data["model_catalog_json"])))
        _, tables = split(p.read_text())
        for tname, lines in tables:
            if under(tname, "projects"):
                migrated.setdefault(tname, lines)

    # 2) 模型清单先落地，配置文件才指向它（清单缺失时 codex 起不来）
    codex_catalog(root)

    # 3) 基础配置：默认模型（直连 DGX 的 dgx/main）进托管区；清掉坏掉的 MCP
    base = root / "config.toml"
    text = strip_managed(base.read_text()) if base.exists() else ""
    data = tomllib.loads(text) if text else {}
    dead_mcp = {n for n, s in data.get("mcp_servers", {}).items()
                if isinstance(s, dict) and s.get("cwd") and not Path(os.path.expanduser(s["cwd"])).is_dir()}
    pre, tables = split(text)
    kept_pre = [l for l in pre
                if l.strip() and not l.lstrip().startswith("#") and l.split("=")[0].strip() not in CODEX_TOP_KEYS]
    keep = []
    for tname, lines in tables:
        if any(under(tname, f"model_providers.{p}") for p in CODEX_PROVIDERS):  # 托管区会重新写
            continue
        if any(under(tname.replace('"', ""), f"mcp_servers.{n}") for n in dead_mcp):
            continue
        if tname == "features":
            lines = [lines[0], APPS_OFF, *(l for l in lines[1:] if not re.match(r"\s*apps\s*=", l))]
        keep.append((tname, lines))
    # [features] 放托管区外：herdr 的 integration、codex 自己都会往这张表写键（hooks = …），
    # 放进托管区的话下次运行会被连同托管区一起删掉。没有这张表就在末尾补一张。
    if not any(t == "features" for t, _ in keep):
        keep.append(("features", ["", "[features]", APPS_OFF]))
    for n in dead_mcp:
        actions.append(f"codex: dropped MCP server {n!r} (cwd gone)")
    managed = codex_block(*CODEX_DEFAULT, features=False)
    # 托管区以表结尾，托管区外的顶层键得放在它前面，不然会落进 [model_providers.litellm]
    text = assemble(managed, join(keep))
    if kept_pre:
        text = "\n".join(kept_pre) + "\n\n" + text
        tomllib.loads(text)
    write(base, text, root)

    # 4) 网关 profile：托管区 + 保留 codex 写的表（项目信任、tui、hooks.state）
    for name, (model, effort, provider) in CODEX_PROFILES.items():
        p = root / f"{name}.config.toml"
        text = strip_managed(p.read_text()) if p.exists() else ""
        _, tables = split(text)  # 顶层行全部由托管区接管
        keep = [(t, l) for t, l in tables if not (under(t, "model_providers") or under(t, "features"))]
        if name == "litellm":
            have = {t for t, _ in keep}
            keep += [(t, l) for t, l in migrated.items() if t not in have]
        write(p, assemble(codex_block(model, effort, provider, features=True), join(keep)), root)

    # 5) 退役直连 profile 与它们的 catalog（都先备份）
    for name in CODEX_RETIRED_PROFILES:
        retire(root / f"{name}.config.toml", root)
    for c in catalogs:
        if c.parent == root:
            retire(c, root)


def pick_models() -> None:
    """--models a,b：只留这几个（顺序仍按 MODELS，第一条是默认）。key 白名单没有的模型，选了就 403。"""
    global MODELS
    if "--models" not in sys.argv:
        return
    wanted = sys.argv[sys.argv.index("--models") + 1].split(",")
    unknown = set(wanted) - {m[0] for m in MODELS}
    if unknown:
        sys.exit(f"unknown model(s): {sorted(unknown)}")
    MODELS = [m for m in MODELS if m[0] in wanted]


if __name__ == "__main__":
    pick_models()
    if QWEN_ONLY and CODEX_ONLY:
        sys.exit("--qwen-only 与 --codex-only 只能选一个")
    if not QWEN_ONLY and tomllib is None:
        sys.exit("codex 的配置要 tomllib（Python >= 3.11）；只配 Qwen Code 用 --qwen-only")
    if not CODEX_ONLY:
        qwen()
    if not QWEN_ONLY:
        codex()
    print(json.dumps({"changed": bool(actions), "dry_run": DRY, "actions": actions}, ensure_ascii=False))
