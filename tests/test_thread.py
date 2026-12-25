import math
import threading
import unittest
from unittest.mock import patch

import roul
import roul.thread


class ThreadTests(unittest.TestCase):
    def tearDown(self) -> None:
        roul.thread.stop_all()

    def test_rejects_invalid_intervals(self) -> None:
        with patch("builtins.print"):
            for interval in (True, 0, -1, math.inf, math.nan, threading.TIMEOUT_MAX + 1):
                with self.subTest(interval=interval):
                    self.assertFalse(roul.thread.start("task", interval, lambda: None))
                    self.assertEqual(roul.thread.get_running_tasks(), [])

    def test_failed_thread_start_does_not_leave_registration(self) -> None:
        with patch.object(threading.Thread, "start", side_effect=RuntimeError("start failed")):
            with self.assertRaisesRegex(RuntimeError, "start failed"):
                roul.thread.start("task", 1, lambda: None)
        self.assertEqual(roul.thread.get_running_tasks(), [])

    def test_debug_exception_removes_registration(self) -> None:
        handled = threading.Event()
        previous_debug = roul.DEBUG
        roul.DEBUG = True
        try:
            with patch.object(threading, "excepthook", side_effect=lambda args: handled.set()):
                self.assertTrue(roul.thread.start("task", 1, lambda: 1 / 0))
                self.assertTrue(handled.wait(1))
        finally:
            roul.DEBUG = previous_debug
        self.assertEqual(roul.thread.get_running_tasks(), [])

    def test_self_stop_does_not_remove_replacement(self) -> None:
        original = []
        replacement_started = threading.Event()
        replacement_ready = threading.Event()

        def run_replacement() -> None:
            replacement_started.set()
            replacement_ready.wait(1)

        def replace_self() -> None:
            original.append(threading.current_thread())
            self.assertTrue(roul.thread.stop("task"))
            self.assertTrue(roul.thread.start("task", 1, run_replacement))

        self.assertTrue(roul.thread.start("task", 1, replace_self))
        self.assertTrue(replacement_started.wait(1))
        original[0].join(1)
        self.assertFalse(original[0].is_alive())
        self.assertIn("task", roul.thread.get_running_tasks())
        replacement_ready.set()
        self.assertTrue(roul.thread.stop("task"))


if __name__ == "__main__":
    unittest.main()
