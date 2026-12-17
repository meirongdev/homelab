"""LiteLLM client for voice transcription (ASR) and fail-open intent parsing."""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any

import requests

LOGGER = logging.getLogger(__name__)

_FILLER_PREFIX_RE = re.compile(
    r"^(?:请|麻烦|帮我|给我|我想听|我想下载|想听|搜索|搜一下|搜|查找|找一下|找|下载|来一首|来首|点一首|put on|download|search|find)\s*",
    re.IGNORECASE,
)
_ALBUM_KEYWORDS = ("专辑", "历年专辑", "全专", "album", "discography", "playlist", "歌单")
_LIB_KEYWORDS = ("曲库", "库里", "媒体库", "navidrome", "有没有", "是否已有")
_TOPIC_KEYWORDS = ("纯音频", "topic", "official audio", "无杂音", "音频版")

_SYSTEM_PROMPT = """你是一个音乐助手的意图解析器。把用户的中文或英文自然语言点歌消息解析为严格 JSON，不要输出多余说明。
JSON 字段如下：
- action: "search_track" | "search_album" | "search_library" | "help"
- queries: 字符串数组，1 到 5 条干净的 YouTube 搜索关键词（保留歌手名+歌名/专辑名，去掉“帮我下载/找一下/好听的/音质好一点”等客套词）。如果是“某歌手的历年专辑”，拆出最多 5 张代表性核心正式专辑查询词（格式："<歌手> <专辑名> full album"）。
- topic_only: 布尔值，若用户要求纯音频/不要MV现场噪音则 true，否则 false。
"""


class LLMError(RuntimeError):
    """Raised when ASR fails explicitly."""


@dataclass(frozen=True)
class MusicIntent:
    """Normalized intent parsed from user text or voice transcript."""

    action: str
    queries: list[str] = field(default_factory=list)
    topic_only: bool = False
    used_llm: bool = False


def fallback_parse_request(text: str) -> MusicIntent:
    """Deterministic local fallback parser used when LiteLLM is absent or unreachable."""
    cleaned = text.strip()
    if not cleaned:
        return MusicIntent(action="help", queries=[])

    lowered = cleaned.lower()
    if lowered in {"help", "帮助", "怎么用", "指令"}:
        return MusicIntent(action="help", queries=[])

    topic_only = any(kw in lowered for kw in _TOPIC_KEYWORDS)

    if any(kw in lowered for kw in _LIB_KEYWORDS):
        query = _strip_music_filler(cleaned, extra_words=("曲库里", "曲库", "媒体库", "库里", "有没有", "是否已有", "这首歌", "这首", "专辑"))
        return MusicIntent(action="search_library", queries=[query or cleaned], topic_only=topic_only)

    if any(kw in lowered for kw in _ALBUM_KEYWORDS):
        query = _strip_music_filler(cleaned, extra_words=("历年专辑", "所有专辑", "全集", "专辑", "的", "full album", "album"))
        return MusicIntent(action="search_album", queries=[query or cleaned], topic_only=topic_only)

    query = _strip_music_filler(cleaned)
    return MusicIntent(action="search_track", queries=[query or cleaned], topic_only=topic_only)


def _strip_music_filler(text: str, extra_words: tuple[str, ...] = ()) -> str:
    result = text.strip()
    for _ in range(4):
        updated = _FILLER_PREFIX_RE.sub("", result).strip(" ，,。.!！?？\"'")
        if updated == result:
            break
        result = updated
    for word in extra_words:
        result = re.sub(re.escape(word), " ", result, flags=re.IGNORECASE)
    for noise in ("不要太占空间", "音质好一点", "音质不错就行", "纯音频", "不要mv", "m4a"):
        result = re.sub(re.escape(noise), " ", result, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", result).strip(" ，,。.!！?？\"'")


def _extract_json_object(raw: str) -> dict[str, Any]:
    raw = re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL | re.IGNORECASE).strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
    start = raw.find("{")
    end = raw.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("No JSON object found in LLM response")
    return json.loads(raw[start : end + 1])


class LiteLLMClient:
    """OpenAI-compatible client for internal LiteLLM gateway (ASR + intent chat)."""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        chat_model: str,
        asr_model: str,
        *,
        timeout: float = 30.0,
        session: requests.Session | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.chat_model = chat_model
        self.asr_model = asr_model
        self.timeout = timeout
        self._session = session or requests.Session()

    @property
    def configured(self) -> bool:
        """Return True if LiteLLM base URL and API key are configured."""
        return bool(self.base_url and self.api_key)

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.api_key}"}

    def transcribe_voice(self, audio_bytes: bytes, *, filename: str = "voice.ogg", mime_type: str = "audio/ogg") -> str:
        """Transcribe Telegram voice audio using LiteLLM ASR endpoint."""
        if not self.configured:
            raise LLMError("LiteLLM API key is not configured for voice ASR")
        url = f"{self.base_url}/v1/audio/transcriptions"
        try:
            resp = self._session.post(
                url,
                headers=self._headers(),
                data={"model": self.asr_model},
                files={"file": (filename, audio_bytes, mime_type)},
                timeout=self.timeout,
            )
            resp.raise_for_status()
            payload = resp.json()
        except requests.RequestException as exc:
            raise LLMError(f"ASR request failed: {type(exc).__name__}") from exc
        except ValueError as exc:
            raise LLMError("ASR returned invalid JSON") from exc

        text = str(payload.get("text", "")).strip()
        if not text:
            raise LLMError("ASR returned empty transcript")
        return text

    def parse_music_request(self, text: str) -> MusicIntent:
        """Parse user text with LiteLLM and fail open to local heuristic parser."""
        fallback = fallback_parse_request(text)
        if not self.configured or not text.strip():
            return fallback

        url = f"{self.base_url}/v1/chat/completions"
        body = {
            "model": self.chat_model,
            "temperature": 0.1,
            "max_tokens": 300,
            "messages": [
                {"role": "system", "content": _SYSTEM_PROMPT},
                {"role": "user", "content": text.strip()},
            ],
        }
        try:
            resp = self._session.post(
                url,
                headers={**self._headers(), "Content-Type": "application/json"},
                json=body,
                timeout=self.timeout,
            )
            resp.raise_for_status()
            content = resp.json()["choices"][0]["message"]["content"]
            parsed = _extract_json_object(content)
        except Exception as exc:  # fail-open: Studio/LLM outages must never break download bot
            LOGGER.warning("LiteLLM intent parsing fell back locally: %s", type(exc).__name__)
            return fallback

        action = str(parsed.get("action", "")).strip()
        if action not in {"search_track", "search_album", "search_library", "help"}:
            return fallback

        raw_queries = parsed.get("queries") or []
        if not isinstance(raw_queries, list):
            return fallback
        queries = [str(q).strip() for q in raw_queries if str(q).strip()][:5]
        if action != "help" and not queries:
            queries = fallback.queries

        return MusicIntent(
            action=action,
            queries=queries,
            topic_only=bool(parsed.get("topic_only", fallback.topic_only)),
            used_llm=True,
        )
