from test_rtc import RtcCase, base_routine, rtc


class TestContextNoWrites(RtcCase):
    def test_corrupt_routine_with_backup_stays_unchanged(self):
        self.write_routine(base_routine())
        rtc.set_workspace(self.ws)
        rtc.seal_routine()
        path = self.ws / "rules/routines.json"
        path.write_bytes(b"{broken")
        before = {str(p.relative_to(self.ws)): p.read_bytes() for p in self.ws.rglob("*") if p.is_file()}
        rc, out, err = self.cli("status", "--context", now="2026-12-05T09:00:00+08:00")
        self.assertEqual(rc, 0, err)
        self.assertIn("2026-12-05T09:00:00+08:00", out)
        self.assertIn("[RTC 告警]", out)
        after = {str(p.relative_to(self.ws)): p.read_bytes() for p in self.ws.rglob("*") if p.is_file()}
        self.assertEqual(before, after)

