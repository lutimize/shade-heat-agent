"""Shade agent: goal -> observe -> plan -> act through tools -> verify -> report.

Two planners drive the same tools:
  * "rules"  : deterministic planner (no network, no key). Used by tests and the offline demo.
  * "claude" : Claude chooses the tool calls (Anthropic Messages API, manual tool loop).
Hard constraints are enforced inside the tools, so both planners produce plans that pass
`verify_plan`. Every tool result passes the privacy guard before Claude sees it.
"""
import json
import os

from .tools import Workspace

DEFAULT_GOAL = "Plan tomorrow's outdoor work at Site A so no crew works through the legal midday break or above our heat limits, while keeping the concrete pour on track."

EFFORT_ORDER = {"heavy": 0, "moderate": 1, "light": 2}


class Trace:
    def __init__(self):
        self.steps = []

    def add(self, phase, tool, args, result, note=""):
        self.steps.append({"n": len(self.steps) + 1, "phase": phase, "tool": tool, "args": args,
                           "note": note, "result": result})
        return result


def run_rules(ws: Workspace, goal=DEFAULT_GOAL):
    tr = Trace()
    day, nxt = ws.days
    tr.add("observe", "get_site_overview", {}, ws.get_site_overview(), "Read crews and tasks (identities stay local).")
    tr.add("observe", "get_heat_outlook", {"day": day}, ws.get_heat_outlook(day), "Hourly heat index in shade and in sun.")
    tr.add("observe", "check_legal_rules", {"day": day}, ws.check_legal_rules(day), "Which legal rules apply on this date.")
    base = tr.add("observe", "assess_current_plan", {}, ws.assess_current_plan(), "Score the plan as written.")

    order = sorted(ws.tasks.values(), key=lambda t: (t["priority"], EFFORT_ORDER[t["effort"]], -t["hours"]))
    for t in order:
        tid = t["id"]
        found = tr.add("plan", "find_slots", {"task_id": tid, "day": day}, ws.find_slots(tid, day),
                       f"{t['title']}: look for a whole block today.")
        if not found["options"] and t.get("splittable"):
            found = tr.add("plan", "find_slots", {"task_id": tid, "day": day, "allow_split": True},
                           ws.find_slots(tid, day, allow_split=True), "No whole block fits; try two shorter blocks.")
        if found["options"]:
            best = found["options"][0]
            tr.add("act", "schedule_task", {"task_id": tid, "segments": best["segments"]},
                   ws.schedule_task(tid, best["segments"]), f"Coolest feasible option near the preferred time ({best['segment']}).")
            continue
        if t.get("exemption"):
            tr.add("act", "request_hse_signoff",
                   {"task_id": tid, "kind": "limit_override", "reason": "No slot within the company heat limit fits this uninterruptible task."},
                   ws.request_hse_signoff(tid, "limit_override", "No slot within the company heat limit fits this uninterruptible task."),
                   "Cannot be split or made safe by timing alone: a human decides, crew is held on the least-hot slot.")
            continue
        later = tr.add("plan", "find_slots", {"task_id": tid, "day": nxt, "allow_split": True},
                       ws.find_slots(tid, nxt, allow_split=True), "Nothing safe today; check tomorrow.")
        if later["options"]:
            best = later["options"][0]
            tr.add("act", "schedule_task", {"task_id": tid, "segments": best["segments"]},
                   ws.schedule_task(tid, best["segments"], status="moved_to_next_day"), f"Move to {best['segment']}.")
        else:
            tr.add("act", "request_hse_signoff", {"task_id": tid, "kind": "limit_override", "reason": "No safe slot in the 2-day horizon."},
                   ws.request_hse_signoff(tid, "limit_override", "No safe slot in the 2-day horizon."), "Escalate.")

    notices = [tr.add("act", "draft_crew_notice", {"crew": c}, ws.draft_crew_notice(c), "Notice by crew code only.")
               for c in sorted({t["crew"] for t in ws.tasks.values()})]
    ver = tr.add("verify", "verify_plan", {}, ws.verify_plan(), "Re-check every block against every rule.")
    return _report(ws, goal, tr, base, notices, ver, planner="rules")


# ---------------- Claude planner ----------------

TOOL_SPECS = [
    {"name": "get_site_overview", "description": "Site, crews (codes and headcount only), company heat limits and today's task list.",
     "input_schema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "get_heat_outlook", "description": "Hourly heat index (shade and direct sun), risk bands and workable windows for each effort level, for one day (YYYY-MM-DD).",
     "input_schema": {"type": "object", "properties": {"day": {"type": "string"}}, "required": ["day"], "additionalProperties": False}},
    {"name": "check_legal_rules", "description": "Legal heat rules in force on a day: UAE midday break window, exemptions, employer duties.",
     "input_schema": {"type": "object", "properties": {"day": {"type": "string"}}, "required": ["day"], "additionalProperties": False}},
    {"name": "assess_current_plan", "description": "Score the site manager's plan as written (each task at its preferred start).",
     "input_schema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "find_slots", "description": "Feasible time blocks for a task on a day, coolest first. Segments are [start_slot, n_slots] in 30-minute slots across the 2-day horizon.",
     "input_schema": {"type": "object", "properties": {"task_id": {"type": "string"}, "day": {"type": "string"}, "allow_split": {"type": "boolean"}},
                      "required": ["task_id", "day"], "additionalProperties": False}},
    {"name": "schedule_task", "description": "Commit a task to one or more segments. Rejected with reasons if any rule is broken. Use status 'moved_to_next_day' when the block is on the second day.",
     "input_schema": {"type": "object", "properties": {"task_id": {"type": "string"},
                      "segments": {"type": "array", "items": {"type": "array", "items": {"type": "integer"}, "minItems": 2, "maxItems": 2}},
                      "status": {"type": "string", "enum": ["scheduled", "moved_to_next_day"]}},
                      "required": ["task_id", "segments"], "additionalProperties": False}},
    {"name": "request_hse_signoff", "description": "Ask the site HSE lead to decide on a task that no safe slot can hold. Holds the crew on the least-hot slot while pending.",
     "input_schema": {"type": "object", "properties": {"task_id": {"type": "string"}, "kind": {"type": "string", "enum": ["limit_override", "legal_exemption"]},
                      "reason": {"type": "string"}}, "required": ["task_id", "kind", "reason"], "additionalProperties": False}},
    {"name": "draft_crew_notice", "description": "Write the plain-language notice for one crew code from the committed plan.",
     "input_schema": {"type": "object", "properties": {"crew": {"type": "string"}}, "required": ["crew"], "additionalProperties": False}},
    {"name": "verify_plan", "description": "Re-check the whole plan against every rule. Call before finishing.",
     "input_schema": {"type": "object", "properties": {}, "additionalProperties": False}},
]

SYSTEM = """You are Shade, a heat-safety planning agent for outdoor construction crews in the UAE.
Goal: re-plan the next working day so no crew works through the legal midday break or above the company's heat limits, while keeping critical work on track.
Work only through the tools. Observe first (site, heat outlook, legal rules, current plan), then place every task: prefer the coolest feasible block near the preferred start; split a splittable task if no whole block fits; move it to the next day if today has nothing; ask HSE when a task cannot be made safe by timing (never pretend). Then draft a notice for every crew and call verify_plan. Finish with a short report for the site manager: what moved and why, what waits for HSE, and before/after worker-hours at risk.
You never see worker identities and must not ask for them."""


def run_claude(ws: Workspace, goal=DEFAULT_GOAL, model=None, max_turns=40):
    import anthropic

    client = anthropic.Anthropic()
    model = model or os.environ.get("SHADE_MODEL", "claude-opus-5-5")
    tr = Trace()
    base = ws.assess_current_plan()
    notices = []
    first = f"Planning day: {ws.days[0]} (horizon {ws.days[0]} to {ws.days[1]}).\nGoal from the site manager: {goal}"
    messages = [{"role": "user", "content": ws.guard.assert_clean(first, "llm:first")}]
    final_text = ""
    for _ in range(max_turns):
        resp = client.beta.messages.create(
            model=model, max_tokens=16000, system=SYSTEM, tools=TOOL_SPECS, messages=messages,
            output_config={"effort": "medium"},
            betas=["server-side-fallback-2026-07-01"], fallbacks="default",
        )
        if resp.stop_reason == "refusal":
            final_text = "The model declined this request."
            break
        messages.append({"role": "assistant", "content": resp.content})
        uses = [b for b in resp.content if b.type == "tool_use"]
        if resp.stop_reason != "tool_use" or not uses:
            final_text = "\n".join(b.text for b in resp.content if b.type == "text")
            break
        results = []
        for u in uses:
            args = dict(u.input)
            try:
                out = _dispatch(ws, u.name, args)
                if u.name == "draft_crew_notice":
                    notices.append(out)
                out = ws.guard.assert_clean(out, f"llm:{u.name}")
                results.append({"type": "tool_result", "tool_use_id": u.id, "content": json.dumps(out)})
            except Exception as e:  # tool errors go back to the model as errors
                out = {"error": str(e)}
                results.append({"type": "tool_result", "tool_use_id": u.id, "content": json.dumps(out), "is_error": True})
            tr.add(_phase(u.name), u.name, args, out)
        messages.append({"role": "user", "content": results})
    ver = ws.verify_plan()
    tr.add("verify", "verify_plan (harness)", {}, ver, "Harness re-check after the model finished.")
    rep = _report(ws, goal, tr, base, notices, ver, planner=f"claude:{model}")
    rep["model_summary"] = final_text
    return rep


def _dispatch(ws, name, a):
    if name == "get_site_overview":
        return ws.get_site_overview()
    if name == "get_heat_outlook":
        return ws.get_heat_outlook(a["day"])
    if name == "check_legal_rules":
        return ws.check_legal_rules(a["day"])
    if name == "assess_current_plan":
        return ws.assess_current_plan()
    if name == "find_slots":
        return ws.find_slots(a["task_id"], a["day"], bool(a.get("allow_split")))
    if name == "schedule_task":
        return ws.schedule_task(a["task_id"], a["segments"], a.get("status", "scheduled"))
    if name == "request_hse_signoff":
        return ws.request_hse_signoff(a["task_id"], a["kind"], a["reason"])
    if name == "draft_crew_notice":
        return ws.draft_crew_notice(a["crew"])
    if name == "verify_plan":
        return ws.verify_plan()
    raise ValueError(f"unknown tool {name}")


def _phase(name):
    return {"get_site_overview": "observe", "get_heat_outlook": "observe", "check_legal_rules": "observe",
            "assess_current_plan": "observe", "find_slots": "plan", "verify_plan": "verify"}.get(name, "act")


def _report(ws, goal, tr, base, notices, ver, planner):
    after = ws.plan_metrics()
    return {
        "planner": planner, "goal": goal, "site": ws.site["name"], "day": ws.days[0],
        "before": {k: base[k] for k in ("worker_hours_in_midday_break", "worker_hours_over_company_limit")},
        "after": after, "baseline_tasks": base["tasks"], "plan": ws.plan_table(),
        "hse_requests": list(ws.signoffs.values()), "notices": notices, "verification": ver,
        "outlook": ws.get_heat_outlook(ws.days[0]), "slots": ws.slots, "limits": ws.limits,
        "legal": ws.check_legal_rules(ws.days[0]),
        "privacy": {"outbound_checks": ws.guard.checks, "blocked": ws.guard.blocked,
                    "identities_sent": 0, "note": "Planner and notices use crew codes only; the roster never leaves this machine."},
        "trace": tr.steps,
    }
