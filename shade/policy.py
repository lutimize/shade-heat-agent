"""Rule packs.

LEGAL pack: UAE Occupational Heat Stress Prevention Policy 2026 (the "midday break"), as
announced by MoHRE and reported by WAM on 8 June 2026:
https://www.wam.ae/en/article/c0memda-mohre-announces-return-occupational-heat-stress
  - 15 June to 15 September 2026, work under direct sunlight and in open areas is prohibited
    daily from 12:30 to 15:00.
  - Exempt: work that must continue uninterrupted for technical reasons (asphalt laying,
    concrete pouring where interruption or postponement is not feasible), work to prevent
    hazards or repair faults affecting the community (water, electricity, traffic, other
    essential services), and activities requiring permits from competent authorities.
  - Employers must provide shade during breaks or exempted work, cooling equipment such as
    fans, drinking water, hydration supplements including salts, comfort facilities and
    first aid.
Shade treats the pack as data with a source link, so a new year's announcement is a data
update, not a code change. Rule packs are not legal advice.

COMPANY pack: thresholds set by the site's HSE lead (example values live in the site file).
"""
from datetime import date

LEGAL_PACK = {
    "id": "uae-midday-break-2026",
    "title": "UAE Occupational Heat Stress Prevention Policy 2026 (midday break)",
    "source": "https://www.wam.ae/en/article/c0memda-mohre-announces-return-occupational-heat-stress",
    "season_start": "2026-06-15",
    "season_end": "2026-09-15",
    "ban_start": "12:30",
    "ban_end": "15:00",
    "applies_to_exposure": ["sun"],
    "exemptions": {
        "uninterruptible_technical": "Work that must continue uninterrupted for technical reasons (e.g. asphalt laying, concrete pouring where interruption or postponement is not feasible)",
        "community_hazard_repair": "Work to prevent hazards or repair faults affecting the community (water supply, electricity, traffic, other essential public services)",
        "authority_permit": "Activities requiring permits from competent government authorities due to their impact on public life and traffic",
    },
    "employer_duties": [
        "Shaded areas during breaks and during exempted work",
        "Cooling equipment such as fans",
        "Adequate drinking water",
        "Hydration supplements including salts (locally approved products)",
        "Comfort facilities and first-aid equipment at the site",
    ],
}


def hm_to_min(hm):
    h, m = hm.split(":")
    return int(h) * 60 + int(m)


def ban_window(day, pack=LEGAL_PACK):
    """(start_min, end_min) of the legal ban for this date, or None if out of season."""
    d = date.fromisoformat(day) if isinstance(day, str) else day
    if date.fromisoformat(pack["season_start"]) <= d <= date.fromisoformat(pack["season_end"]):
        return hm_to_min(pack["ban_start"]), hm_to_min(pack["ban_end"])
    return None
