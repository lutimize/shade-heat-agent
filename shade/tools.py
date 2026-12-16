"""Shade's tools. Both planners (rule-based and LLM) act only through these.

Hard rules live here, not in a prompt: `schedule_task` refuses any segment that breaks the
legal midday break, the company heat limits, site hours or crew availability, unless the
matching sign-off exists. A model can propose; it cannot write an unsafe plan.
"""
from datetime import date, timedelta

from . import heat, policy
from .privacy import PrivacyGuard, public_crews

SLOT_MIN = 30


def _fmt(minute_of_horizon):
    day = minute_of_horizon // 1440
    m = minute_of_horizon % 1440
    return day, f"{m // 60:02d}:{m % 60:02d}"


class Workspace:
    def __init__(self, site, weather_payload, day, legal_pack=policy.LEGAL_PACK):
        self.site = site
        self.day0 = date.fromisoformat(day)
        self.days = [self.day0.isoformat(), (self.day0 + timedelta(days=1)).isoformat()]
        self.legal = legal_pack
        self.guard = PrivacyGuard(site["roster"])
        self.tasks = {t["id"]: dict(t) for t in site["tasks"]}
        self.crew_size = {c["crew"]: c["headcount"] for c in public_crews(site)}
        self.limits = site["company_policy"]["max_effective_heat_index_f"]
        self.site_open = policy.hm_to_min(site["permitted_hours"][0])
        self.site_close = policy.hm_to_min(site["permitted_hours"][1])
        self.plan = {}       # task_id -> {"status", "day", "segments": [(slot, n)]}
        self.signoffs = {}   # task_id -> {"kind", "reason", "status", "proposal"}
        self.signoffs_granted = {(s["task"], s["kind"]) for s in site.get("hse_signoffs_granted", [])}
        self._build_slots(weather_payload)

    # ---------- weather -> 30-minute slots ----------
    def _build_slots(self, payload):
        rows = {r["time"]: r for r in _rows(payload)}
        self.slots = []
        for di, d in enumerate(self.days):
            for k in range(1440 // SLOT_MIN):
                m = k * SLOT_MIN
                h = m // 60
                cur = rows.get(f"{d}T{h:02d}:00")
                nxt_key = f"{d}T{h + 1:02d}:00" if h < 23 else f"{(date.fromisoformat(d) + timedelta(days=1)).isoformat()}T00:00"
                nxt = rows.get(nxt_key, cur)
                if cur is None:
                    raise ValueError(f"weather missing for {d} {h:02d}:00")
                hi = heat.heat_index_f(heat.c_to_f(cur["temp_c"]), cur["rh"])
                sun = heat.sun_adjust_f(nxt["sw_prev_hour"])
                self.slots.append({
                    "i": di * 48 + k, "day": d, "start": f"{h:02d}:{m % 60:02d}", "minute": m,
                    "temp_c": cur["temp_c"], "rh": cur["rh"],
                    "hi_shade_f": round(hi, 1), "sun_add_f": round(sun, 1),
                })

    def eff_hi(self, slot, exposure):
        s = self.slots[slot]
        return s["hi_shade_f"] + (s["sun_add_f"] if exposure == "sun" else 0.0)

    def slot_label(self, slot):
        s = self.slots[slot]
        return f"{s['day']} {s['start']}"

    def seg_label(self, seg):
        start, n = seg
        end_min = self.slots[start]["minute"] + n * SLOT_MIN
        return f"{self.slots[start]['day']} {self.slots[start]['start']}-{end_min // 60:02d}:{end_min % 60:02d}"

    # ---------- rule checks ----------
    def issues(self, task_id, seg, ignore_crew_for=None, ignore_limit=False):
        t = self.tasks[task_id]
        start, n = seg
        out = []
        if n <= 0 or start < 0 or start + n > len(self.slots):
            return [{"rule": "range", "detail": "segment outside the planning horizon"}]
        day = self.slots[start]["day"]
        if any(self.slots[s]["day"] != day for s in range(start, start + n)):
            return [{"rule": "range", "detail": "segment crosses midnight"}]
        m0 = self.slots[start]["minute"]
        m1 = m0 + n * SLOT_MIN
        if m0 < self.site_open or m1 > self.site_close:
            out.append({"rule": "site_hours", "detail": f"site permit allows {self.site['permitted_hours'][0]}-{self.site['permitted_hours'][1]}"})
        ban = policy.ban_window(day, self.legal)
        if ban and t["exposure"] in self.legal["applies_to_exposure"] and m0 < ban[1] and m1 > ban[0]:
            if not (t.get("exemption") and (task_id, "legal_exemption") in self.signoffs_granted):
                out.append({"rule": "legal_midday_break", "detail": f"direct-sun work banned {self.legal['ban_start']}-{self.legal['ban_end']} ({self.legal['id']})"})
        limit = self.limits[t["effort"]]
        peak = max(self.eff_hi(s, t["exposure"]) for s in range(start, start + n))
        if peak > limit and not ignore_limit and (task_id, "limit_override") not in self.signoffs_granted:
            over = [self.slot_label(s) for s in range(start, start + n) if self.eff_hi(s, t["exposure"]) > limit]
            out.append({"rule": "company_heat_limit", "detail": f"peak effective heat index {peak:.0f}F > {limit}F limit for {t['effort']} work", "slots_over": over})
        for other, p in self.plan.items():
            if other in (task_id, ignore_crew_for) or self.tasks[other]["crew"] != t["crew"]:
                continue
            for s2, n2 in p["segments"]:
                if start < s2 + n2 and s2 < start + n:
                    out.append({"rule": "crew_busy", "detail": f"crew {t['crew']} is on {other} {self.seg_label((s2, n2))}"})
        return out

    def seg_metrics(self, task_id, seg):
        t = self.tasks[task_id]
        vals = [self.eff_hi(s, t["exposure"]) for s in range(seg[0], seg[0] + seg[1])]
        pk = max(vals)
        return {"segment": self.seg_label(seg), "peak_effective_hi_f": round(pk, 1),
                "peak_effective_hi_c": round(heat.f_to_c(pk), 1), "band_at_peak": heat.band(pk)[1],
                "mean_effective_hi_f": round(sum(vals) / len(vals), 1)}

    # ---------- tools ----------
    def get_site_overview(self):
        s = self.site
        return {
            "site": s["name"], "planning_day": self.days[0], "horizon": self.days,
            "permitted_hours": s["permitted_hours"],
            "crews": public_crews(s),
            "company_limits_effective_heat_index_f": self.limits,
            "tasks": [{k: t[k] for k in ("id", "title", "crew", "effort", "exposure", "hours", "preferred_start", "splittable", "priority")}
                      | ({"exemption_claimed": t["exemption"]} if t.get("exemption") else {})
                      for t in self.tasks.values()],
        }

    def get_heat_outlook(self, day):
        rows = []
        for s in self.slots:
            if s["day"] != day or s["minute"] % 60:
                continue
            shade = s["hi_shade_f"]
            sun = shade + s["sun_add_f"]
            rows.append({"hour": s["start"], "temp_c": s["temp_c"], "rh": s["rh"],
                         "hi_shade_f": round(shade), "hi_sun_f": round(sun),
                         "band_shade": heat.band(shade)[1], "band_sun": heat.band(sun)[1]})
        windows = {}
        for effort, lim in self.limits.items():
            for exp in ("sun", "shade"):
                ok = [s for s in self.slots if s["day"] == day and self.site_open <= s["minute"] < self.site_close
                      and self.eff_hi(s["i"], exp) <= lim]
                windows[f"{effort}/{exp}"] = _ranges(ok)
        return {"day": day, "hourly": rows, "workable_windows": windows,
                "method": "NWS heat index (Rothfusz) + solar add-on up to +15F (NWS: direct sun can raise HI by up to 15F)"}

    def check_legal_rules(self, day):
        ban = policy.ban_window(day, self.legal)
        return {"day": day, "pack": self.legal["id"], "source": self.legal["source"],
                "midday_break_in_force": bool(ban),
                "ban": f"{self.legal['ban_start']}-{self.legal['ban_end']} for direct-sun / open-area work" if ban else None,
                "exemptions": self.legal["exemptions"], "employer_duties": self.legal["employer_duties"]}

    def assess_current_plan(self):
        """Score the plan the site manager wrote (every task at its preferred start)."""
        rows, ban_wh, over_wh = [], 0.0, 0.0
        for tid, t in self.tasks.items():
            seg = (self._slot_of(self.days[0], t["preferred_start"]), int(t["hours"] * 2))
            iss = self.issues(tid, seg, ignore_crew_for=None)
            crew = self.crew_size[t["crew"]]
            lim = self.limits[t["effort"]]
            n_over = sum(1 for s in range(seg[0], seg[0] + seg[1]) if self.eff_hi(s, t["exposure"]) > lim)
            ban = policy.ban_window(self.days[0], self.legal)
            n_ban = 0
            if ban and t["exposure"] == "sun":
                n_ban = sum(1 for s in range(seg[0], seg[0] + seg[1]) if ban[0] <= self.slots[s]["minute"] < ban[1])
            ban_wh += n_ban * 0.5 * crew
            over_wh += n_over * 0.5 * crew
            rows.append({"task": tid, "as_written": self.seg_label(seg), **self.seg_metrics(tid, seg),
                         "issues": sorted({i["rule"] for i in iss if i["rule"] != "crew_busy"})})
        return {"tasks": rows, "worker_hours_in_midday_break": ban_wh, "worker_hours_over_company_limit": over_wh}

    def find_slots(self, task_id, day, allow_split=False, top=3):
        t = self.tasks[task_id]
        n = int(t["hours"] * 2)
        pref = self._slot_of(day, t["preferred_start"])
        cands = []
        for s in self._day_slots(day):
            if not self.issues(task_id, (s, n)):
                m = self.seg_metrics(task_id, (s, n))
                score = m["mean_effective_hi_f"] + abs(s - pref) * 0.5
                cands.append({"segments": [[s, n]], "score": round(score, 1), **m})
        if not cands and allow_split and t.get("splittable"):
            for a in range(2, n - 1):  # each part >= 1 hour
                b = n - a
                firsts = [s for s in self._day_slots(day) if not self.issues(task_id, (s, a))]
                for s1 in firsts:
                    for s2 in self._day_slots(day):
                        if s2 < s1 + a + 2 or self.issues(task_id, (s2, b)):
                            continue
                        m1, m2 = self.seg_metrics(task_id, (s1, a)), self.seg_metrics(task_id, (s2, b))
                        score = (m1["mean_effective_hi_f"] * a + m2["mean_effective_hi_f"] * b) / n + 2.0
                        cands.append({"segments": [[s1, a], [s2, b]], "score": round(score, 1),
                                      "segment": f"{m1['segment']} + {m2['segment']}",
                                      "peak_effective_hi_f": max(m1["peak_effective_hi_f"], m2["peak_effective_hi_f"])})
        cands.sort(key=lambda c: c["score"])
        return {"task": task_id, "day": day, "split_considered": bool(allow_split and t.get("splittable")),
                "options": cands[:top], "found": len(cands)}

    def closest_option(self, task_id, day):
        """Best contiguous slot if the company heat limit were waived (for an HSE request)."""
        t = self.tasks[task_id]
        n = int(t["hours"] * 2)
        best = None
        for s in self._day_slots(day):
            if self.issues(task_id, (s, n), ignore_limit=True):
                continue
            m = self.seg_metrics(task_id, (s, n))
            if best is None or m["peak_effective_hi_f"] < best[1]["peak_effective_hi_f"]:
                best = ([[s, n]], m)
        if best is None:
            return None
        lim = self.limits[t["effort"]]
        return {"segments": best[0], **best[1], "limit_f": lim,
                "exceeds_limit_by_f": round(best[1]["peak_effective_hi_f"] - lim, 1)}

    def schedule_task(self, task_id, segments, status="scheduled"):
        if task_id not in self.tasks:
            return {"ok": False, "error": f"unknown task {task_id}"}
        segs = [tuple(map(int, s)) for s in segments]
        total = sum(n for _, n in segs)
        need = int(self.tasks[task_id]["hours"] * 2)
        if total != need:
            return {"ok": False, "error": f"segments cover {total / 2}h, task needs {need / 2}h"}
        if len(segs) > 1 and not self.tasks[task_id].get("splittable"):
            return {"ok": False, "error": "task is not splittable"}
        problems = []
        for seg in segs:
            problems += self.issues(task_id, seg, ignore_limit=(status == "pending_hse"))
        if problems:
            return {"ok": False, "rejected_by_rules": problems}
        self.plan[task_id] = {"status": status, "day": self.slots[segs[0][0]]["day"], "segments": segs}
        return {"ok": True, "task": task_id, "status": status, "when": [self.seg_label(s) for s in segs]}

    def request_hse_signoff(self, task_id, kind, reason):
        t = self.tasks[task_id]
        prop = self.closest_option(task_id, self.days[0]) or self.closest_option(task_id, self.days[1])
        req = {"task": task_id, "title": t["title"], "crew": t["crew"], "kind": kind, "reason": reason,
               "exemption_claimed": self.legal["exemptions"].get(t.get("exemption", ""), None),
               "proposal": prop, "status": "pending",
               "controls_if_approved": self.site["company_policy"]["controls_by_band"]["Danger"]
                                       + self.legal["employer_duties"]}
        self.guard.assert_clean(req, "hse_request")
        self.signoffs[task_id] = req
        if prop:  # hold the crew on the proposed slot while HSE decides
            self.schedule_task(task_id, prop["segments"], status="pending_hse")
        return req

    def draft_crew_notice(self, crew):
        items = []
        for tid, p in sorted(self.plan.items(), key=lambda kv: kv[1]["segments"][0][0]):
            t = self.tasks[tid]
            if t["crew"] != crew:
                continue
            for seg in p["segments"]:
                m = self.seg_metrics(tid, tuple(seg))
                items.append({"task": t["title"], "when": m["segment"], "status": p["status"],
                              "heat_band_at_peak": m["band_at_peak"],
                              "controls": self.site["company_policy"]["controls_by_band"].get(m["band_at_peak"], [])})
        lines = [f"Crew {crew}: work plan from Shade"]
        for it in items:
            flag = " (waiting for HSE approval)" if it["status"] == "pending_hse" else ""
            lines.append(f"- {it['when']}: {it['task']}{flag}. Heat band: {it['heat_band_at_peak']}.")
            for c in it["controls"]:
                lines.append(f"    * {c}")
        lines.append("Rest areas: shade, fans, drinking water and salts are provided on site. Report dizziness, cramps or confusion to your supervisor at once.")
        notice = {"crew": crew, "text": "\n".join(lines), "items": items}
        self.guard.assert_clean(notice, f"notice:{crew}")
        return notice

    def verify_plan(self):
        problems = []
        for tid, p in self.plan.items():
            for seg in p["segments"]:
                for i in self.issues(tid, tuple(seg), ignore_limit=(p["status"] == "pending_hse")):
                    problems.append({"task": tid, **i})
        unplanned = [tid for tid in self.tasks if tid not in self.plan]
        return {"ok": not problems and not unplanned, "violations": problems, "unplanned": unplanned}

    def plan_metrics(self):
        ban_wh = over_wh = 0.0
        for tid, p in self.plan.items():
            t = self.tasks[tid]
            crew = self.crew_size[t["crew"]]
            lim = self.limits[t["effort"]]
            for s0, n in p["segments"]:
                ban = policy.ban_window(self.slots[s0]["day"], self.legal)
                for s in range(s0, s0 + n):
                    if self.eff_hi(s, t["exposure"]) > lim:
                        over_wh += 0.5 * crew
                    if ban and t["exposure"] == "sun" and ban[0] <= self.slots[s]["minute"] < ban[1]:
                        ban_wh += 0.5 * crew
        return {"worker_hours_in_midday_break": ban_wh, "worker_hours_over_company_limit": over_wh,
                "worker_hours_over_limit_pending_hse": sum(
                    0.5 * self.crew_size[self.tasks[tid]["crew"]]
                    for tid, p in self.plan.items() if p["status"] == "pending_hse"
                    for s0, n in p["segments"] for s in range(s0, s0 + n)
                    if self.eff_hi(s, self.tasks[tid]["exposure"]) > self.limits[self.tasks[tid]["effort"]])}

    def plan_table(self):
        rows = []
        for tid, t in self.tasks.items():
            p = self.plan.get(tid)
            rows.append({"task": tid, "title": t["title"], "crew": t["crew"], "effort": t["effort"],
                         "exposure": t["exposure"], "status": p["status"] if p else "unplanned",
                         "segments": [[int(a), int(b)] for a, b in p["segments"]] if p else [],
                         "when": [self.seg_label(s) for s in p["segments"]] if p else []})
        return rows

    # ---------- helpers ----------
    def _slot_of(self, day, hm):
        di = self.days.index(day)
        return di * 48 + policy.hm_to_min(hm) // SLOT_MIN

    def _day_slots(self, day):
        di = self.days.index(day)
        return range(di * 48, di * 48 + 48)


def _rows(payload):
    from .weather import hourly_rows
    return hourly_rows(payload)


def _ranges(slots):
    out, run = [], []
    for s in slots:
        if run and s["i"] != run[-1]["i"] + 1:
            out.append(run)
            run = []
        run.append(s)
    if run:
        out.append(run)
    res = []
    for r in out:
        end = r[-1]["minute"] + SLOT_MIN
        res.append(f"{r[0]['start']}-{end // 60:02d}:{end % 60:02d}")
    return res
