"""Heat index and risk bands.

Heat index: NWS / Rothfusz regression with the NWS adjustments, exactly as published at
https://www.wpc.ncep.noaa.gov/html/heatindex_equation.shtml
Bands: NWS classification table (https://www.weather.gov/ama/heatindex):
  Caution 80-90 F, Extreme Caution 90-103 F, Danger 103-124 F, Extreme Danger 125 F or higher.
Sun: NWS notes the published values are for shade and that direct sunlight can raise the
heat index by up to 15 F. Shade scales that upper bound linearly with measured solar
radiation (0 W/m2 -> +0 F, >= FULL_SUN_WM2 -> +15 F). The scaling is a planning assumption
of this prototype, not an NWS formula, and is shown to users as such.
"""
import math

SUN_MAX_F = 15.0
FULL_SUN_WM2 = 900.0

BANDS = [  # (lower bound F, key, label)
    (125.0, "extreme_danger", "Extreme Danger"),
    (103.0, "danger", "Danger"),
    (90.0, "extreme_caution", "Extreme Caution"),
    (80.0, "caution", "Caution"),
    (-1e9, "lower", "Lower risk"),
]


def c_to_f(c):
    return c * 9.0 / 5.0 + 32.0


def f_to_c(f):
    return (f - 32.0) * 5.0 / 9.0


def heat_index_f(t_f, rh):
    """NWS heat index in F from air temperature (F) and relative humidity (%)."""
    simple = 0.5 * (t_f + 61.0 + (t_f - 68.0) * 1.2 + rh * 0.094)
    if (simple + t_f) / 2.0 < 80.0:
        return (simple + t_f) / 2.0
    hi = (-42.379 + 2.04901523 * t_f + 10.14333127 * rh - 0.22475541 * t_f * rh
          - 0.00683783 * t_f * t_f - 0.05481717 * rh * rh + 0.00122874 * t_f * t_f * rh
          + 0.00085282 * t_f * rh * rh - 0.00000199 * t_f * t_f * rh * rh)
    if rh < 13 and 80 <= t_f <= 112:
        hi -= ((13 - rh) / 4.0) * math.sqrt((17 - abs(t_f - 95.0)) / 17.0)
    elif rh > 85 and 80 <= t_f <= 87:
        hi += ((rh - 85) / 10.0) * ((87 - t_f) / 5.0)
    return hi


def sun_adjust_f(shortwave_wm2):
    s = max(0.0, float(shortwave_wm2 or 0.0))
    return SUN_MAX_F * min(1.0, s / FULL_SUN_WM2)


def band(hi_f):
    for lower, key, label in BANDS:
        if hi_f >= lower:
            return key, label
    return "lower", "Lower risk"
