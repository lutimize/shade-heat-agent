import json
import os
import sys
import types
import unittest
from types import SimpleNamespace as NS

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from shade import heat, policy  # noqa: E402
from shade.agent import run_claude, run_rules  # noqa: E402
from shade.privacy import PrivacyGuard, PrivacyViolation  # noqa: E402
from shade.tools import Workspace  # noqa: E402
from shade.weather import load_fixture  # noqa: E402

DAY = "2026-08-12"


def site():
    with open(os.path.join(ROOT, "data", "site_demo.json"), encoding="utf-8") as f:
        return json.load(f)


def ws(day=DAY, s=None):
    return Workspace(s or site(), load_fixture(), day)


class HeatIndex(unittest.TestCase):
    def test_nws_published_examples(self):
        # weather.gov/ama/heatindex: 100F/55% -> 124F, 100F/15% -> 96F
        self.assertAlmostEqual(heat.heat_index_f(100, 55), 124, delta=1)
        self.assertAlmostEqual(heat.heat_index_f(100, 15), 96, delta=1)

    def test_bands(self):
        self.assertEqual(heat.band(79.9)[0], "lower")
        self.assertEqual(heat.band(80)[0], "caution")
        self.assertEqual(heat.band(103)[0], "danger")
        self.assertEqual(heat.band(125)[0], "extreme_danger")

    def test_sun_addon_capped_at_15f(self):
        self.assertEqual(heat.sun_adjust_f(0), 0)
        self.assertEqual(heat.sun_adjust_f(5000), 15)


class LegalRules(unittest.TestCase):
    def test_midday_break_season(self):
        self.assertEqual(policy.ban_window("2026-08-12"), (750, 900))
        self.assertIsNone(policy.ban_window("2026-10-01"))
        self.assertIsNone(policy.ban_window("2026-06-14"))

    def test_sun_task_in_ban_is_rejected(self):
        w = ws()
        start = w._slot_of(DAY, "12:00")
        r = w.schedule_task("T3", [[start, 6]])
        self.assertFalse(r["ok"])
        self.assertIn("legal_midday_break", {i["rule"] for i in r["rejected_by_rules"]})

    def test_indoor_task_not_covered_by_ban(self):
        w = ws()
        rules = {i["rule"] for i in w.issues("T4", (w._slot_of(DAY, "12:30"), 2))}
        self.assertNotIn("legal_midday_break", rules)

    def test_exemption_needs_signoff(self):
        s = site()
        w = ws(s=s)
        seg = (w._slot_of(DAY, "13:00"), 2)
        self.assertIn("legal_midday_break", {i["rule"] for i in w.issues("T1", seg)})
        s["hse_signoffs_granted"] = [{"task": "T1", "kind": "legal_exemption"}]
        w2 = ws(s=s)
        self.assertNotIn("legal_midday_break", {i["rule"] for i in w2.issues("T1", seg)})


class Planner(unittest.TestCase):
    def test_rules_planner_makes_a_clean_plan(self):
        r = run_rules(ws())
        self.assertTrue(r["verification"]["ok"], r["verification"])
        self.assertGreater(r["before"]["worker_hours_in_midday_break"], 0)
        self.assertEqual(r["after"]["worker_hours_in_midday_break"], 0)
        # every hour still over a limit is one a human is deciding on
        self.assertEqual(r["after"]["worker_hours_over_company_limit"], r["after"]["worker_hours_over_limit_pending_hse"])
        statuses = {p["task"]: p["status"] for p in r["plan"]}
        self.assertEqual(statuses["T1"], "pending_hse")
        self.assertEqual(len(r["hse_requests"]), 1)

    def test_deterministic(self):
        a, b = run_rules(ws()), run_rules(ws())
        self.assertEqual(a["plan"], b["plan"])

    def test_crews_never_double_booked(self):
        w = ws()
        run_rules(w)
        for tid, p in w.plan.items():
            for seg in p["segments"]:
                self.assertNotIn("crew_busy", {i["rule"] for i in w.issues(tid, tuple(seg), ignore_limit=True)})


class Privacy(unittest.TestCase):
    def test_guard_blocks_identities(self):
        g = PrivacyGuard(site()["roster"])
        with self.assertRaises(PrivacyViolation):
            g.assert_clean({"note": "call Ravi Kumar"}, "t")
        with self.assertRaises(PrivacyViolation):
            g.assert_clean("ID 784-1990-0000001-1", "t")
        with self.assertRaises(PrivacyViolation):
            g.assert_clean("ring +971 50 000 0101", "t")
        g.assert_clean("2026-08-12 05:00-10:00 crew C1", "t")  # dates are not phone numbers

    def test_report_and_notices_carry_no_identities(self):
        s = site()
        r = run_rules(ws(s=s))
        blob = json.dumps(r, ensure_ascii=False)
        for w in s["roster"]:
            self.assertNotIn(w["name"], blob)
            self.assertNotIn(w["phone"], blob)
            self.assertNotIn(w["id_number"], blob)


class FakeAnthropic:
    """Scripted stand-in for anthropic.Anthropic: records every request it receives."""
    script = []
    sent = []

    def __init__(self, *a, **k):
        self.beta = NS(messages=NS(create=self._create))

    def _create(self, **kw):
        FakeAnthropic.sent.append(json.dumps(kw, default=str))
        return FakeAnthropic.script.pop(0)


def tool_use(i, name, inp):
    return NS(type="tool_use", id=f"tu{i}", name=name, input=inp)


class ClaudeLoop(unittest.TestCase):
    def setUp(self):
        self.mod = types.ModuleType("anthropic")
        self.mod.Anthropic = FakeAnthropic
        sys.modules["anthropic"] = self.mod
        FakeAnthropic.sent = []

    def tearDown(self):
        sys.modules.pop("anthropic", None)

    def test_model_cannot_commit_unsafe_slot_and_never_sees_identities(self):
        w = ws()
        noon = w._slot_of(DAY, "12:00")
        FakeAnthropic.script = [
            NS(stop_reason="tool_use", content=[tool_use(1, "get_site_overview", {})]),
            NS(stop_reason="tool_use", content=[tool_use(2, "schedule_task", {"task_id": "T3", "segments": [[noon, 6]]})]),
            NS(stop_reason="end_turn", content=[NS(type="text", text="done")]),
        ]
        r = run_claude(w, model="test-model")
        self.assertNotIn("T3", w.plan)
        rejected = [s for s in r["trace"] if s["tool"] == "schedule_task"][0]["result"]
        self.assertFalse(rejected["ok"])
        everything_sent = "\n".join(FakeAnthropic.sent)
        for p in site()["roster"]:
            self.assertNotIn(p["name"], everything_sent)
            self.assertNotIn(p["id_number"], everything_sent)
        self.assertFalse(r["verification"]["ok"])  # unplanned tasks are reported, not hidden

class ServerTests(unittest.TestCase):
    def test_recorded_claude_run_is_served_with_the_weather_grid(self):
        import threading
        import urllib.request
        from http.server import ThreadingHTTPServer
        from shade.server import Handler
        srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            base = f"http://127.0.0.1:{srv.server_address[1]}"
            st = json.load(urllib.request.urlopen(base + "/api/status"))
            self.assertTrue(st["recorded_claude"])
            rep = json.load(urllib.request.urlopen(base + "/api/recorded"))
            self.assertTrue(rep["planner"].startswith("claude"))
            self.assertTrue(rep["slots"] and rep["trace"])
            self.assertEqual(rep["privacy"]["identities_sent"], 0)
        finally:
            srv.shutdown()



if __name__ == "__main__":
    unittest.main()
