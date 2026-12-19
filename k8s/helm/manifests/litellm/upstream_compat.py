"""upstream_compat — 把发往某个上游的请求改写成「这个上游声明过能接受」的形状，别让兜底静默接走。

挂在 LiteLLM 的 `async_pre_call_deployment_hook` 上（litellm_settings.callbacks）：router 选定
deployment、请求真正发出之前，按**这个 deployment** 在 config.yaml 的 `model_info` 里声明的两件事
改写；没声明的 deployment（Studio / M2）收到原样请求。组内降级（order 1 → 2 → 3）每次尝试都会
重新调用这个钩子，所以「Studio → DGX」降级时只有发给 DGX 的那一次被改写。

## 为什么需要

2026-11 的 DGX 栈（vLLM + Qwen chat template）有两种请求会回 400，而 Mac 的 OMLX 两种都接受：

  1. 对话中间出现 role=system 消息 → `400 System message must be at the beginning.`
     （Qwen 模板里的 raise_exception）。Claude Code 2.1.31x 起把 `# Environment` 块作为
     `messages[1]` 的 role=system 发出来，经 LiteLLM 翻译后原样到达 DGX。
  2. `reasoning_effort` 不在它的档位集合里 → `400 Unexpected reasoning effort high`。
     magpie 一类代理会把客户端的 `high` 透传过来。

DGX 所在的组都配了降级，所以这两种 400 **不会报错**：请求被悄悄转给下一级，调用方只觉得慢，
只有响应头 `x-litellm-model-api-base` 换了上游。2026-11-13 查外发 key 时发现 3 把 key 的主力请求
全落在 M2 上，DGX 空着。（11-15 ~ 11-17 的 DeepSeek / TensorFold 栈两种都接受，那三天声明撤掉过；
11-17 换回 Qwen 后 11-18 加回；2026-12-19 换成 DeepSeek-V4.1-Flash-1214 后两种又都接受，再次撤掉，
本层对 DGX 暂时是空操作，留着给下一个会拒这两种请求的栈。）

## 改写规则（声明在 config.yaml 的 model_info，换栈时跟模型条目一起改）

  upstream_system_first: true
      非首位的 role=system 消息并进开头的 system 提示（追加在末尾，静态前缀不动，
      上游的前缀缓存照样命中）。chat 格式并进 messages[0]（没有就新建一条）；
      Anthropic 格式（/v1/messages）并进顶层 `system`；Responses 格式（/v1/responses）把 `input` 里
      role=system 的项并进 `instructions`。`developer` 不动：DGX 收（2026-11-26 直连实测，开头、中间都 200）。

  upstream_reasoning_efforts: [none, low, medium, xhigh]      ← Qwen v5.4（11-18 → 12-19）用过的值；12-19 起不声明
      请求的档位不在集合里时，换成集合中**不低于**它的最小档；没有更高的就取最高档。
      high→xhigh、minimal→low；集合里没有 none 的栈上 none→low。不认识的值不猜，原样交给上游报错。
      覆盖 chat 的 `reasoning_effort` 和 responses 的 `reasoning.effort`。chat 里
      {"effort","summary"} 这种 dict 形式会被 LiteLLM 原样转发、vLLM 只认字符串，所以压平成字符串。

  ⚠️ /v1/messages 打 `openai/` 上游时，LiteLLM（1.103.1）走的是 **Responses API**（上游收到
  `instructions` + `input`），不是 chat。这条路上本钩子每次尝试触发两次：先是 Anthropic 格式
  （anthropic_messages，本层把 system 并进顶层 `system`），再是翻译后的 Responses 格式
  （aresponses，system 已全在 `instructions` 里，本层只看档位）。

## 为什么不挂 async_pre_call_hook（11-14 ~ 11-25 的做法）

pre_call_hook 在选 deployment 之前跑，只能按**组**取声明，而且跑在 key 级 `aliases` 之后：
LiteLLM 1.103.1 的 `common_processing_pre_call_logic` 先在 `add_litellm_data_to_request` 里套
aliases（`_update_model_if_key_alias_exists`，L2021 再套一次），L2122 才调 pre_call_hook。带
aliases 的内部 key 读到的是改道组 `homelab/studio-first`，DGX 在那组是第 2 级，组级声明只能二选一：
不加，降到 DGX 时 400 → 再降 M2；加了，连发给 Studio（第 1 级）的请求也一起改写。按 deployment
改写两头都对，也不再有「兜底到别的组沿用同一份已改写请求」这条隐含规则。

## 作用域与失败模式

- Anthropic 的 `thinking` 由 LiteLLM 翻成 Responses 的 `reasoning.effort`（budget 1024 → low），本层在翻译后的
  aresponses 那一次按档位规则处理。前提是 deployment 的 model_info 带 `supports_reasoning: true`：没有它，
  LiteLLM 在参数映射层就以 `UnsupportedParamsError … reasoning.effort` 拒掉，哪个上游都到不了（2026-11-26 之前
  就是这样，Claude Code 首轮必 400，去掉 thinking 重试才过）。`output_config` 不处理。
- 声明从钩子 kwargs 的 `metadata.model_info`（chat）或 `litellm_metadata.model_info`
  （responses / messages）读，由 router 按所选 deployment 填；两处都没有就当没声明。
- 钩子拿到的是 kwargs 的浅拷贝，改写全部换新对象、不碰原消息对象：同一请求降级到下一个
  deployment 时拿到的仍是原样请求，再按那个 deployment 的声明处理。
- 任何异常都原样透传请求（与 codex_compat 同一原则）：改写失败最坏是回到「没这层」的
  行为（DGX 400 → 降级），不能把正常请求带下去。新值全部算好才一次性写回。

## 验证（本机任意目录）

    kubectl --context k3s-homelab -n litellm logs deploy/litellm | grep upstream_compat

每个 pod 首次改写打一条 WARNING（`本层已生效…`，带目标 deployment），之后降到 INFO：本部署没设
`LITELLM_LOG`，INFO 被丢掉，全用 INFO 的话「没在干活」和「今天没流量」分不出。行为判据是 spend
log 里 DGX 健康时段，DGX 首选组的请求 `api_base` 都是 DGX，没有被降到 Studio / M2。
"""

from typing import Any, Dict, List, Optional, Tuple

from litellm._logging import verbose_proxy_logger
from litellm.integrations.custom_logger import CustomLogger

KEY_EFFORTS = "upstream_reasoning_efforts"
KEY_SYSTEM_FIRST = "upstream_system_first"

# 从低到高。不在这里的值视为「不认识」，不改写。
EFFORT_ORDER = ("none", "minimal", "low", "medium", "high", "xhigh", "max")

CHAT_CALL_TYPES = ("completion", "acompletion")
ANTHROPIC_CALL_TYPES = ("anthropic_messages",)
RESPONSES_CALL_TYPES = ("responses", "aresponses")


# ── 纯函数（不碰 LiteLLM，便于单测）────────────────────────────────────────────


def nearest_effort(requested: Any, allowed: Optional[List[str]]) -> Optional[str]:
    """返回替换后的档位；不需要替换（或不该猜）时返回 None。"""
    if not isinstance(requested, str) or not allowed or requested in allowed:
        return None
    if requested not in EFFORT_ORDER:
        return None
    ranked = sorted((a for a in allowed if a in EFFORT_ORDER), key=EFFORT_ORDER.index)
    if not ranked:
        return None
    want = EFFORT_ORDER.index(requested)
    for level in ranked:
        if EFFORT_ORDER.index(level) >= want:
            return level
    return ranked[-1]


def map_chat_effort(value: Any, allowed: Optional[List[str]]) -> Tuple[Any, Optional[str]]:
    """chat 的 `reasoning_effort`。返回 (新值, 描述)；描述为 None 表示没改。

    可能是字符串，也可能是 {"effort": ..., "summary": ...}。后者 LiteLLM 会原样转发，而
    vLLM 只认字符串 → 400 → 兜底，所以对声明过档位的上游**压平成字符串**（summary 它本来
    也不支持）。
    """
    if isinstance(value, dict):
        effort = value.get("effort")
        target = nearest_effort(effort, allowed) or effort
        if isinstance(target, str) and allowed and target in allowed:
            return target, f"{effort}(dict)→{target}"
        return value, None
    new = nearest_effort(value, allowed)
    if new is None:
        return value, None
    return new, f"{value}→{new}"


def map_responses_reasoning(value: Any, allowed: Optional[List[str]]) -> Tuple[Any, Optional[str]]:
    """responses 的 `reasoning`（按规范就是 dict），只换里面的 effort。"""
    if not isinstance(value, dict):
        return value, None
    new = nearest_effort(value.get("effort"), allowed)
    if new is None:
        return value, None
    return {**value, "effort": new}, f'{value.get("effort")}→{new}'


def _text_of(content: Any) -> str:
    """把 content（str 或 part/block 列表）拼成纯文本。"""
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    parts: List[str] = []
    for part in content:
        if isinstance(part, str):
            parts.append(part)
        elif isinstance(part, dict) and isinstance(part.get("text"), str):
            parts.append(part["text"])
    return "".join(parts)


def hoist_system_chat(messages: Any) -> Optional[List[Any]]:
    """chat 格式：非首位的 system 消息并进 messages[0]。无需改动返回 None。"""
    if not isinstance(messages, list):
        return None
    late = {
        i for i, m in enumerate(messages)
        if i > 0 and isinstance(m, dict) and m.get("role") == "system"
    }
    if not late:
        return None
    texts = [t for t in (_text_of(messages[i].get("content")) for i in sorted(late)) if t]
    rest = [m for i, m in enumerate(messages) if i not in late]
    if not texts:
        return rest
    head = rest[0] if rest else None
    if isinstance(head, dict) and head.get("role") == "system":
        content = head.get("content")
        if isinstance(content, list):
            merged: Any = list(content) + [{"type": "text", "text": t} for t in texts]
        else:
            merged = "\n\n".join(x for x in [_text_of(content), *texts] if x)
        rest[0] = {**head, "content": merged}
    else:
        rest.insert(0, {"role": "system", "content": "\n\n".join(texts)})
    return rest


def hoist_system_anthropic(messages: Any, system: Any) -> Optional[Tuple[List[Any], Any]]:
    """Anthropic 格式：messages 里的 role=system 全部并进顶层 system。无需改动返回 None。"""
    if not isinstance(messages, list):
        return None
    late = {i for i, m in enumerate(messages) if isinstance(m, dict) and m.get("role") == "system"}
    if not late:
        return None
    blocks: List[Dict[str, Any]] = []
    for i in sorted(late):
        content = messages[i].get("content")
        if isinstance(content, str):
            if content:
                blocks.append({"type": "text", "text": content})
        elif isinstance(content, list):
            for block in content:
                if isinstance(block, dict) and block.get("type") == "text" and block.get("text"):
                    blocks.append(block)
                elif isinstance(block, str) and block:
                    blocks.append({"type": "text", "text": block})
    rest = [m for i, m in enumerate(messages) if i not in late]
    if isinstance(system, list):
        new_system: Any = list(system) + blocks
    elif isinstance(system, str) and system:
        new_system = [{"type": "text", "text": system}] + blocks
    else:
        new_system = blocks or system
    return rest, new_system


def hoist_system_responses(items: Any, instructions: Any) -> Optional[Tuple[List[Any], Any]]:
    """Responses 格式：`input` 里 role=system 的消息并进 `instructions`。developer 不动。无需改动返回 None。"""
    if not isinstance(items, list):
        return None
    late = {
        i for i, it in enumerate(items)
        if isinstance(it, dict) and it.get("role") == "system" and it.get("type", "message") == "message"
    }
    if not late:
        return None
    rest = [it for i, it in enumerate(items) if i not in late]
    if not rest:  # 只有 system、没有对话：搬空了反而是坏请求，原样交给上游
        return None
    texts = [t for t in (_text_of(items[i].get("content")) for i in sorted(late)) if t]
    head = instructions if isinstance(instructions, str) else ""
    merged = "\n\n".join(x for x in [head, *texts] if x)
    return rest, (merged or instructions)


def rewrite(
    data: Dict[str, Any], call_type: str, efforts: Optional[List[str]], system_first: bool
) -> List[str]:
    """按声明改写 data，返回改动描述（空列表 = 没改）。先算好全部新值，最后一次性写回。"""
    updates: Dict[str, Any] = {}
    changes: List[str] = []

    if system_first and call_type in CHAT_CALL_TYPES:
        new_messages = hoist_system_chat(data.get("messages"))
        if new_messages is not None:
            updates["messages"] = new_messages
            changes.append("system 消息并到开头")
    elif system_first and call_type in ANTHROPIC_CALL_TYPES:
        hoisted = hoist_system_anthropic(data.get("messages"), data.get("system"))
        if hoisted is not None:
            updates["messages"], updates["system"] = hoisted
            changes.append("system 消息并进顶层 system")
    elif system_first and call_type in RESPONSES_CALL_TYPES:
        hoisted_r = hoist_system_responses(data.get("input"), data.get("instructions"))
        if hoisted_r is not None:
            updates["input"], updates["instructions"] = hoisted_r
            changes.append("input 里的 system 并进 instructions")

    if efforts:
        if call_type in CHAT_CALL_TYPES and "reasoning_effort" in data:
            new_value, desc = map_chat_effort(data["reasoning_effort"], efforts)
            if desc:
                updates["reasoning_effort"] = new_value
                changes.append(f"reasoning_effort {desc}")
        elif call_type in RESPONSES_CALL_TYPES and isinstance(data.get("reasoning"), dict):
            new_value, desc = map_responses_reasoning(data["reasoning"], efforts)
            if desc:
                updates["reasoning"] = new_value
                changes.append(f"reasoning.effort {desc}")

    data.update(updates)
    return changes


# ── LiteLLM 接线 ──────────────────────────────────────────────────────────────


def deployment_rules(kwargs: Dict[str, Any]) -> Tuple[Optional[List[str]], bool]:
    """读 router 为所选 deployment 填进 kwargs 的 model_info 声明。没有 → (None, False)。"""
    info: Any = None
    for key in ("metadata", "litellm_metadata"):
        meta = kwargs.get(key)
        if isinstance(meta, dict) and isinstance(meta.get("model_info"), dict):
            info = meta["model_info"]
            break
    if not isinstance(info, dict):
        return None, False
    declared = info.get(KEY_EFFORTS)
    efforts = [e for e in declared if isinstance(e, str)] if isinstance(declared, list) else None
    return efforts, info.get(KEY_SYSTEM_FIRST) is True


def call_type_name(call_type: Any) -> str:
    """CallTypes 枚举 → 它的值（'acompletion' 等）；字符串原样返回。"""
    return str(getattr(call_type, "value", call_type) or "")


class UpstreamCompat(CustomLogger):
    """`litellm_settings.callbacks` 里注册的那个实例。日志策略见文件头「验证」。"""

    def __init__(self) -> None:
        super().__init__()
        self._announced = False

    async def async_pre_call_deployment_hook(self, kwargs: Dict[str, Any], call_type: Any) -> Optional[dict]:
        name = call_type_name(call_type)
        if name not in CHAT_CALL_TYPES + ANTHROPIC_CALL_TYPES + RESPONSES_CALL_TYPES:
            return None
        try:
            efforts, system_first = deployment_rules(kwargs)
            if not efforts and not system_first:
                return None
            changes = rewrite(kwargs, name, efforts, system_first)
        except Exception as exc:  # 兼容层不许把请求搞挂
            verbose_proxy_logger.warning("upstream_compat: 改写失败，原样透传: %s", exc)
            return None
        if not changes:
            return None
        target = f"{kwargs.get('model')} @ {kwargs.get('api_base')}"
        summary = "; ".join(changes)
        if not self._announced:
            self._announced = True
            verbose_proxy_logger.warning(
                "upstream_compat: 本层已生效（首次改写，后续降为 INFO）—— %s [%s]: %s", target, name, summary
            )
        else:
            verbose_proxy_logger.info("upstream_compat: %s [%s]: %s", target, name, summary)
        return kwargs


upstream_compat_handler = UpstreamCompat()
