"""Command-line demo: run the agent once and write the plan, notices and trace to out/.

    python run_demo.py                 # rule planner, recorded Dubai weather for 12-13 Aug 2026
    python run_demo.py --claude        # Claude plans through the same tools (needs ANTHROPIC_API_KEY)
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from shade.agent import run_claude, run_rules  # noqa: E402
from shade.tools import Workspace  # noqa: E402
from shade.weather import load_fixture  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--claude", action="store_true")
    ap.add_argument("--day", default="2026-08-12")
    ap.add_argument("--out", default=os.path.join(HERE, "out"))
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    with open(os.path.join(HERE, "data", "site_demo.json"), encoding="utf-8") as f:
        site = json.load(f)
    ws = Workspace(site, load_fixture(), a.day)
    rep = run_claude(ws) if a.claude else run_rules(ws)
    os.makedirs(a.out, exist_ok=True)
    tag = "claude" if a.claude else "rules"
    slim = {k: v for k, v in rep.items() if k != "slots"}
    with open(os.path.join(a.out, f"report_{tag}.json"), "w", encoding="utf-8") as f:
        json.dump(slim, f, indent=2, ensure_ascii=False)
    with open(os.path.join(a.out, f"notices_{tag}.txt"), "w", encoding="utf-8") as f:
        f.write("\n\n".join(n["text"] for n in rep["notices"]) + "\n")
    print(f"planner: {rep['planner']}")
    print(f"before: {rep['before']}")
    print(f"after:  {rep['after']}")
    for p in rep["plan"]:
        print(f"  {p['task']} {p['status']:<18} {', '.join(p['when'])}  {p['title']}")
    print(f"verified: {rep['verification']['ok']}  steps: {len(rep['trace'])}  privacy checks: {rep['privacy']['outbound_checks']}")
    if rep.get("model_summary"):
        print("\nmodel summary:\n" + rep["model_summary"])


if __name__ == "__main__":
    main()
