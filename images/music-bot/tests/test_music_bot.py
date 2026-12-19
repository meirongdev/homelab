"""Unit tests for music-bot modules (offline, deterministic, zero network dependency)."""

from __future__ import annotations

import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import subprocess

import requests

PACKAGE_ROOT = Path(__file__).resolve().parents[1]
if str(PACKAGE_ROOT) not in sys.path:
    sys.path.insert(0, str(PACKAGE_ROOT))

from music_bot.bot import (  # noqa: E402
    MusicBot,
    SearchSession,
    TelegramClient,
    build_album_keyboard,
    build_track_keyboard,
)
from music_bot.config import Config, parse_allowed_user_ids  # noqa: E402
from music_bot.llm import LiteLLMClient, fallback_parse_request  # noqa: E402
from music_bot.media import (  # noqa: E402
    Candidate,
    ImportedTrack,
    LibraryIndex,
    MediaError,
    MediaPipeline,
    atomic_copy_to_library,
    build_beets_config,
    clean_youtube_metadata,
    detect_youtube_url,
    is_retryable_download_error,
    parse_yt_search_payload,
    ytdlp_error_summary,
)
from music_bot.subsonic import SubsonicClient  # noqa: E402


class ConfigTests(unittest.TestCase):
    def test_allowlist_fail_closed_when_empty(self) -> None:
        self.assertEqual(parse_allowed_user_ids(""), frozenset())
        cfg = Config.from_env({"TELEGRAM_BOT_TOKEN": "dummy-token"})
        self.assertFalse(cfg.is_user_allowed(123456))
        self.assertFalse(cfg.is_user_allowed(None))

    def test_allowlist_accepts_multiple_ids(self) -> None:
        cfg = Config.from_env(
            {
                "TELEGRAM_BOT_TOKEN": "dummy-token",
                "TELEGRAM_ALLOWED_USER_IDS": "1001, 2002;3003",
            }
        )
        self.assertTrue(cfg.is_user_allowed(1001))
        self.assertTrue(cfg.is_user_allowed(2002))
        self.assertFalse(cfg.is_user_allowed(9999))


class LLMTests(unittest.TestCase):
    def test_fallback_parser_track_album_library(self) -> None:
        track = fallback_parse_request("帮我下载周杰伦的晴天")
        self.assertEqual(track.action, "search_track")
        self.assertEqual(track.queries, ["周杰伦的晴天"])

        album = fallback_parse_request("帮我搜索 BigBang 的 MADE 专辑")
        self.assertEqual(album.action, "search_album")
        self.assertIn("BigBang", album.queries[0])

        lib = fallback_parse_request("曲库里有没有夜曲")
        self.assertEqual(lib.action, "search_library")
        self.assertEqual(lib.queries, ["夜曲"])

    def test_llm_strips_think_tags_and_falls_back_on_error(self) -> None:
        session = MagicMock()
        ok_resp = MagicMock()
        ok_resp.json.return_value = {
            "choices": [
                {
                    "message": {
                        "content": '<think>reasoning</think>\n```json\n{"action":"search_album","queries":["BIGBANG MADE full album"],"topic_only":true}\n```'
                    }
                }
            ]
        }
        session.post.return_value = ok_resp

        client = LiteLLMClient("http://litellm:4000", "sk-test", "chat", "asr", session=session)
        intent = client.parse_music_request("下载 BigBang MADE 专辑纯音频")
        self.assertEqual(intent.action, "search_album")
        self.assertEqual(intent.queries, ["BIGBANG MADE full album"])
        self.assertTrue(intent.topic_only)
        self.assertTrue(intent.used_llm)

        # Simulate LiteLLM outage -> fail open locally.
        session.post.side_effect = RuntimeError("gateway sleeping")
        fb = client.parse_music_request("下载晴天")
        self.assertFalse(fb.used_llm)
        self.assertEqual(fb.action, "search_track")
        self.assertEqual(fb.queries, ["晴天"])


class SubsonicTests(unittest.TestCase):
    def test_auth_token_salted_md5(self) -> None:
        client = SubsonicClient("http://navidrome:4533", "admin", "secret")
        params = client.build_auth_params(salt="abcdef")
        self.assertEqual(params["u"], "admin")
        self.assertEqual(params["s"], "abcdef")
        self.assertEqual(len(params["t"]), 32)
        self.assertEqual(params["f"], "json")


class MediaHelpersTests(unittest.TestCase):
    def test_detect_youtube_urls(self) -> None:
        single = detect_youtube_url("听这首 https://youtu.be/dQw4w9WgXcQ?si=1")
        self.assertIsNotNone(single)
        assert single is not None
        self.assertTrue(single.has_video)
        self.assertFalse(single.has_playlist)

        combo = detect_youtube_url("https://www.youtube.com/watch?v=abc123&list=PLxyz")
        self.assertIsNotNone(combo)
        assert combo is not None
        self.assertTrue(combo.has_video)
        self.assertTrue(combo.has_playlist)

        pl = detect_youtube_url("https://music.youtube.com/playlist?list=OLAK5uy_123")
        self.assertIsNotNone(pl)
        assert pl is not None
        self.assertFalse(pl.has_video)
        self.assertTrue(pl.has_playlist)

    def test_clean_metadata_and_search_payload(self) -> None:
        artist, title, _album = clean_youtube_metadata(
            "BIGBANG - HARU HARU (M/V) [HD]",
            "BIGBANG - Topic",
        )
        self.assertEqual(artist, "BIGBANG")
        self.assertEqual(title, "HARU HARU")

        payload = {
            "entries": [
                {
                    "id": "OLAK5uy_demo",
                    "title": "MADE",
                    "channel": "BIGBANG",
                    "playlist_count": 11,
                }
            ]
        }
        albums = parse_yt_search_payload(payload, kind="album")
        self.assertEqual(len(albums), 1)
        self.assertEqual(albums[0].url, "https://www.youtube.com/playlist?list=OLAK5uy_demo")

    def test_atomic_copy_and_sqlite_index_recover_after_manual_delete(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            music_dir = root / "music"
            data_dir = root / "data"
            staged = root / "staged"
            staged.mkdir()
            src = staged / "song.m4a"
            src.write_bytes(b"fake-m4a-payload")

            dest = music_dir / "Artist" / "Album" / "01 Song.m4a"
            self.assertTrue(atomic_copy_to_library(src, dest))
            self.assertTrue(dest.exists())
            self.assertFalse(list(dest.parent.glob(".*.part.*")))
            # Re-copying without overwrite returns False instead of clobbering.
            self.assertFalse(atomic_copy_to_library(src, dest, overwrite=False))

            idx = LibraryIndex(data_dir / "music-bot.db")
            idx.record(
                ImportedTrack(
                    video_id="vid123",
                    artist="Artist",
                    album="Album",
                    title="Song",
                    rel_path="Artist/Album/01 Song.m4a",
                    size_bytes=src.stat().st_size,
                )
            )
            self.assertEqual(idx.find_existing("vid123", music_dir), "Artist/Album/01 Song.m4a")
            self.assertEqual(idx.stats(), (1, src.stat().st_size))

            # If deleted on NAS directly, index forgets stale row so re-download works.
            dest.unlink()
            self.assertIsNone(idx.find_existing("vid123", music_dir))

    def test_beets_config_fetchart_sources_is_list(self) -> None:
        cfg = build_beets_config(beets_library=Path("/data/beets-library.db"), staged_dir=Path("/tmp/staged"))
        self.assertIsInstance(cfg["fetchart"]["sources"], list)
        self.assertEqual(cfg["import"]["quiet_fallback"], "asis")
        self.assertEqual(cfg["library"], "/data/beets-library.db")


_HTTP_403_STDERR = (
    "[download]   0.2% of 4.35MiB at 2.54MiB/s ETA 00:01\n"
    "ERROR: unable to download video data: HTTP Error 403: Forbidden\n"
)


def _completed(returncode: int, stderr: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(args=["yt-dlp"], returncode=returncode, stdout="", stderr=stderr)


class DownloadRetryTests(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        root = Path(self._td.name)
        self.dl_dir = root / "dl"
        self.dl_dir.mkdir()
        self.pipeline = MediaPipeline(music_dir=root / "music", data_dir=root / "data", work_dir=root / "work")

    def tearDown(self) -> None:
        self._td.cleanup()

    def _download(self) -> None:
        self.pipeline._run_download(
            ["yt-dlp", "url"], env={}, dl_dir=self.dl_dir, partial_glob="01_vid.*", video_ref="vid"
        )

    def test_error_summary_prefers_error_lines_over_stderr_head(self) -> None:
        self.assertEqual(
            ytdlp_error_summary(_HTTP_403_STDERR),
            "ERROR: unable to download video data: HTTP Error 403: Forbidden",
        )
        self.assertEqual(ytdlp_error_summary("x" * 400 + "tail"), ("x" * 400 + "tail")[-300:])
        self.assertEqual(ytdlp_error_summary(""), "yt-dlp failed")
        self.assertTrue(is_retryable_download_error(_HTTP_403_STDERR))
        self.assertFalse(is_retryable_download_error("ERROR: [youtube] vid: Video unavailable"))

    def test_403_is_retried_once_after_removing_partial_files(self) -> None:
        part = self.dl_dir / "01_vid.m4a.part"
        other = self.dl_dir / "02_other.m4a"
        other.write_bytes(b"keep")
        part_existed_at_call: list[bool] = []

        def fake_run(*_args, **_kwargs):
            part_existed_at_call.append(part.exists())
            if len(part_existed_at_call) == 1:
                part.write_bytes(b"partial")  # first attempt dies mid-download, leaving a .part
                return _completed(1, _HTTP_403_STDERR)
            return _completed(0)

        with patch("music_bot.media.subprocess.run", side_effect=fake_run) as run, self.assertLogs(
            "music_bot.media", level="INFO"
        ) as logs:
            self._download()

        self.assertEqual(run.call_count, 2)
        self.assertEqual(part_existed_at_call, [False, False])  # partial removed before the retry ran
        self.assertTrue(other.exists())  # other tracks' files in the shared album dir survive
        self.assertTrue(any("attempt=1/2 (retrying)" in line for line in logs.output))
        self.assertTrue(any("succeeded on retry" in line for line in logs.output))

    def test_non_403_failure_is_not_retried(self) -> None:
        with patch(
            "music_bot.media.subprocess.run", return_value=_completed(1, "ERROR: [youtube] vid: Video unavailable\n")
        ) as run, self.assertLogs("music_bot.media", level="WARNING"):
            with self.assertRaises(MediaError) as ctx:
                self._download()
        self.assertEqual(run.call_count, 1)
        self.assertEqual(str(ctx.exception), "ERROR: [youtube] vid: Video unavailable")

    def test_403_twice_raises_with_error_summary(self) -> None:
        with patch("music_bot.media.subprocess.run", return_value=_completed(1, _HTTP_403_STDERR)) as run, self.assertLogs(
            "music_bot.media", level="WARNING"
        ) as logs:
            with self.assertRaises(MediaError) as ctx:
                self._download()
        self.assertEqual(run.call_count, 2)
        self.assertIn("HTTP Error 403", str(ctx.exception))
        self.assertTrue(any("attempt=2/2:" in line for line in logs.output))


class BotSecurityTests(unittest.TestCase):
    def test_unauthorized_user_is_dropped(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cfg = Config.from_env(
                {
                    "TELEGRAM_BOT_TOKEN": "token",
                    "TELEGRAM_ALLOWED_USER_IDS": "777",
                    "MUSIC_DIR": str(root / "music"),
                    "DATA_DIR": str(root / "data"),
                    "WORK_DIR": str(root / "work"),
                }
            )
            tg = MagicMock()
            bot = MusicBot(cfg, telegram=tg)
            bot.handle_update({"update_id": 1, "message": {"chat": {"id": 999}, "from": {"id": 999}, "text": "/status"}})
            tg.send_message.assert_not_called()

            bot.handle_update({"update_id": 2, "message": {"chat": {"id": 777}, "from": {"id": 777}, "text": "/help"}})
            tg.send_message.assert_called_once()

    def test_inline_keyboards_respect_telegram_64_byte_callback_limit(self) -> None:
        cands = [
            Candidate(video_id=f"vid{i}", title=f"Track {i}", channel="Artist", url=f"https://youtu.be/vid{i}")
            for i in range(5)
        ]
        sess = SearchSession(session_id="a1b2c3d4", chat_id=1, query="test", mode="track", candidates=cands)
        for row in build_track_keyboard(sess)["inline_keyboard"]:
            for btn in row:
                self.assertLessEqual(len(btn["callback_data"].encode("utf-8")), 64)
        for row in build_album_keyboard(sess)["inline_keyboard"]:
            for btn in row:
                self.assertLessEqual(len(btn["callback_data"].encode("utf-8")), 64)


class TelegramClientTests(unittest.TestCase):
    def _ok_response(self, message_id: int) -> MagicMock:
        resp = MagicMock()
        resp.status_code = 200
        resp.json.return_value = {"ok": True, "result": {"message_id": message_id}}
        return resp

    @patch("music_bot.bot.time.sleep", return_value=None)
    def test_transient_timeout_is_retried(self, sleep: MagicMock) -> None:
        session = MagicMock()
        session.post.side_effect = [requests.ReadTimeout("timed out"), self._ok_response(7)]
        client = TelegramClient("dummy-token", session=session)

        self.assertEqual(client.send_message(123, "hello"), 7)
        self.assertEqual(session.post.call_count, 2)
        sleep.assert_called_once_with(1.0)

    @patch("music_bot.bot.time.sleep", return_value=None)
    def test_rate_limit_honors_retry_after(self, sleep: MagicMock) -> None:
        limited = MagicMock()
        limited.status_code = 429
        limited.json.return_value = {
            "ok": False,
            "error_code": 429,
            "description": "Too Many Requests",
            "parameters": {"retry_after": 3},
        }
        session = MagicMock()
        session.post.side_effect = [limited, self._ok_response(9)]
        client = TelegramClient("dummy-token", session=session)

        self.assertEqual(client.send_message(123, "hello"), 9)
        sleep.assert_called_once_with(3.0)

    @patch("music_bot.bot.time.sleep", return_value=None)
    def test_bad_request_is_not_retried(self, sleep: MagicMock) -> None:
        bad = MagicMock()
        bad.status_code = 400
        bad.json.return_value = {"ok": False, "error_code": 400, "description": "Bad Request: chat not found"}
        session = MagicMock()
        session.post.return_value = bad
        client = TelegramClient("dummy-token", session=session)

        with self.assertRaises(RuntimeError):
            client.send_message(123, "hello")
        self.assertEqual(session.post.call_count, 1)
        sleep.assert_not_called()

    @patch("music_bot.bot.time.sleep", return_value=None)
    def test_get_updates_does_not_retry_inside_client(self, sleep: MagicMock) -> None:
        session = MagicMock()
        session.post.side_effect = requests.ReadTimeout("timed out")
        client = TelegramClient("dummy-token", session=session)

        with self.assertRaises(RuntimeError):
            client.get_updates(offset=None, poll_timeout_sec=25)
        self.assertEqual(session.post.call_count, 1)
        sleep.assert_not_called()


class AsyncSearchTests(unittest.TestCase):
    def _make_bot(self, root: str) -> MusicBot:
        cfg = Config.from_env(
            {
                "TELEGRAM_BOT_TOKEN": "token",
                "TELEGRAM_ALLOWED_USER_IDS": "777",
                "MUSIC_DIR": str(Path(root) / "music"),
                "DATA_DIR": str(Path(root) / "data"),
                "WORK_DIR": str(Path(root) / "work"),
                "SEARCH_WORKERS": "1",
            }
        )
        return MusicBot(cfg, telegram=MagicMock(), llm=MagicMock(), media=MagicMock(), subsonic=MagicMock())

    def test_search_runs_while_download_worker_is_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bot = self._make_bot(td)
            download_started = threading.Event()
            release_download = threading.Event()
            search_done = threading.Event()
            bot.start_workers()
            try:
                bot.enqueue(lambda: (download_started.set(), release_download.wait(2.0)))
                self.assertTrue(download_started.wait(1.0))
                bot.enqueue_search(search_done.set)
                self.assertTrue(search_done.wait(1.0), "search pool must not wait for the download queue")
            finally:
                release_download.set()
                bot.stop()

    def test_search_command_acks_then_pushes_results(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bot = self._make_bot(td)
            bot.media.search_tracks.return_value = [
                Candidate(
                    video_id="vid1",
                    title="晴天",
                    channel="周杰伦 - Topic",
                    url="https://www.youtube.com/watch?v=vid1",
                    duration_sec=269,
                    kind="track",
                )
            ]
            bot.tg.send_message.side_effect = [101, 202]
            done = threading.Event()
            bot.tg.delete_message.side_effect = lambda *args, **kwargs: done.set()
            bot.start_workers()
            try:
                bot.handle_update(
                    {
                        "update_id": 1,
                        "message": {"chat": {"id": 777}, "from": {"id": 777}, "text": "/search 周杰伦 晴天"},
                    }
                )
                self.assertTrue(done.wait(2.0), "results should be pushed and the ack removed")
                bot.media.search_tracks.assert_called_once_with("周杰伦 晴天", limit=5, topic_only=False)
                self.assertEqual(bot.tg.send_message.call_count, 2)
                ack_call = bot.tg.send_message.call_args_list[0]
                self.assertIn("正在搜索", ack_call.args[1])
                result_call = bot.tg.send_message.call_args_list[1]
                self.assertIn("晴天", result_call.args[1])
                self.assertIn("reply_markup", result_call.kwargs)
                bot.tg.delete_message.assert_called_once_with(777, 101)
            finally:
                bot.stop()

    def test_search_still_pushes_result_when_ack_fails(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bot = self._make_bot(td)
            bot.media.search_tracks.return_value = [
                Candidate(video_id="vid1", title="晴天", channel="Artist", url="https://youtu.be/vid1")
            ]
            calls: list[tuple[tuple, dict]] = []
            done = threading.Event()

            def fake_send(*args, **kwargs):
                calls.append((args, kwargs))
                if len(calls) == 1:
                    raise RuntimeError("Telegram sendMessage HTTP error: ReadTimeout")
                done.set()
                return 202

            bot.tg.send_message.side_effect = fake_send
            bot.start_workers()
            try:
                bot.handle_update(
                    {
                        "update_id": 1,
                        "message": {"chat": {"id": 777}, "from": {"id": 777}, "text": "/search 周杰伦 晴天"},
                    }
                )
                self.assertTrue(done.wait(2.0), "result should still be pushed when the ack fails")
                self.assertEqual(len(calls), 2)
                self.assertIn("正在搜索", calls[0][0][1])
                self.assertIn("晴天", calls[1][0][1])
                bot.tg.delete_message.assert_not_called()
            finally:
                bot.stop()


if __name__ == "__main__":
    unittest.main()
