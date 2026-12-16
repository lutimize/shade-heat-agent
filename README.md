# Shade

**A heat-safety planning agent for outdoor crews.** Give it tomorrow's work plan and one goal. It reads the hourly heat forecast and the legal rules for that date, re-plans every task into the coolest block it can safely take, asks the HSE lead when timing alone cannot make a task safe, writes a notice for each crew, and checks the whole plan against every rule before anyone sees it.

Built for the Create AI Agents Championship (Dubai Chamber of Digital Economy), category Best Societal AI Agent.

**Try it (no install):** https://shade-heat-agent.vercel.app . "Run agent" runs the rule planner live on the demo site. "Replay recorded Claude run" shows one real run of the Claude planner (claude-opus-5-5, 2026-11-29), replayed from its log: the public demo does not call the model live.

## Why

In the UAE, work under direct sun is banned from 12:30 to 15:00 between 15 June and 15 September (MoHRE, 2026: the policy's 22nd year). The break protects the hottest hours by the clock, but the heat does not follow the clock. On 12 August 2026 at Dubai Marina the heat index in the shade was about 52.5 °C (127 °F) at 13:00 and 52.9 °C (127 °F) at 16:00, after the break had ended (NWS heat index on Open-Meteo hourly records). Shade plans by the heat itself, inside the legal rules.

## What it does

| Step | Tool | What happens |
|---|---|---|
| Observe | `get_site_overview`, `get_heat_outlook`, `check_legal_rules`, `assess_current_plan` | Crews (codes and headcounts only), tasks, 30-minute heat index in shade and in sun, legal rules in force, and a score for the plan as written |
| Plan | `find_slots` | Coolest feasible blocks for a task, whole or split, today or tomorrow |
| Act | `schedule_task`, `request_hse_signoff`, `draft_crew_notice` | Commit blocks (rejected with reasons if any rule breaks), escalate hard cases to a person, write crew notices |
| Verify | `verify_plan` | Re-check every block against every rule |

Two planners drive the same tools:

- **rules**: a deterministic planner. No network, no key. Used by the tests and the offline demo.
- **claude**: Claude (Anthropic Messages API, manual tool loop) chooses the tool calls and writes the report for the site manager.

Hard constraints live inside the tools, so a model can propose but cannot commit an unsafe plan.

## Rules and data

- **Heat index:** NWS Rothfusz regression with the NWS adjustments ([equation](https://www.wpc.ncep.noaa.gov/html/heatindex_equation.shtml)); risk bands from the [NWS table](https://www.weather.gov/ama/heatindex) (Caution 80-90 °F, Extreme Caution 90-103 °F, Danger 103-124 °F, Extreme Danger 125 °F or higher).
- **Sun:** NWS notes that direct sunlight can raise the heat index by up to 15 °F. Shade scales that bound with measured solar radiation (0 W/m² adds 0 °F, 900 W/m² or more adds 15 °F). This scaling is a planning assumption of the prototype.
- **Legal pack:** UAE Occupational Heat Stress Prevention Policy 2026, as announced by MoHRE ([WAM, 8 June 2026](https://www.wam.ae/en/article/c0memda-mohre-announces-return-occupational-heat-stress)): dates, the 12:30-15:00 window, exemption types and employer duties. It is data with a source link, so next season is a data update. Not legal advice.
- **Company limits:** effective heat index limits per effort level and the controls per band are set by each company's HSE lead. The values in `data/site_demo.json` are examples.
- **Weather:** [Open-Meteo](https://open-meteo.com/) forecast or archive API. The demo uses a recorded file for Dubai Marina, 12-13 August 2026 (`data/weather_dubai_marina_2026-08-12_13.json`).
- **Demo site:** Site A, its crews, tasks and roster are fictional. The names, phone numbers and ID numbers in the roster are invented and only show that Shade never sends them anywhere.

## Privacy

The planner, Claude included, sees crew codes and headcounts only. Every payload that leaves the process (each model request, each notice, each HSE request) passes `PrivacyGuard.assert_clean`, which blocks roster values and anything shaped like a phone number, an Emirates ID number or an e-mail address. Notices are addressed by crew code; the site maps codes to people on its own device.

## Run it

Python 3.10+; the rule planner uses the standard library only.

```bash
python run_demo.py                 # rule planner, writes out/report_rules.json and out/notices_rules.txt
python -m unittest discover -s tests -v
python -m shade.server             # web UI on http://127.0.0.1:8765  (add ?run=rules to auto-run)
```

The public demo runs the same handler on Vercel (`api/index.py`, `vercel.json`). Locally:

```bash
SHADE_HOST=0.0.0.0 python -m shade.server   # listen on all interfaces (default 127.0.0.1)
```

Claude planner (optional):

```bash
pip install -r requirements.txt
set ANTHROPIC_API_KEY=...          # or export on macOS/Linux
python run_demo.py --claude        # model: claude-opus-5-5 (override with SHADE_MODEL)
```

## Results on the demo day (rule planner)

| | As written | Shade |
|---|---|---|
| Worker-hours inside the legal midday break | 25.5 | 0 |
| Worker-hours above the company heat limit | 74 | 12 (all on the concrete pour, waiting for an HSE decision) |

A live Claude run reached the same verified plan in 26 tool steps, with 31 outbound privacy checks and no identities sent (`out/report_claude.json`).

## Layout

```
shade/heat.py      heat index, bands, sun add-on
shade/policy.py    legal rule pack (2026 midday break)
shade/privacy.py   privacy guard
shade/tools.py     workspace and tools (all hard rules)
shade/agent.py     rule planner and Claude planner
shade/server.py    local web UI (127.0.0.1 only)
web/               UI
data/              demo site and recorded weather
tests/             unit and loop tests (scripted model included)
```

## License

MIT, see LICENSE.
