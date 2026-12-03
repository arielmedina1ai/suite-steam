"""Aviso nativo antes da janela do Flet. Sem splash e sem segundo executavel."""
from __future__ import annotations

import sys
import threading
import time
import unicodedata
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from services.opening_notice import (  # noqa: E402
    OPENING_TEXT,
    OPENING_TITLE,
    OpeningNotice,
    _MB_OPENING,
    _MB_SETFOREGROUND,
    _MB_TOPMOST,
    close_opening_notice,
    modeless_spec,
    show_opening_notice,
)
import services.opening_notice as opening_notice  # noqa: E402


class OpeningCopyTests(unittest.TestCase):
    def test_text_has_no_accent_and_says_the_suite_is_opening(self) -> None:
        for text in (OPENING_TITLE, OPENING_TEXT):
            self.assertTrue(text.isascii(), text)
            self.assertEqual(unicodedata.normalize("NFD", text), text)
        self.assertEqual(OPENING_TITLE, "Suite")
        self.assertEqual(OPENING_TEXT, "A Suite esta abrindo.")

    def test_modeless_box_is_a_visible_topmost_window(self) -> None:
        spec = modeless_spec()
        self.assertEqual(spec["title"], OPENING_TITLE)
        self.assertEqual(spec["text"], OPENING_TEXT)
        self.assertTrue(int(spec["ex_style"]) & 0x00000008)  # WS_EX_TOPMOST
        self.assertTrue(int(spec["style"]) & 0x10000000)  # WS_VISIBLE
        self.assertTrue(int(spec["style"]) & 0x00C00000)  # WS_CAPTION
        self.assertTrue(int(spec["style"]) & 0x00080000)  # WS_SYSMENU

    def test_message_box_fallback_is_topmost_but_not_system_modal(self) -> None:
        self.assertTrue(_MB_OPENING & _MB_TOPMOST)
        self.assertTrue(_MB_OPENING & _MB_SETFOREGROUND)
        self.assertFalse(_MB_OPENING & 0x00001000)  # MB_SYSTEMMODAL
        self.assertFalse(_MB_OPENING & 0x00002000)  # MB_TASKMODAL


class OpeningNoticeTests(unittest.TestCase):
    def test_show_is_a_noop_off_windows(self) -> None:
        notice = OpeningNotice()

        def fail_open():
            raise AssertionError("nao devia abrir caixa")

        notice._open_modeless = fail_open
        notice._open_message_box = fail_open
        with patch("services.opening_notice.sys.platform", "linux"):
            notice.show()
        notice.close()
        self.assertIsNone(notice._thread)

    def test_close_before_show_does_not_open_the_box(self) -> None:
        notice = OpeningNotice()
        notice.close()
        notice._open_modeless = lambda: (_ for _ in ()).throw(AssertionError("caixa"))
        with patch("services.opening_notice.sys.platform", "win32"):
            notice.show()
        self.assertIsNone(notice._thread)

    def test_modeless_box_is_up_before_show_returns(self) -> None:
        notice = OpeningNotice()
        pumping = threading.Event()

        def pump() -> None:
            pumping.set()
            while not notice._close_requested:
                time.sleep(0.01)

        notice._open_modeless = lambda: 11
        notice._pump_until_closed = pump
        notice._open_message_box = lambda: (_ for _ in ()).throw(
            AssertionError("message box")
        )
        posted: list[int] = []
        notice._post_close = lambda hwnd: posted.append(hwnd)
        with patch("services.opening_notice.sys.platform", "win32"):
            started = time.monotonic()
            notice.show()
            elapsed = time.monotonic() - started
        self.assertLess(elapsed, 1.0)
        self.assertTrue(pumping.wait(1))
        self.assertEqual(notice._kind, "modeless")
        notice.close()
        notice._thread.join(1)
        self.assertEqual(posted, [11])
        self.assertFalse(notice._thread.is_alive())

    def test_close_posts_only_once(self) -> None:
        notice = OpeningNotice()
        posted: list[int] = []
        notice._kind = "modeless"
        notice._hwnd = 4
        notice._post_close = lambda hwnd: posted.append(hwnd)
        notice.close()
        notice.close()
        self.assertEqual(posted, [4])

    def test_failed_modeless_window_falls_back_to_the_windows_box(self) -> None:
        notice = OpeningNotice()
        visible = threading.Event()

        def open_box() -> None:
            visible.set()
            while not notice._close_requested:
                time.sleep(0.01)

        notice._open_modeless = lambda: 0
        notice._open_message_box = open_box
        notice._find_message_box = lambda: 77 if visible.is_set() else 0
        posted: list[int] = []
        notice._post_message_box_close = lambda hwnd: posted.append(hwnd)
        with patch("services.opening_notice.sys.platform", "win32"):
            started = time.monotonic()
            notice.show()
            elapsed = time.monotonic() - started
        self.assertLess(elapsed, 1.5)
        self.assertTrue(visible.is_set())
        self.assertEqual(notice._kind, "messagebox")
        notice.close()
        notice._thread.join(1)
        self.assertIn(77, posted)
        self.assertFalse(notice._thread.is_alive())

    def test_public_show_on_linux_does_not_start_a_thread(self) -> None:
        if sys.platform.startswith("win"):
            self.skipTest("so vale fora do Windows")
        previous = opening_notice._notice
        opening_notice._notice = None
        try:
            show_opening_notice()
            self.assertIsNotNone(opening_notice._notice)
            self.assertIsNone(opening_notice._notice._thread)
            close_opening_notice()
            close_opening_notice()
        finally:
            opening_notice._notice = previous

    def test_close_without_a_notice_is_safe(self) -> None:
        previous = opening_notice._notice
        opening_notice._notice = None
        try:
            close_opening_notice()
        finally:
            opening_notice._notice = previous


class BootWiringTests(unittest.TestCase):
    def test_boot_shows_the_notice_before_flet_is_imported(self) -> None:
        source = (ROOT / "src" / "main.py").read_text(encoding="utf-8")
        boot = source.index('if __name__ == "__main__":\n    prepare_primary_instance()')
        flet_import = source.index("import flet as ft")
        self.assertLess(boot, flet_import)
        finish = source.index("def _finish_process()")
        run = source.index("ft.run(main, assets_dir=str(config.ASSETS_DIR))", finish)
        self.assertIn("_finish_process()", source[run:])

    def test_primary_instance_shows_the_notice(self) -> None:
        import main

        previous = main._hub_instance
        try:
            with patch("main.HubInstance") as hub_cls, patch(
                "services.opening_notice.show_opening_notice"
            ) as show:
                hub = hub_cls.return_value
                hub.acquire.return_value = True
                main.prepare_primary_instance()
            show.assert_called_once()
            hub.notify_restore.assert_not_called()
        finally:
            main._hub_instance = previous

    def test_second_instance_does_not_show_the_notice(self) -> None:
        import main

        previous = main._hub_instance
        try:
            with patch("main.HubInstance") as hub_cls, patch(
                "services.opening_notice.show_opening_notice"
            ) as show:
                hub = hub_cls.return_value
                hub.acquire.return_value = False
                with self.assertRaises(SystemExit) as caught:
                    main.prepare_primary_instance()
            self.assertEqual(caught.exception.code, 0)
            show.assert_not_called()
            hub.notify_restore.assert_called_once()
        finally:
            main._hub_instance = previous

    def test_finish_process_closes_the_notice_and_releases_the_mutex(self) -> None:
        import main

        previous = main._hub_instance
        hub = Mock()
        main._hub_instance = hub
        try:
            with patch("main.close_opening_notice") as close:
                main._finish_process()
            close.assert_called_once()
            hub.release.assert_called_once()
        finally:
            main._hub_instance = previous


if __name__ == "__main__":
    unittest.main()
