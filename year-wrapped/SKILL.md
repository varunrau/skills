---
name: year-wrapped
description: Build a personalized Spotify-Wrapped-style story webpage of someone's year from their Apple Health export (export.zip). Use when asked for a "year wrapped", health recap, or year-in-review page from Apple Health data.
---

# Year Wrapped from Apple Health

Use this when someone wants a tap-through story webpage of their year built from their Apple Health data (`export.zip` or `export.xml`). The result is one self-contained HTML page: a 9:16 phone-shaped story with 10–16 full-bleed slides, each showing one number, one sentence and one visual. Do not use it for general health dashboards, medical interpretation, or data from other platforms (Fitbit, Garmin, Google Fit) unless the person converts it first.

The page must be about *this* person. Every slide is chosen from what their data actually shows and where they actually live. Never reuse slides, comparisons or copy from a previous person's page.

Files in this skill:

- `scripts/health_stats.py` summarizes the export into `stats.json`.
- `assets/template.html` is a working story-page engine to build on.

## Inputs

- **Required:** the Health export. In the Health app: profile picture → Export All Health Data → `export.zip`. It contains `apple_health_export/export.xml` and, if they record outdoor workouts, `workout-routes/*.gpx`.
- **Ask for:** the name to show (first name is enough), which year (default: the latest year in the data), and where the page will be hosted, if anywhere.
- **Optional, ask once:** anything they're proud of this year or want left out. Some people won't want weight, sleep or heart data shown.
- **Tools:** Python 3 (standard library only), a browser or headless Chromium for screenshots. If there's no way to run code, ask the person to run the script and paste `stats.json`.

## Privacy rules

- Health data is sensitive. Work on it locally; never upload the raw export anywhere.
- The finished page contains only the handful of aggregates it shows, never the raw export or daily logs beyond what a visual needs.
- Location is city-level at most. Never show coordinates, street names, a home address or route maps that reveal where someone lives.
- Publishing to a public URL is the person's decision. Confirm before deploying.

## Step 1: Summarize the export

```
python3 scripts/health_stats.py export.zip [YEAR] > stats.json
```

The script streams the XML, so multi-gigabyte exports are fine. It de-duplicates overlapping sources (iPhone and Watch both count steps; summing them double-counts), compares years over the same date range when the year isn't over, and finds the most common workout start location.

Sanity-check `stats.json` before using it:

- Steps per year should be plausible (roughly 1–7 million). A year far above the others usually means double-counted sources; one far below usually means a year without a Watch.
- Workout types depend on the app that logged them, so a sport can be undercounted (sessions logged by a third-party app, or as a different workout type, are easy to miss). Confirm the count of their top sport before building a slide on it.
- Years before the person had an iPhone or Watch are partial. Leave them out of comparisons (`first_day` tells you where data starts).
- `home` is the rounded start point of their workout routes. Name the city from the coordinates, and confirm it with the person ("Looks like you're in Austin, right?"). If there are no routes, ask where they're based.
- If `partial_year` is true, every comparison must say so in the copy ("By December 8…"). Comparisons across years are already over the same date range.

## Step 2: Find this person's stories

List every candidate story the data supports, then pick the 10–16 strongest. A story is worth a slide when it is **true, specific and surprising to them**: a record, a big change, a pattern they didn't know about, or a fun scale comparison. Skip anything where the data is thin (for example, fewer than ~30 nights of sleep or no workouts).

Candidate menu. Use what fits; invent new ones when the data has something distinctive.

| Story | When to use it | Visual idea |
|---|---|---|
| Total steps, and how this year ranks | Always, if steps exist | Year-by-year bars, this year highlighted |
| Steps left to beat their record year | Partial year and close to a record | A tall track filling up, with the gap dashed |
| Days over 10,000 steps | They hit it often, or more than ever | A calendar wall: one square per day, lit when hit |
| Longest 10k streak | Streak of at least 2 weeks | A chain or run of lit squares |
| Best single day | Always works | Big number plus the date; say what it was if they tell you |
| Their weekday | One weekday clearly stands out | Horizontal bars Mon–Sun, the winner inverted |
| Morning or night person | Workouts or steps cluster at a time of day | Sunrise or night sky, hour of day as the big number |
| Sleep: wake time or bedtime shift | A shift of 30+ minutes vs. earlier years | Sleep windows per year on a 9 pm–9 am axis |
| Distance walked as a trip | Always, if distance exists | Map arc from their home city to a city that far away |
| Lifetime miles vs. Earth's circumference | Several years of data | Spinning dotted globe with a trail |
| Top sport | One workout type dominates | The sport's object, multiplied: one per session |
| Resting heart rate low point | Clear low this year | Beating heart with an ECG line |
| VO2 max rising | Best year or steady rise | Year bars, giant number |
| Flights climbed vs. a famous mountain | Hundreds of flights | Mountain with a climbing route |
| Active calories as food | Always works | A food they like, built up or stacked |
| Fun facts | End of the story | 4–5 short lines with the numbers highlighted |
| Receipt | Last slide | A thermal receipt itemizing the year |

Make every comparison local and personal:

- **Distance trip:** start from the person's home city and pick a destination whose great-circle distance is close to their miles walked (within ~10%). Choose a destination they'd recognize. Never default to New York; only use a city pair that makes sense for them.

  ```python
  from math import radians, sin, cos, asin, sqrt
  def miles(a, b):  # a, b = (lat, lon)
      la1, lo1, la2, lo2 = map(radians, (*a, *b))
      h = sin((la2 - la1) / 2) ** 2 + cos(la1) * cos(la2) * sin((lo2 - lo1) / 2) ** 2
      return 3958.8 * 2 * asin(sqrt(h))
  # list ~50 well-known cities with coordinates yourself, then pick the one whose miles(home, city) is closest to the target
  ```

- **Food:** pick something they'd smile at (ask, or use something regional). Show the count as calories ÷ food calories, and state the per-item calories you used in a comment. Common values: Big Mac 590, slice of pizza 285, donut 250, croissant 230, taco 170, banana 105.
- **Mountain:** one flight of stairs is about 3 m (10 ft). Everest is 8,849 m, so 1 Everest ≈ 2,950 flights. Use a mountain nearer to them if it gives a nicer number (Mt. Fuji 3,776 m, Kilimanjaro 5,895 m, Mont Blanc 4,806 m, Mt. Rainier 4,392 m, Ben Nevis 1,345 m).
- **Earth:** circumference is 24,901 miles.
- **Heartbeats:** `heartbeats_est` is the average of hourly mean heart rates × minutes in the date range. Phrase it as "about".
- **VO2 max:** use `median_by_year` for trends and `peak_this_year` for a headline; early Watch estimates can be wildly high, so ignore yearly maxima from the first year or two.
- **Sport objects:** tennis balls in a jar, basketballs, bike wheels, swimming lanes filling, a yoga mat unrolling. Use the person's real top workout type.

Write copy as second person, warm and a little playful, with no health advice and no judgement (never "you should sleep more"). Every number on the page must come from `stats.json` or from arithmetic you can show. If a fact can't be verified, cut it.

Before building, show the person the slide list (one line per slide: the number, the sentence, the visual) and let them cut or add.

## Step 3: Build the page

Copy `assets/template.html`. It is a complete, working story engine: progress bars, tap right or left to go forward or back, press and hold to pause, arrow keys, autoplay (8 s per slide), count-up numbers, growing bars, and canvas scenes. Replace the example slides with the chosen ones, paste only the aggregates you use into `S`, and fill in the `NAME`, `YEAR`, `SITE` and `PATH` placeholders in the head.

**Design rules**

- Visual over text. Each slide: one big number, one short sentence, one concrete illustration (a heart, a globe, a burger, tennis balls), not abstract charts when an object would do.
- No eyebrow labels, captions, or copy explaining the UI ("tap to continue", "swipe", "source: Apple Health").
- One typeface (Inter) and exactly two type styles: the giant number (`.num`, weight 900) and the sentence (`.eb`, weight 700). Don't add more sizes.
- Don't over-tighten letter-spacing. Big numbers can sit at -0.03em; sentences at -0.02em. Put a small gap between a number and its unit ("6 am", not "6am").
- Every slide gets its own bold background color; alternate light and dark.
- Size with `var(--u)` (1% of the phone width, capped by its height) instead of vw or px, so text fits short, wide phones.
- Vertically center a group when it doesn't fill the slide (`.top-auto` on the first element, `.bot-auto` on the last). Never leave a big dead gap between a visual pinned to the top and text pinned to the bottom.
- Canvas scenes go inside a `.deco` layer so they sit behind the text without taking up space.
- Illustrations should be crafted, not generic: draw with flat colors, one shade and one highlight per shape, and a consistent outline. If something looks like clip art, redraw it.
- Respect `prefers-reduced-motion`.
- Optional opener: a gift-wrap intro where the person's name and year sit on a tag over wrapping paper whose pattern uses *their* motifs (their sport, their food, their mountain, plus snow and pines). The wrap then peels away like a page turning to reveal the first slide. Draw the pattern yourself as SVG; don't use stock images that need credit.

## Step 4: Check it

- **Numbers:** re-read every number on the page against `stats.json` and your arithmetic. Check the partial-year wording.
- **Fit:** screenshot every slide at 495×880 (desktop), 390×844 (iPhone) and 382×580 (a short, wide screen). Nothing may be cut off, overlap, or wrap awkwardly. Big numbers stay on one line.
- **Screenshot tips:** headless Chromium needs two tweaks to show final states. Replace `requestAnimationFrame` with a timer shim (`window.requestAnimationFrame=f=>setTimeout(()=>f(performance.now()),16)`) and add `*{transition:none!important}` to the CSS. Remove the Google Fonts link for offline renders, or load local font files. Headless also crops the bottom of short windows, so render small sizes inside an iframe of the target size, or use a taller window and crop.
- **Look:** check each slide for dead space, crowding and anything that reads as generic. Fix and re-check.

## Step 5: Share assets and delivery

- **Link preview:** a 1200×630 `og.png` that recreates the intro screen (name, year, "wrapped", on the slide's background or the wrapping paper). Use a still image, not an og:video: share previews crop vertical video badly.
- **Favicon:** a simple SVG (a gift box works), plus a PNG fallback and a 180×180 apple-touch-icon. Use absolute paths in the `href` so the icon still loads when the URL has no trailing slash.
- **og:url and og:image** must be absolute https URLs on the final host.
- Deliver the single HTML file (plus `og.png` and icons). If deploying, confirm first, then load the live URL and check the preview with a fresh link (add `?v=2` to bust caches).

## When things are missing

- **No Watch data** (iPhone only): steps, distance and flights still work. Skip heart rate, VO2 max, sleep and workouts.
- **No workout routes:** ask the person's city for the distance trip, or compare distance to something non-geographic (marathons: 26.2 mi each).
- **Less than one prior year of data:** drop year-over-year bars. Use within-year stories (best day, weekday, streaks, time of day).
- **The script fails on an odd export:** print the distinct `Record` types and their counts, then adapt the parser rather than guessing values.
- **The person disputes a number:** trust their correction only if the data supports it, or drop the slide.
