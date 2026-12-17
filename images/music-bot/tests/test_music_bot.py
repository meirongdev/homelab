"""Unit tests for music-bot modules (offline, deterministic, zero network dependency)."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

PACKAGE_ROOT = Path(__file__).resolve().parents[1]
if str(PACKAGE_ROOT) not in sys.path:
    sys.path.insert(0, str(PACKAGE_ROOT))

from music_bot.bot import MusicBot, SearchSession, build_album_keyboard, build_track_keyboard  # noqa: E402
from music_bot.config import Config, parse_allowed_user_ids  # noqa: E402
from music_bot.llm import LiteLLMClient, fallback_parse_request  # noqa: E402
from music_bot.media import (  # noqa: E402
    Candidate,
    ImportedTrack,
    LibraryIndex,
    atomic_copy_to_library,
    build_beets_config,
    clean_youtube_metadata,
    detect_youtube_url,
    parse_yt_search_payload,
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


if __name__ == "__main__":
    unittest.main()
