# -*- coding: utf-8 -*-
"""
Offline tests for the TV power-off worker.  A fake TV answers the commands, so
neither Kodi, IR nor CEC is needed.
"""

import os
import sys
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from resources.lib import tvpower

OFF, ON, NO_ANSWER = 0, 1, 2


class FakeSettings(object):
    def __init__(self, verify="verify", retries=3):
        self.values = {
            "tv_command_mode": "shell",
            "tv_off_command": "ir",
            "tv_off_verify_command": verify,
            "tv_off_max_retries": retries,
        }

    def raw_string(self, key, default=""):
        return self.values.get(key) or default

    def raw_int(self, key, default=0):
        return self.values.get(key, default)


class FakeCancel(object):
    """An Event whose wait() returns at once, so tests need no real time."""

    def __init__(self, cancel_after=None):
        self.waits = 0
        self.cancel_after = cancel_after
        self._set = False

    def is_set(self):
        return self._set

    def set(self):
        self._set = True

    def wait(self, _seconds):
        self.waits += 1
        if self.cancel_after is not None and self.waits >= self.cancel_after:
            self._set = True
        return self._set


class FakeTv(object):
    """The IR code toggles it, except for the sends listed in `missed`."""

    def __init__(self, on=True, missed=(), answers=None):
        self.on = on
        self.missed = missed
        self.answers = list(answers or [])
        self.sends = 0

    def run(self, command, _mode, _log, timeout=None):
        if command == "ir":
            self.sends += 1
            if self.sends not in self.missed:
                self.on = not self.on
            return 0
        if self.answers:
            return self.answers.pop(0)
        return ON if self.on else OFF


def run_worker(tv, cancel=None, **settings):
    log = []
    worker = tvpower.TvPowerOff(FakeSettings(**settings),
                                lambda msg, force=False: log.append(msg))
    with mock.patch.object(tvpower, "run_detached", tv.run):
        worker._worker(cancel or FakeCancel())
    return log


class TestWorker(unittest.TestCase):
    def test_tv_already_off_sends_nothing(self):
        """Regression: TV switched off by hand was toggled back on."""
        tv = FakeTv(on=False)
        run_worker(tv)
        self.assertEqual((tv.sends, tv.on), (0, False))

    def test_tv_on_is_switched_off_with_one_send(self):
        tv = FakeTv()
        log = run_worker(tv)
        self.assertEqual((tv.sends, tv.on), (1, False))
        self.assertIn("TV confirmed off", log)

    def test_missed_ir_code_is_sent_again(self):
        tv = FakeTv(missed=(1,))
        run_worker(tv)
        self.assertEqual((tv.sends, tv.on), (2, False))

    def test_retries_are_bounded(self):
        tv = FakeTv(missed=range(1, 100))
        run_worker(tv, retries=3)
        self.assertEqual(tv.sends, 4)

    def test_missing_answers_are_asked_again(self):
        """The LG skips single answers although its state is stable."""
        tv = FakeTv(on=False, answers=[NO_ANSWER, None])
        run_worker(tv)
        self.assertEqual((tv.sends, tv.on), (0, False))

    def test_missing_answers_after_the_send_do_not_toggle_again(self):
        tv = FakeTv(answers=[ON, NO_ANSWER, NO_ANSWER])
        run_worker(tv)
        self.assertEqual((tv.sends, tv.on), (1, False))

    def test_no_answer_at_all_sends_exactly_once(self):
        tv = FakeTv(answers=[NO_ANSWER] * 50)
        run_worker(tv)
        self.assertEqual(tv.sends, 1)

    def test_without_verify_command_sends_exactly_once(self):
        tv = FakeTv(missed=(1,))
        run_worker(tv, verify="")
        self.assertEqual(tv.sends, 1)

    def test_cancel_stops_the_retry(self):
        tv = FakeTv(missed=(1,))
        run_worker(tv, cancel=FakeCancel(cancel_after=5))
        self.assertEqual(tv.sends, 1)

    def test_cancel_during_the_first_check_prevents_the_send(self):
        tv = FakeTv()
        cancel = FakeCancel()

        def run(command, *args, **kwargs):
            rc = tv.run(command, *args, **kwargs)
            cancel.set()
            return rc

        worker = tvpower.TvPowerOff(FakeSettings(), lambda *a, **k: None)
        with mock.patch.object(tvpower, "run_detached", run):
            worker._worker(cancel)
        self.assertEqual(tv.sends, 0)

    def test_send_runs_in_the_background_and_can_be_cancelled(self):
        tv = FakeTv(missed=range(1, 100))
        sent = threading.Event()

        def run(command, *args, **kwargs):
            rc = tv.run(command, *args, **kwargs)
            if command == "ir":
                sent.set()
            return rc

        worker = tvpower.TvPowerOff(FakeSettings(), lambda *a, **k: None)
        with mock.patch.object(tvpower, "run_detached", run):
            worker.send()
            self.assertTrue(sent.wait(5))
            thread = worker._thread
            worker.cancel()
            thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(tv.sends, 1)


if __name__ == "__main__":
    unittest.main()
