"""Telegram Music Bot: natural-language & voice search -> M4A download -> beets -> Navidrome."""

from __future__ import annotations

import html
import logging
import os
import queue
import secrets
import shutil
import signal
import sys
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

import requests

from music_bot.config import Config
from music_bot.llm import LiteLLMClient, LLMError, MusicIntent
from music_bot.media import Candidate, MediaError, MediaPipeline, ImportedTrack, detect_youtube_url
from music_bot.subsonic import SubsonicClient, SubsonicError

LOGGER = logging.getLogger(__name__)


@dataclass
class SearchSession:
    """In-memory search candidates indexed by short ID for <=64-byte Telegram callbacks."""

    session_id: str
    chat_id: int
    query: str
    mode: str  # "track" | "album" | "url"
    topic_only: bool = False
    candidates: list[Candidate] = field(default_factory=list)


class SessionStore:
    """Thread-safe bounded LRU store mapping short session IDs to SearchSession objects."""

    def __init__(self, max_items: int = 128) -> None:
        self._max_items = max_items
        self._lock = threading.Lock()
        self._items: OrderedDict[str, SearchSession] = OrderedDict()

    def put(self, session: SearchSession) -> SearchSession:
        with self._lock:
            self._items[session.session_id] = session
            self._items.move_to_end(session.session_id)
            while len(self._items) > self._max_items:
                self._items.popitem(last=False)
            return session

    def get(self, session_id: str) -> SearchSession | None:
        with self._lock:
            item = self._items.get(session_id)
            if item is not None:
                self._items.move_to_end(session_id)
            return item

    def pop(self, session_id: str) -> SearchSession | None:
        with self._lock:
            return self._items.pop(session_id, None)


class TelegramClient:
    """Minimal Telegram Bot API HTTP wrapper that never exposes bot tokens in errors."""

    def __init__(
        self,
        token: str,
        api_base: str = "https://api.telegram.org",
        timeout: float = 35.0,
        session: requests.Session | None = None,
    ) -> None:
        self._token = token
        self._api_base = api_base.rstrip("/")
        self._timeout = timeout
        self._session = session or requests.Session()

    def _method_url(self, method: str) -> str:
        return f"{self._api_base}/bot{self._token}/{method}"

    def _call(
        self,
        method: str,
        payload: dict[str, Any] | None = None,
        *,
        timeout: float | None = None,
        retries: int = 2,
    ) -> Any:
        """POST a Bot API method, retrying transient network / rate-limit failures."""
        url = self._method_url(method)
        attempts = max(1, retries + 1)
        for attempt in range(attempts):
            try:
                resp = self._session.post(
                    url,
                    json=payload or {},
                    timeout=timeout or self._timeout,
                )
            except requests.RequestException as exc:
                if attempt < attempts - 1:
                    delay = min(2.0 ** attempt, 8.0)
                    LOGGER.warning(
                        "Telegram %s transient error (%s), retry %d/%d in %.0fs",
                        method,
                        type(exc).__name__,
                        attempt + 1,
                        attempts - 1,
                        delay,
                    )
                    time.sleep(delay)
                    continue
                raise RuntimeError(f"Telegram {method} HTTP error: {type(exc).__name__}") from exc

            try:
                data = resp.json()
            except ValueError as exc:
                if resp.status_code >= 500 and attempt < attempts - 1:
                    delay = min(2.0 ** attempt, 8.0)
                    LOGGER.warning(
                        "Telegram %s returned HTTP %s with invalid JSON, retry %d/%d in %.0fs",
                        method,
                        resp.status_code,
                        attempt + 1,
                        attempts - 1,
                        delay,
                    )
                    time.sleep(delay)
                    continue
                raise RuntimeError(f"Telegram {method} returned invalid JSON") from exc

            if not isinstance(data, dict):
                raise RuntimeError(f"Telegram {method} returned unexpected JSON")

            if data.get("ok"):
                return data.get("result")

            err_code = int(data.get("error_code") or resp.status_code or 0)
            description = str(data.get("description", "unknown error"))
            if (err_code == 429 or err_code >= 500) and attempt < attempts - 1:
                retry_after = (data.get("parameters") or {}).get("retry_after")
                delay = float(retry_after) if isinstance(retry_after, (int, float)) else min(2.0 ** attempt, 8.0)
                delay = max(0.0, min(delay, 30.0))
                LOGGER.warning(
                    "Telegram %s error %d (%s), retry %d/%d in %.0fs",
                    method,
                    err_code,
                    description,
                    attempt + 1,
                    attempts - 1,
                    delay,
                )
                time.sleep(delay)
                continue
            raise RuntimeError(f"Telegram {method} failed: {description}")

        raise RuntimeError(f"Telegram {method} failed after {attempts} attempts")

    def get_updates(self, *, offset: int | None, poll_timeout_sec: int) -> list[dict[str, Any]]:
        payload: dict[str, Any] = {
            "timeout": poll_timeout_sec,
            "allowed_updates": ["message", "callback_query"],
        }
        if offset is not None:
            payload["offset"] = offset
        result = self._call("getUpdates", payload, timeout=float(poll_timeout_sec + 10), retries=0)
        return list(result or [])

    def send_message(
        self,
        chat_id: int,
        text: str,
        *,
        reply_markup: dict[str, Any] | None = None,
        parse_mode: str = "HTML",
        retries: int = 2,
    ) -> int | None:
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "text": text[:4000],
            "parse_mode": parse_mode,
            "disable_web_page_preview": True,
        }
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        res = self._call("sendMessage", payload, retries=retries)
        if isinstance(res, dict):
            return res.get("message_id")
        return None

    def edit_message(
        self,
        chat_id: int,
        message_id: int,
        text: str,
        *,
        reply_markup: dict[str, Any] | None = None,
        parse_mode: str = "HTML",
        retries: int = 2,
    ) -> None:
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "message_id": message_id,
            "text": text[:4000],
            "parse_mode": parse_mode,
            "disable_web_page_preview": True,
        }
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        self._call("editMessageText", payload, retries=retries)

    def answer_callback(self, callback_id: str, text: str = "", *, retries: int = 2) -> None:
        payload: dict[str, Any] = {"callback_query_id": callback_id}
        if text:
            payload["text"] = text[:190]
        self._call("answerCallbackQuery", payload, retries=retries)

    def delete_message(self, chat_id: int, message_id: int, *, retries: int = 0) -> None:
        self._call("deleteMessage", {"chat_id": chat_id, "message_id": message_id}, retries=retries)

    def download_file(self, file_id: str, *, max_bytes: int = 20 * 1024 * 1024) -> bytes:
        meta = self._call("getFile", {"file_id": file_id})
        file_path = str((meta or {}).get("file_path") or "").lstrip("/")
        file_size = int((meta or {}).get("file_size") or 0)
        if not file_path:
            raise RuntimeError("Telegram getFile returned empty file_path")
        if file_size and file_size > max_bytes:
            raise RuntimeError(f"Audio file too large ({file_size} bytes > {max_bytes})")

        url = f"{self._api_base}/file/bot{self._token}/{file_path}"
        try:
            resp = self._session.get(url, timeout=60.0)
            resp.raise_for_status()
            return resp.content
        except requests.RequestException as exc:
            raise RuntimeError(f"Telegram file download failed: {type(exc).__name__}") from exc

    def set_my_commands(self) -> None:
        commands = [
            {"command": "search", "description": "搜索单曲，如 /search 周杰伦 晴天"},
            {"command": "album", "description": "搜索专辑/歌单，如 /album BIGBANG MADE"},
            {"command": "lib", "description": "查询 Navidrome 现有曲库"},
            {"command": "scan", "description": "触发 Navidrome 扫库"},
            {"command": "status", "description": "查看下载统计与服务状态"},
            {"command": "help", "description": "使用说明"},
        ]
        try:
            self._call("setMyCommands", {"commands": commands})
        except Exception as exc:
            LOGGER.warning("Failed to register Telegram bot commands: %s", exc)


class _HealthHandler(BaseHTTPRequestHandler):
    ready_flag: Callable[[], bool] = staticmethod(lambda: True)

    def do_GET(self) -> None:  # noqa: N802
        if self.path not in ("/healthz", "/readyz", "/"):
            self.send_response(404)
            self.end_headers()
            return
        ok = self.ready_flag()
        self.send_response(200 if ok else 503)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        body = b"ok\n" if ok else b"starting\n"
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return


def start_health_server(port: int, ready_flag: Callable[[], bool]) -> ThreadingHTTPServer:
    """Start background HTTP /healthz listener for kubelet probes."""
    handler_cls = type("MusicBotHealthHandler", (_HealthHandler,), {"ready_flag": staticmethod(ready_flag)})
    server = ThreadingHTTPServer(("0.0.0.0", port), handler_cls)
    thread = threading.Thread(target=server.serve_forever, name="healthz", daemon=True)
    thread.start()
    return server


def format_track_candidates(query: str, candidates: list[Candidate], *, topic_only: bool) -> str:
    tag = " [Topic 纯音频]" if topic_only else ""
    lines = [f"🔎 <b>单曲搜索</b>{html.escape(tag)}: <code>{html.escape(query)}</code>\n"]
    for idx, cand in enumerate(candidates, start=1):
        lines.append(
            f"{idx}. <b>{html.escape(cand.title)}</b> "
            f"[{html.escape(cand.duration_text)}] · {html.escape(cand.channel)}"
        )
    lines.append("\n点击下方按钮开始下载 M4A 并自动入库：")
    return "\n".join(lines)


def build_track_keyboard(session: SearchSession) -> dict[str, Any]:
    rows: list[list[dict[str, str]]] = []
    num_row: list[dict[str, str]] = []
    for idx, _cand in enumerate(session.candidates, start=1):
        num_row.append({"text": f"{idx}", "callback_data": f"dl:{session.session_id}:{idx - 1}"})
    if num_row:
        rows.append(num_row)
    toggle_label = "🎬 普通搜索" if session.topic_only else "🎧 Topic 纯音频"
    rows.append(
        [
            {"text": toggle_label, "callback_data": f"tp:{session.session_id}"},
            {"text": "💿 改搜专辑", "callback_data": f"al:{session.session_id}"},
            {"text": "❌ 取消", "callback_data": f"cx:{session.session_id}"},
        ]
    )
    return {"inline_keyboard": rows}


def format_album_candidates(query: str, candidates: list[Candidate]) -> str:
    lines = [f"💿 <b>专辑/歌单搜索</b>: <code>{html.escape(query)}</code>\n"]
    for idx, cand in enumerate(candidates, start=1):
        extra = f"{cand.track_count}首" if cand.track_count else cand.duration_text
        lines.append(
            f"{idx}. <b>{html.escape(cand.title)}</b> "
            f"[{html.escape(extra)}] · {html.escape(cand.channel)}"
        )
    lines.append("\n点击对应编号下载整张专辑（原生 M4A + beets 整理）：")
    return "\n".join(lines)


def build_album_keyboard(session: SearchSession) -> dict[str, Any]:
    rows: list[list[dict[str, str]]] = []
    num_row: list[dict[str, str]] = []
    for idx, cand in enumerate(session.candidates, start=1):
        op = "da" if cand.kind == "album" else "dl"
        num_row.append({"text": f"{idx}", "callback_data": f"{op}:{session.session_id}:{idx - 1}"})
    if num_row:
        rows.append(num_row)
    rows.append(
        [
            {"text": "🎵 改搜单曲", "callback_data": f"tr:{session.session_id}"},
            {"text": "❌ 取消", "callback_data": f"cx:{session.session_id}"},
        ]
    )
    return {"inline_keyboard": rows}


class MusicBot:
    """Coordinator tying Telegram updates, async search pool, serialized download queue, LiteLLM, MediaPipeline, and Subsonic."""

    def __init__(
        self,
        config: Config,
        *,
        telegram: TelegramClient | None = None,
        llm: LiteLLMClient | None = None,
        media: MediaPipeline | None = None,
        subsonic: SubsonicClient | None = None,
    ) -> None:
        self.config = config
        self.tg = telegram or TelegramClient(
            config.telegram_bot_token,
            api_base=config.telegram_api_base,
        )
        self.llm = llm or LiteLLMClient(
            config.litellm_base_url,
            config.litellm_api_key,
            config.litellm_chat_model,
            config.litellm_asr_model,
        )
        self.media = media or MediaPipeline(
            music_dir=config.music_dir,
            data_dir=config.data_dir,
            work_dir=config.work_dir,
            cookies_file=config.youtube_cookies_file,
        )
        self.subsonic = subsonic or SubsonicClient(
            config.navidrome_url,
            config.navidrome_user,
            config.navidrome_pass,
        )
        self.sessions = SessionStore()
        self._jobs: queue.Queue[Callable[[], None] | None] = queue.Queue()
        self._search_jobs: queue.Queue[Callable[[], None] | None] = queue.Queue()
        self._stop_event = threading.Event()
        self._ready = False
        self._worker_thread: threading.Thread | None = None
        self._search_threads: list[threading.Thread] = []
        self._offset_path = config.data_dir / "telegram_offset.txt"

    @property
    def is_ready(self) -> bool:
        return self._ready and not self._stop_event.is_set()

    def _load_offset(self) -> int | None:
        try:
            raw = self._offset_path.read_text(encoding="utf-8").strip()
            return int(raw) if raw else None
        except OSError:
            return None
        except ValueError:
            return None

    def _save_offset(self, offset: int) -> None:
        self._offset_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._offset_path.with_suffix(".tmp")
        tmp.write_text(str(offset), encoding="utf-8")
        os.replace(tmp, self._offset_path)

    def start(self) -> None:
        self.tg.set_my_commands()
        self.start_workers()
        self._ready = True
        offset = self._load_offset()

        LOGGER.info(
            "music-bot ready (allowed_users=%d, navidrome=%s, litellm=%s)",
            len(self.config.telegram_allowed_user_ids),
            self.subsonic.configured,
            self.llm.configured,
        )
        if shutil.which("deno") is None:
            # Without a JS runtime yt-dlp silently falls back to the one client that needs none, and
            # downloads start failing with intermittent HTTP 403s.
            LOGGER.warning("deno not found on PATH: yt-dlp cannot solve YouTube JS challenges, expect HTTP 403s")

        while not self._stop_event.is_set():
            try:
                updates = self.tg.get_updates(offset=offset, poll_timeout_sec=self.config.poll_timeout_sec)
                for update in updates:
                    uid = int(update["update_id"])
                    offset = uid + 1
                    self.handle_update(update)
                    self._save_offset(offset)
            except Exception as exc:
                LOGGER.warning("Telegram poll error: %s", exc)
                if not self._stop_event.is_set():
                    time.sleep(3.0)

    def start_workers(self) -> None:
        """Start the serialized control worker and the concurrent search pool."""
        if self._worker_thread is not None and self._worker_thread.is_alive():
            return
        self._worker_thread = threading.Thread(
            target=self._worker_loop,
            args=(self._jobs, "worker"),
            name="music-worker",
            daemon=True,
        )
        self._worker_thread.start()
        self._search_threads = [
            threading.Thread(
                target=self._worker_loop,
                args=(self._search_jobs, "search"),
                name=f"music-search-{idx + 1}",
                daemon=True,
            )
            for idx in range(self.config.search_workers)
        ]
        for thread in self._search_threads:
            thread.start()

    def stop(self) -> None:
        self._ready = False
        self._stop_event.set()
        self._jobs.put(None)
        for _ in self._search_threads:
            self._search_jobs.put(None)
        if self._worker_thread and self._worker_thread.is_alive():
            self._worker_thread.join(timeout=5.0)
        for thread in self._search_threads:
            thread.join(timeout=1.0)

    def _worker_loop(self, jobs: queue.Queue[Callable[[], None] | None], label: str) -> None:
        while True:
            task = jobs.get()
            if task is None:
                jobs.task_done()
                return
            try:
                task()
            except Exception as exc:  # keep worker thread alive across transient job failures
                LOGGER.exception("Background %s job failed: %s", label, exc)
            finally:
                jobs.task_done()

    def enqueue(self, fn: Callable[[], None]) -> None:
        """Queue a serialized job (downloads, scans) on the single worker thread."""
        self._jobs.put(fn)

    def enqueue_search(self, fn: Callable[[], None]) -> None:
        """Queue an I/O-bound search job on the concurrent search pool."""
        self._search_jobs.put(fn)

    def _send_ack(self, chat_id: int, text: str) -> int | None:
        """Send a best-effort progress message; failures must not abort the search."""
        try:
            return self.tg.send_message(chat_id, text, retries=0)
        except Exception as exc:
            LOGGER.warning("Failed to send progress ack: %s", exc)
            return None

    def _delete_message_quietly(self, chat_id: int, message_id: int) -> None:
        try:
            self.tg.delete_message(chat_id, message_id)
        except Exception as exc:
            LOGGER.warning("Failed to delete progress ack: %s", exc)

    def _edit_message_quietly(self, chat_id: int, message_id: int, text: str) -> None:
        try:
            self.tg.edit_message(chat_id, message_id, text, retries=0)
        except Exception as exc:
            LOGGER.warning("Failed to update status message: %s", exc)

    def _answer_callback_quietly(self, callback_id: str, text: str = "") -> None:
        try:
            self.tg.answer_callback(callback_id, text, retries=0)
        except Exception as exc:
            LOGGER.warning("Failed to answer callback query: %s", exc)

    def _enqueue_search_with_ack(self, chat_id: int, ack_text: str, task: Callable[[], None]) -> None:
        """Run a search asynchronously, push its results, then remove the ack message."""

        def run() -> None:
            status_id = self._send_ack(chat_id, ack_text)
            try:
                task()
            except Exception as exc:
                LOGGER.exception("Background search job failed: %s", exc)
                try:
                    self._reply_or_edit(chat_id, status_id, f"❌ 搜索失败：<code>{html.escape(str(exc)[:300])}</code>")
                except Exception:
                    LOGGER.warning("Failed to report search failure to chat_id=%s", chat_id)
                return
            if status_id is not None:
                self._delete_message_quietly(chat_id, status_id)

        self.enqueue_search(run)

    def handle_update(self, update: dict[str, Any]) -> None:
        """Authorize update sender fail-closed and dispatch message or callback query."""
        if "callback_query" in update:
            cb = update["callback_query"]
            user_id = (cb.get("from") or {}).get("id")
            if not self.config.is_user_allowed(user_id):
                LOGGER.warning("Unauthorized callback ignored from user_id=%s", user_id)
                return
            self._handle_callback(cb)
            return

        msg = update.get("message")
        if not msg:
            return
        user_id = (msg.get("from") or {}).get("id")
        if not self.config.is_user_allowed(user_id):
            LOGGER.warning("Unauthorized message ignored from user_id=%s", user_id)
            return
        self._handle_message(msg)

    def _handle_message(self, msg: dict[str, Any]) -> None:
        chat_id = int(msg["chat"]["id"])
        voice = msg.get("voice") or msg.get("audio")
        if voice:
            file_id = str(voice["file_id"])
            self.enqueue_search(lambda fid=file_id: self._run_voice_job(chat_id, fid))
            return

        text = str(msg.get("text") or msg.get("caption") or "").strip()
        if not text:
            return

        if text.startswith("/start") or text.startswith("/help"):
            self._send_help(chat_id)
            return
        if text.startswith("/status"):
            self._send_status(chat_id)
            return
        if text.startswith("/scan"):
            self.enqueue(lambda: self._run_scan_job(chat_id))
            return
        if text.startswith("/lib"):
            q = text.split(None, 1)[1].strip() if len(text.split(None, 1)) > 1 else ""
            if not q:
                self.tg.send_message(chat_id, "用法：<code>/lib 关键词</code>")
                return
            self._enqueue_search_with_ack(
                chat_id,
                f"🔎 正在查询曲库：<code>{html.escape(q)}</code>…",
                lambda query=q: self._run_library_search(chat_id, [query]),
            )
            return
        if text.startswith("/search"):
            q = text.split(None, 1)[1].strip() if len(text.split(None, 1)) > 1 else ""
            if not q:
                self.tg.send_message(chat_id, "用法：<code>/search 歌手 歌名</code>")
                return
            self._enqueue_search_with_ack(
                chat_id,
                f"🔎 正在搜索：<code>{html.escape(q)}</code>…",
                lambda query=q: self._run_track_search(chat_id, query, topic_only=False),
            )
            return
        if text.startswith("/album"):
            q = text.split(None, 1)[1].strip() if len(text.split(None, 1)) > 1 else ""
            if not q:
                self.tg.send_message(chat_id, "用法：<code>/album 歌手 专辑名</code>")
                return
            self._enqueue_search_with_ack(
                chat_id,
                f"💿 正在搜索专辑/歌单：<code>{html.escape(q)}</code>…",
                lambda query=q: self._run_album_search(chat_id, query),
            )
            return

        url_target = detect_youtube_url(text)
        if url_target is not None:
            if url_target.has_playlist:
                sid = secrets.token_hex(4)
                cand_list: list[Candidate] = []
                if url_target.has_video:
                    cand_list.append(Candidate(video_id=url_target.video_id, title="当前单曲", channel="YouTube", url=url_target.url, kind="track"))
                cand_list.append(Candidate(video_id=url_target.playlist_id, title="整张专辑 / 歌单", channel="YouTube", url=url_target.url, kind="album"))
                session = self.sessions.put(SearchSession(sid, chat_id, url_target.url, "url", candidates=cand_list))
                buttons: list[dict[str, str]] = []
                if url_target.has_video:
                    buttons.append({"text": "⬇️ 下载单曲", "callback_data": f"dl:{sid}:0"})
                    buttons.append({"text": f"💿 下载歌单 (≤{self.config.max_album_tracks}首)", "callback_data": f"da:{sid}:1"})
                else:
                    buttons.append({"text": f"💿 下载歌单 (≤{self.config.max_album_tracks}首)", "callback_data": f"da:{sid}:0"})
                buttons.append({"text": "❌ 取消", "callback_data": f"cx:{sid}"})
                self.tg.send_message(
                    chat_id,
                    f"🔗 检测到 YouTube 链接：\n<code>{html.escape(url_target.url)}</code>",
                    reply_markup={"inline_keyboard": [buttons]},
                )
                return
            status_id = self._send_ack(chat_id, "⏳ 已入队，准备下载这首单曲…")
            self.enqueue(lambda: self._run_download_track(chat_id, status_id, url_target.url, url_target.video_id))
            return

        # Natural language text request.
        self._enqueue_search_with_ack(
            chat_id,
            "🔎 正在解析并搜索…",
            lambda: self._run_natural_text(chat_id, text),
        )

    def _handle_callback(self, cb: dict[str, Any]) -> None:
        callback_id = str(cb["id"])
        data = str(cb.get("data") or "")
        msg = cb.get("message") or {}
        chat_id = int(msg.get("chat", {}).get("id", 0))
        message_id = int(msg.get("message_id", 0))

        parts = data.split(":")
        op = parts[0] if parts else ""
        sid = parts[1] if len(parts) > 1 else ""
        session = self.sessions.get(sid) if sid else None

        if session is None:
            self._answer_callback_quietly(callback_id, "候选已过期，请重新搜索")
            return

        if op == "cx":
            self.sessions.pop(sid)
            self._answer_callback_quietly(callback_id, "已取消")
            if message_id:
                self._edit_message_quietly(chat_id, message_id, "已取消本次操作。")
            return

        if op == "tp":
            self._answer_callback_quietly(callback_id, "切换搜索模式…")
            new_topic = not session.topic_only
            if message_id:
                self._edit_message_quietly(chat_id, message_id, "🔎 正在切换为 Topic 纯音频搜索…")
            self.enqueue_search(
                lambda query=session.query, topic=new_topic, msg_id=message_id: self._run_track_search(
                    chat_id, query, topic_only=topic, edit_message_id=msg_id
                )
            )
            return

        if op == "al":
            self._answer_callback_quietly(callback_id, "改搜专辑/歌单…")
            if message_id:
                self._edit_message_quietly(chat_id, message_id, "💿 正在改搜专辑/歌单…")
            self.enqueue_search(
                lambda query=session.query, msg_id=message_id: self._run_album_search(
                    chat_id, query, edit_message_id=msg_id
                )
            )
            return

        if op == "tr":
            self._answer_callback_quietly(callback_id, "改搜单曲…")
            if message_id:
                self._edit_message_quietly(chat_id, message_id, "🔎 正在改搜单曲…")
            self.enqueue_search(
                lambda query=session.query, msg_id=message_id: self._run_track_search(
                    chat_id, query, topic_only=False, edit_message_id=msg_id
                )
            )
            return

        if op in ("dl", "da") and len(parts) == 3:
            try:
                idx = int(parts[2])
                cand = session.candidates[idx]
            except (ValueError, IndexError):
                self._answer_callback_quietly(callback_id, "无效选项")
                return
            self._answer_callback_quietly(callback_id, f"开始处理: {cand.title[:30]}")
            if op == "dl":
                if message_id:
                    self._edit_message_quietly(
                        chat_id,
                        message_id,
                        f"⏳ 已选定：<b>{html.escape(cand.title)}</b>\n正在下载 M4A、校验音质并整理入库…",
                    )
                self.enqueue(lambda: self._run_download_track(chat_id, message_id, cand.url, cand.video_id))
            else:
                if message_id:
                    self._edit_message_quietly(
                        chat_id,
                        message_id,
                        f"⏳ 已选定专辑/歌单：<b>{html.escape(cand.title)}</b>\n正在逐首下载 M4A 并用 beets 整理（最多 {self.config.max_album_tracks} 首）…",
                    )
                self.enqueue(lambda: self._run_download_album(chat_id, message_id, cand.url, cand.title))
            return

        self._answer_callback_quietly(callback_id, "未知操作")

    def _run_voice_job(self, chat_id: int, file_id: str) -> None:
        status_id = self._send_ack(chat_id, "🎤 正在下载语音并转写识别…")
        try:
            audio_bytes = self.tg.download_file(file_id)
            transcript = self.llm.transcribe_voice(audio_bytes, filename="voice.ogg")
        except (LLMError, RuntimeError) as exc:
            self._reply_or_edit(chat_id, status_id, f"❌ 语音转写失败：{html.escape(str(exc))}")
            return

        try:
            self._reply_or_edit(chat_id, status_id, f"🎤 语音识别：<b>{html.escape(transcript)}</b>")
        except Exception as exc:
            LOGGER.warning("Failed to update voice transcript message: %s", exc)
        self._run_natural_text(chat_id, transcript)

    def _run_natural_text(self, chat_id: int, text: str) -> None:
        intent: MusicIntent = self.llm.parse_music_request(text)
        if intent.action == "help":
            self._send_help(chat_id)
            return
        if intent.action == "search_library":
            self._run_library_search(chat_id, intent.queries)
            return
        if intent.action == "search_album":
            for query in intent.queries:
                self._run_album_search(chat_id, query)
            return
        for query in intent.queries:
            self._run_track_search(chat_id, query, topic_only=intent.topic_only)

    def _run_track_search(
        self,
        chat_id: int,
        query: str,
        *,
        topic_only: bool,
        edit_message_id: int | None = None,
    ) -> None:
        try:
            candidates = self.media.search_tracks(query, limit=self.config.search_limit, topic_only=topic_only)
        except MediaError as exc:
            LOGGER.warning("Track search failed query=%r: %s", query, exc)
            self._reply_or_edit(chat_id, edit_message_id, f"❌ 搜索失败：<code>{html.escape(str(exc))}</code>")
            return
        LOGGER.info("Track search query=%r topic_only=%s -> %d candidates", query, topic_only, len(candidates))
        if not candidates:
            self._reply_or_edit(chat_id, edit_message_id, f"未在 YouTube 找到相关单曲：<code>{html.escape(query)}</code>")
            return

        sid = secrets.token_hex(4)
        session = self.sessions.put(
            SearchSession(
                session_id=sid,
                chat_id=chat_id,
                query=query,
                mode="track",
                topic_only=topic_only,
                candidates=candidates,
            )
        )
        msg = format_track_candidates(query, candidates, topic_only=topic_only)
        kb = build_track_keyboard(session)
        self._reply_or_edit(chat_id, edit_message_id, msg, reply_markup=kb)

    def _run_album_search(
        self,
        chat_id: int,
        query: str,
        *,
        edit_message_id: int | None = None,
    ) -> None:
        try:
            candidates = self.media.search_albums(query, limit=self.config.search_limit)
        except MediaError as exc:
            LOGGER.warning("Album search failed query=%r: %s", query, exc)
            self._reply_or_edit(chat_id, edit_message_id, f"❌ 专辑搜索失败：<code>{html.escape(str(exc))}</code>")
            return
        LOGGER.info("Album search query=%r -> %d candidates", query, len(candidates))
        if not candidates:
            self._reply_or_edit(chat_id, edit_message_id, f"未在 YouTube 找到相关专辑/歌单：<code>{html.escape(query)}</code>")
            return

        sid = secrets.token_hex(4)
        session = self.sessions.put(
            SearchSession(
                session_id=sid,
                chat_id=chat_id,
                query=query,
                mode="album",
                candidates=candidates,
            )
        )
        msg = format_album_candidates(query, candidates)
        kb = build_album_keyboard(session)
        self._reply_or_edit(chat_id, edit_message_id, msg, reply_markup=kb)

    def _run_download_track(self, chat_id: int, status_id: int | None, url: str, video_id_hint: str) -> None:
        try:
            item = self.media.download_track(url, video_id_hint=video_id_hint)
        except Exception as exc:
            # Log before replying: the chat reply is otherwise the only record of why a download failed.
            LOGGER.warning("Track download failed video=%s: %s: %s", video_id_hint or "-", type(exc).__name__, str(exc)[:300])
            self._reply_or_edit(chat_id, status_id, f"❌ 下载/整理失败：<code>{html.escape(str(exc)[:300])}</code>")
            return

        scan_note = self._trigger_scan_note()
        mb = item.size_bytes / (1024 * 1024)
        if item.skipped_existing:
            text = (
                f"♻️ <b>曲库已存在，跳过重复下载</b>\n"
                f"📁 <code>{html.escape(item.rel_path)}</code> ({mb:.1f} MB)\n"
                f"{scan_note}"
            )
        else:
            text = (
                f"✅ <b>单曲已入库</b>\n"
                f"🎵 {html.escape(item.artist)} — {html.escape(item.title)}\n"
                f"📁 <code>{html.escape(item.rel_path)}</code> ({mb:.1f} MB)\n"
                f"{scan_note}"
            )
        self._reply_or_edit(chat_id, status_id, text)

    def _run_download_album(self, chat_id: int, status_id: int | None, playlist_url: str, title_hint: str) -> None:
        try:
            album_name, items = self.media.download_album(
                playlist_url,
                max_tracks=self.config.max_album_tracks,
                album_title_hint=title_hint,
            )
        except Exception as exc:
            LOGGER.warning("Album download failed title=%r: %s: %s", title_hint, type(exc).__name__, str(exc)[:300])
            self._reply_or_edit(chat_id, status_id, f"❌ 专辑下载失败：<code>{html.escape(str(exc)[:300])}</code>")
            return

        new_items = [x for x in items if not x.skipped_existing]
        skipped_items = [x for x in items if x.skipped_existing]
        total_mb = sum(x.size_bytes for x in items) / (1024 * 1024)
        scan_note = self._trigger_scan_note()

        sample_lines = [f"• <code>{html.escape(x.rel_path)}</code>" for x in items[:8]]
        if len(items) > 8:
            sample_lines.append(f"• … 其余 {len(items) - 8} 首")

        text = (
            f"✅ <b>专辑已处理完成</b>: <b>{html.escape(album_name)}</b>\n"
            f"新增 {len(new_items)} 首，已有跳过 {len(skipped_items)} 首 · 合计 {total_mb:.1f} MB\n"
            + "\n".join(sample_lines)
            + f"\n{scan_note}"
        )
        self._reply_or_edit(chat_id, status_id, text)

    def _run_library_search(self, chat_id: int, queries: list[str]) -> None:
        if not self.subsonic.configured:
            self.tg.send_message(chat_id, "⚠️ Navidrome 凭据未配置，无法查询曲库。")
            return
        lines: list[str] = []
        for q in queries[:3]:
            try:
                res = self.subsonic.search3(q)
            except SubsonicError as exc:
                LOGGER.warning("Library search failed query=%r: %s", q, exc)
                lines.append(f"❌ 查询 <code>{html.escape(q)}</code> 失败：{html.escape(str(exc))}")
                continue
            songs = res.get("song") or []
            albums = res.get("album") or []
            LOGGER.info("Library search query=%r -> %d songs, %d albums", q, len(songs), len(albums))
            lines.append(f"🔍 <b>曲库检索</b>: <code>{html.escape(q)}</code>")
            if not songs and not albums:
                lines.append("  （Navidrome 暂未收录）")
                continue
            for alb in albums[:3]:
                lines.append(
                    f"  💿 {html.escape(str(alb.get('artist', '')))} — {html.escape(str(alb.get('name', '')))} "
                    f"({alb.get('songCount', 0)}首)"
                )
            for s in songs[:5]:
                lines.append(f"  🎵 {html.escape(str(s.get('artist', '')))} — {html.escape(str(s.get('title', '')))}")
        self.tg.send_message(chat_id, "\n".join(lines))

    def _run_scan_job(self, chat_id: int) -> None:
        self.tg.send_message(chat_id, self._trigger_scan_note())

    def _trigger_scan_note(self) -> str:
        if not self.subsonic.configured:
            return "ℹ️ Navidrome 凭据未配置（等待每小时自动扫库）。"
        try:
            status = self.subsonic.scan_and_wait()
            count = status.get("count", "?")
            scanning = status.get("scanning", False)
            state = "仍在扫库中" if scanning else "扫库已完成"
            return f"🎶 Navidrome {state}（当前总曲目：{count}）"
        except SubsonicError as exc:
            return f"⚠️ 音频已写入 /music，但触发 Navidrome 扫库失败：{html.escape(str(exc))}"

    def _send_help(self, chat_id: int) -> None:
        self.tg.send_message(
            chat_id,
            "<b>Homelab 音乐下载助手</b>\n\n"
            "• 直接发<b>文字</b>或<b>语音</b>，例如：<code>帮我下载周杰伦的晴天</code>、<code>搜 BigBang Made 专辑</code>\n"
            "• 直接贴 YouTube / YouTube Music 链接下载\n"
            "• <code>/search &lt;词&gt;</code> — 搜索单曲并选候选\n"
            "• <code>/album &lt;词&gt;</code> — 搜索专辑/歌单（M4A 低存储占用）\n"
            "• <code>/lib &lt;词&gt;</code> — 查询 Navidrome 曲库是否已有\n"
            "• <code>/scan</code> — 立即触发 Navidrome 扫库\n"
            "• <code>/status</code> — 查看下载统计与连通状态",
        )

    def _send_status(self, chat_id: int) -> None:
        count, total_bytes = self.media.index.stats()
        music_writable = self.config.music_dir.is_dir() and os.access(self.config.music_dir, os.W_OK)
        nd_state = "未配置"
        if self.subsonic.configured:
            try:
                nd_state = "在线 ✅" if self.subsonic.ping() else "异常"
            except SubsonicError as exc:
                nd_state = f"失败 ({html.escape(str(exc))})"
        self.tg.send_message(
            chat_id,
            f"<b>Music Bot 状态</b>\n"
            f"• 已记录入库音轨：{count} 首（{total_bytes / (1024 * 1024):.1f} MB）\n"
            f"• /music NFS 可写：{'是 ✅' if music_writable else '否 ❌'}\n"
            f"• Navidrome Subsonic：{nd_state}\n"
            f"• LiteLLM 网关（语音+意图）：{'已配置 ✅' if self.llm.configured else '未配置（纯规则模式）'}",
        )

    def _reply_or_edit(
        self,
        chat_id: int,
        message_id: int | None,
        text: str,
        *,
        reply_markup: dict[str, Any] | None = None,
    ) -> None:
        if message_id:
            try:
                self.tg.edit_message(chat_id, message_id, text, reply_markup=reply_markup)
                return
            except Exception:
                pass
        self.tg.send_message(chat_id, text, reply_markup=reply_markup)


def main() -> int:
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    config = Config.from_env()
    if not config.telegram_allowed_user_ids:
        LOGGER.warning("TELEGRAM_ALLOWED_USER_IDS is empty: bot runs fail-closed and rejects all Telegram users")

    bot = MusicBot(config)
    health_server = start_health_server(config.health_port, lambda: bot.is_ready)

    def _handle_sig(_signum: int, _frame: Any) -> None:
        LOGGER.info("Shutdown signal received")
        bot.stop()
        health_server.shutdown()

    signal.signal(signal.SIGTERM, _handle_sig)
    signal.signal(signal.SIGINT, _handle_sig)

    try:
        bot.start()
    finally:
        bot.stop()
        health_server.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
