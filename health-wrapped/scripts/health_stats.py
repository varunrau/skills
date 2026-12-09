#!/usr/bin/env python3
"""Summarize an Apple Health export into stats.json for a "health wrapped" page.

usage: python3 health_stats.py export.zip [YEAR] > stats.json
       (export.zip as exported from the Health app, or the unzipped export.xml)

Streams the XML, so multi-GB exports are fine. Standard library only.
Overlapping sources (iPhone + Watch both counting steps) are de-duplicated the
way the Health app does it, roughly: each day uses its main source (the one
with the biggest total) and falls back to other sources only for hours the
main source has no data.
"""
import sys, json, zipfile, math, re, statistics as st
from collections import defaultdict, Counter
from datetime import datetime, date, timedelta
import xml.etree.ElementTree as ET

src = sys.argv[1]
YEAR = int(sys.argv[2]) if len(sys.argv) > 2 else None

def open_xml():
    if src.endswith(".zip"):
        z = zipfile.ZipFile(src)
        name = next(n for n in z.namelist() if n.endswith("/export.xml") or n == "export.xml")
        return z, z.open(name)
    return None, open(src, "rb")

def ts(s):  # "2026-03-04 07:12:55 -0500" -> naive local datetime as recorded
    return datetime.strptime(s[:19], "%Y-%m-%d %H:%M:%S")

HOURLY = {  # type -> (key, converter from (value, unit) to canonical)
    "HKQuantityTypeIdentifierStepCount": ("steps", lambda v, u: v),
    "HKQuantityTypeIdentifierDistanceWalkingRunning": ("miles", lambda v, u: v / 1.609344 if u == "km" else v / 1609.344 if u == "m" else v),
    "HKQuantityTypeIdentifierFlightsClimbed": ("flights", lambda v, u: v),
    "HKQuantityTypeIdentifierActiveEnergyBurned": ("kcal", lambda v, u: v / 4.184 if u == "kJ" else v),
    "HKQuantityTypeIdentifierTimeInDaylight": ("daylight_min", lambda v, u: v * 60 if u == "hr" else v),
    "HKQuantityTypeIdentifierAppleExerciseTime": ("exercise_min", lambda v, u: v),
}
hourly = {k: defaultdict(lambda: defaultdict(float)) for k, _ in HOURLY.values()}  # key -> (day,hour) -> source -> sum
rhr, vo2, hrv = {}, [], defaultdict(list)
hr_hour = defaultdict(lambda: [0.0, 0])  # (day, hour) -> [sum, n]; hourly means stop workouts dominating
sleep = defaultdict(list)  # wake date -> [(start, end)]
workouts = []

z, f = open_xml()
for ev, el in ET.iterparse(f, events=("end",)):
    tag = el.tag
    if tag == "Record":
        t = el.get("type"); a = el.attrib
        if t in HOURLY:
            key, conv = HOURLY[t]
            try: v = conv(float(a["value"]), a.get("unit", ""))
            except (KeyError, ValueError): el.clear(); continue
            s = ts(a["startDate"])
            hourly[key][(s.date(), s.hour)][a.get("sourceName", "?")] += v
        elif t == "HKQuantityTypeIdentifierRestingHeartRate":
            rhr[ts(a["startDate"]).date()] = float(a["value"])
        elif t == "HKQuantityTypeIdentifierVO2Max":
            vo2.append((ts(a["startDate"]).date(), float(a["value"])))
        elif t == "HKQuantityTypeIdentifierHeartRateVariabilitySDNN":
            hrv[ts(a["startDate"]).year].append(float(a["value"]))
        elif t == "HKQuantityTypeIdentifierHeartRate":
            s = ts(a["startDate"]); c = hr_hour[(s.date(), s.hour)]; c[0] += float(a["value"]); c[1] += 1
        elif t == "HKCategoryTypeIdentifierSleepAnalysis" and "Asleep" in a.get("value", ""):
            s, e = ts(a["startDate"]), ts(a["endDate"])
            sleep[e.date()].append((s, e))
        el.clear()
    elif tag == "Workout":
        a = el.attrib; s = ts(a["startDate"]); e = ts(a["endDate"])
        kind = re.sub(r"^HKWorkoutActivityType", "", a.get("workoutActivityType", "Other"))
        kcal = dist = None
        for c in el:
            if c.tag == "WorkoutStatistics":
                if c.get("type", "").endswith("ActiveEnergyBurned"): kcal = float(c.get("sum", 0) or 0)
                if c.get("type", "").endswith(("DistanceWalkingRunning", "DistanceCycling", "DistanceSwimming")):
                    d = float(c.get("sum", 0) or 0); u = c.get("unit", "mi")
                    dist = d / 1.609344 if u == "km" else d / 1609.344 if u == "m" else d
        route = next((fr.get("path") for wr in el.iter("WorkoutRoute") for fr in wr.iter("FileReference")), None)
        workouts.append({"type": kind, "start": s.isoformat(), "min": round((e - s).total_seconds() / 60, 1),
                         "kcal": kcal, "mi": dist, "route": route})
        el.clear()
    elif tag in ("ActivitySummary", "ClinicalRecord", "Correlation"):
        el.clear()

# ---- de-duplicate overlapping sources: each day's main source, other sources only for hours it missed
# (taking the max per hour instead inflates totals ~5%: two devices measuring the same walk differ a little each hour)
def dedupe(cells):
    src_day = defaultdict(lambda: defaultdict(float))
    for (day, h), by_src in cells.items():
        for k, v in by_src.items(): src_day[day][k] += v
    main = {day: max(t, key=t.get) for day, t in src_day.items()}
    per_hour = {}
    for (day, h), by_src in cells.items():
        per_hour[(day, h)] = by_src[main[day]] if main[day] in by_src else max(by_src.values())
    return per_hour
daily = {}; hour_steps = defaultdict(float)
for key, cells in hourly.items():
    d = defaultdict(float)
    for (day, h), v in dedupe(cells).items():
        d[day] += v
        if key == "steps": hour_steps[(day.year, h)] += v
    daily[key] = d

steps = daily["steps"]
if not steps: sys.exit("no step data found")
last_day = max(steps); first_day = min(steps)
Y = YEAR or last_day.year
ytd_cut = (last_day.month, last_day.day) if Y == last_day.year else (12, 31)
in_ytd = lambda d: (d.month, d.day) <= ytd_cut
years = sorted({d.year for d in steps})

def per_year(dd, f=sum, ytd=False):
    out = {}
    for y in years:
        vals = [v for d, v in dd.items() if d.year == y and (not ytd or in_ytd(d))]
        if vals: out[y] = round(f(vals), 1)
    return out

days_y = [first_day.replace(year=Y, month=1, day=1) + timedelta(i) for i in range((min(last_day, date(Y, 12, 31)) - date(Y, 1, 1)).days + 1)]
dsteps = [round(steps.get(d, 0)) for d in days_y]
def streak(th):
    best = cur = 0; end = None
    for d, v in zip(days_y, dsteps):
        cur = cur + 1 if v >= th else 0
        if cur > best: best, end = cur, d
    return {"days": best, "ended": end.isoformat() if end else None}
wd = defaultdict(list)
for d, v in zip(days_y, dsteps): wd[d.weekday()].append(v)
best_day = max(days_y, key=lambda d: steps.get(d, 0))

# ---- sleep: merge overlapping "asleep" records from all sources (Watch, iPhone, sleep apps), join pieces with
# gaps under 90 min into blocks, and keep each day's longest block that ends between 3 am and 2 pm (the main sleep)
segs = sorted(seg for v in sleep.values() for seg in v)
blocks = []
for s, e in segs:
    if blocks and s <= blocks[-1][1] + timedelta(minutes=90):
        b = blocks[-1]
        if s > b[1]: b[2] += (e - s).total_seconds()                       # new piece after a short gap
        elif e > b[1]: b[2] += (e - b[1]).total_seconds()                  # overlapping piece: count only the new part
        b[1] = max(b[1], e)
    else: blocks.append([s, e, (e - s).total_seconds()])
nights = {}
for s, e, secs in blocks:
    asleep = secs / 3600
    if not (3 <= e.hour < 14) or not (3 <= asleep <= 14): continue
    if e.date() not in nights or asleep > nights[e.date()][2]: nights[e.date()] = (s, e, asleep)
def hrs(t, base): return (t - datetime.combine(base, datetime.min.time())).total_seconds() / 3600
sleep_y = {}
for y in years:
    ns = [(d, v) for d, v in nights.items() if d.year == y]
    if len(ns) < 30: continue
    sleep_y[y] = {"bed": round(st.median(hrs(s, d - timedelta(1)) for d, (s, e, a) in ns), 2),  # hours after prev midnight, e.g. 22.5 or 24.3
                  "wake": round(st.median(hrs(e, d) for d, (s, e, a) in ns), 2),
                  "asleep": round(st.median(a for d, (s, e, a) in ns), 2), "nights": len(ns)}

# ---- workouts
wk_y = defaultdict(Counter); wk_hours = Counter(); wk_min = Counter()
for w in workouts:
    s = datetime.fromisoformat(w["start"]); wk_y[s.year][w["type"]] += 1
    if s.year == Y: wk_hours[s.hour] += 1; wk_min[w["type"]] += w["min"]

# ---- home: most common start point of workout routes (needs workout-routes/*.gpx in the zip)
home = None
if z:
    pts = Counter()
    this_year = [w for w in workouts if w["route"] and w["start"][:4] == str(Y)]
    for w in this_year or workouts:   # this year's routes: people move
        if not w["route"]: continue
        name = "apple_health_export" + w["route"]
        try:
            with z.open(name) as g:
                m = re.search(rb'lat="([-\d.]+)" lon="([-\d.]+)"|lon="([-\d.]+)" lat="([-\d.]+)"', g.read(4096))
        except KeyError: continue
        if m:
            lat, lon = (float(m.group(1)), float(m.group(2))) if m.group(1) else (float(m.group(4)), float(m.group(3)))
            pts[(round(lat, 1), round(lon, 1))] += 1
    if pts: (lat, lon), n = pts.most_common(1)[0]; home = {"lat": lat, "lon": lon, "routes": n, "of": sum(pts.values())}

# heartbeats: average of hourly mean heart rates (so dense workout sampling doesn't skew it) x minutes in the range
heartbeats = {}
for y in years:
    hm = [c[0] / c[1] for (d, h), c in hr_hour.items() if d.year == y and in_ytd(d) and c[1]]
    if len(hm) > 24 * 30:
        n_days = (date(y, *ytd_cut) - date(y, 1, 1)).days + 1
        heartbeats[y] = {"mean_bpm": round(st.mean(hm), 1), "beats": round(st.mean(hm) * 1440 * n_days)}
rmin = min(((v, d.isoformat()) for d, v in rhr.items() if d.year == Y), default=(None, None))
life_mi = sum(daily["miles"].values()); life_fl = sum(daily["flights"].values())
out = {
    "year": Y, "through": min(last_day, date(Y, 12, 31)).isoformat(), "first_day": first_day.isoformat(),
    "partial_year": Y == last_day.year and (last_day.month, last_day.day) != (12, 31),
    "steps": {"ytd_by_year": per_year(steps, ytd=True), "full_by_year": per_year(steps),
              "days_10k_by_year": per_year({d: 1 for d, v in steps.items() if v >= 10000}, f=len, ytd=True),
              "best_day": {"date": best_day.isoformat(), "steps": round(steps[best_day])},
              "streak_10k": streak(10000), "weekday_avg": [round(st.mean(wd[i])) if wd[i] else 0 for i in range(7)],
              "hour_avg": [round(hour_steps[(Y, h)] / max(1, len(days_y))) for h in range(24)],
              "daily": dsteps},
    "miles": {"ytd_by_year": per_year(daily["miles"], ytd=True), "lifetime": round(life_mi)},
    "flights": {"ytd_by_year": per_year(daily["flights"], ytd=True), "lifetime": round(life_fl)},
    "active_kcal": {"ytd_by_year": per_year(daily["kcal"], ytd=True), "lifetime": round(sum(daily["kcal"].values()))},
    "daylight_hours_by_year": {y: round(v / 60) for y, v in per_year(daily["daylight_min"], ytd=True).items()},
    "exercise_hours_by_year": {y: round(v / 60) for y, v in per_year(daily["exercise_min"], ytd=True).items()},
    "resting_hr": {"by_year": per_year(rhr, f=st.mean), "min": rmin[0], "min_date": rmin[1],
                   "lifetime_min": min(rhr.values()) if rhr else None},
    # medians: early Watch estimates can be wildly high, so a yearly max is unreliable
    "vo2max": {"median_by_year": {y: round(st.median(v for d, v in vo2 if d.year == y), 1) for y in sorted({d.year for d, _ in vo2})},
               "peak_this_year": max((v for d, v in vo2 if d.year == Y), default=None),
               "latest": vo2 and round(max(vo2)[1], 1)},
    "hrv_median_by_year": {y: round(st.median(v)) for y, v in sorted(hrv.items())},
    "heartbeats_est": heartbeats,
    "sleep_by_year": sleep_y,
    "workouts": {"count_by_year": {y: sum(c.values()) for y, c in sorted(wk_y.items())},
                 "by_type_by_year": {y: dict(c.most_common()) for y, c in sorted(wk_y.items())},
                 "start_hour_hist": [wk_hours[h] for h in range(24)],
                 "hours_by_type": {k: round(v / 60, 1) for k, v in wk_min.most_common()},
                 "longest": max((w for w in workouts if w["start"][:4] == str(Y)), key=lambda w: w["min"], default=None)},
    "home": home,
}
json.dump(out, sys.stdout, indent=1, default=str)
