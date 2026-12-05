import contextlib
import copy
import io
import json
from unittest.mock import patch

from test_rtc import RtcCase, base_routine, rtc


class TestTransactionIO(RtcCase):
    def setUp(self):
        super().setUp()
        self.before = base_routine()
        self.write_routine(self.before)
        rtc.set_workspace(self.ws)
        rtc.seal_routine()
        self.old_state = {"rev": 1, "windows": [{"id": "wake", "state": "pending"}]}
        rtc.STATE.write_text(json.dumps(self.old_state), encoding="utf-8")
        self.after = copy.deepcopy(self.before)
        self.after["alarmWindows"][0]["disabled"] = True
        self.next_state = {"rev": 2, "windows": [{"id": "wake", "state": "cancelled"}]}

    def attempt(self, failure, rollback_failure=None, concurrent=False, committed=False):
        original = rtc.atomic_write
        routine_calls = 0

        def injected(path, *args, **kwargs):
            nonlocal routine_calls
            if path == rtc.STATE:
                if committed:
                    original(path, *args, **kwargs)
                if concurrent:
                    other = copy.deepcopy(self.after)
                    other["alarmWindows"][0]["label"] = "Concurrent edit"
                    rtc.ROUTINE.write_text(json.dumps(other), encoding="utf-8")
                raise failure
            if path == rtc.ROUTINE:
                routine_calls += 1
                if routine_calls == 2 and rollback_failure is not None:
                    raise rollback_failure
            return original(path, *args, **kwargs)

        err = io.StringIO()
        with patch.object(rtc, "atomic_write", injected), contextlib.redirect_stderr(err):
            rc = rtc._commit_routine_then_state(
                self.before,
                self.after,
                rtc.file_digest(rtc.ROUTINE),
                self.next_state,
                1,
                label="synthetic",
            )
        self.assertEqual(
            json.loads(rtc.STATE.read_text(encoding="utf-8")),
            self.next_state if committed else self.old_state,
        )
        return rc, err.getvalue()

    def test_disk_error_compensates_and_reseals(self):
        rc, err = self.attempt(OSError("synthetic disk full"))
        self.assertEqual(rc, 3)
        self.assertIn("已回滚", err)
        self.assertEqual(json.loads(rtc.ROUTINE.read_text(encoding="utf-8")), self.before)
        self.assertEqual(
            json.loads((self.ws / "state/backups/routines.program-last.json").read_text(encoding="utf-8")),
            self.before,
        )
        seal = json.loads((self.ws / "state/routine-seal.json").read_text(encoding="utf-8"))
        self.assertEqual(seal["digest"], rtc.file_digest(rtc.ROUTINE))

    def test_validation_error_compensates(self):
        rc, _ = self.attempt(rtc.Validation("synthetic validation"))
        self.assertEqual(rc, 3)
        self.assertEqual(json.loads(rtc.ROUTINE.read_text(encoding="utf-8")), self.before)

    def test_conflict_control_retains_exit_two(self):
        rc, _ = self.attempt(rtc.Conflict("synthetic conflict"))
        self.assertEqual(rc, 2)
        self.assertEqual(json.loads(rtc.ROUTINE.read_text(encoding="utf-8")), self.before)

    def test_failed_compensation_reports_partial_application(self):
        rc, err = self.attempt(OSError("synthetic disk full"), OSError("synthetic rollback error"))
        self.assertEqual(rc, 3)
        self.assertIn("部分生效", err)
        self.assertNotIn("本次修改未生效", err)
        self.assertEqual(json.loads(rtc.ROUTINE.read_text(encoding="utf-8")), self.after)

    def test_concurrent_routine_edit_is_preserved(self):
        rc, err = self.attempt(OSError("synthetic disk full"), concurrent=True)
        self.assertEqual(rc, 3)
        self.assertIn("部分生效", err)
        self.assertEqual(
            json.loads(rtc.ROUTINE.read_text(encoding="utf-8"))["alarmWindows"][0]["label"], "Concurrent edit"
        )

    def test_error_after_ledger_publication_keeps_committed_pair(self):
        rc, err = self.attempt(OSError("synthetic post-write error"), committed=True)
        self.assertEqual(rc, 3)
        self.assertIn("已写入", err)
        self.assertNotIn("已回滚", err)
        self.assertEqual(json.loads(rtc.ROUTINE.read_text(encoding="utf-8")), self.after)

    def test_real_lock_exit_error_preserves_committed_pair(self):
        original = rtc._exclusive_file_lock

        @contextlib.contextmanager
        def cleanup_error(path):
            with original(path):
                yield
                if path == rtc.STATE:
                    raise OSError("synthetic lock cleanup failure")

        err = io.StringIO()
        with patch.object(rtc, "_exclusive_file_lock", cleanup_error), contextlib.redirect_stderr(err):
            rc = rtc._commit_routine_then_state(
                self.before,
                self.after,
                rtc.file_digest(rtc.ROUTINE),
                self.next_state,
                1,
                label="synthetic",
            )
        self.assertEqual(rc, 3)
        self.assertIn("已写入", err.getvalue())
        self.assertNotIn("已回滚", err.getvalue())
        self.assertEqual(json.loads(rtc.ROUTINE.read_text(encoding="utf-8")), self.after)
        self.assertEqual(json.loads(rtc.STATE.read_text(encoding="utf-8")), self.next_state)
