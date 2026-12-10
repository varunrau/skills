---
name: swing-analysis
description: Build a standalone, static golf swing analysis website from someone's own swing video. Their swing plays next to a reference swing (for example a tour pro), synced by swing position, with pose-tracking annotations and six analysis chapters (setup, hip turn, transition, early extension, impact posture, tempo). Use when asked to analyze a golf swing video, compare a swing to a pro, or make a swing analysis page or site.
---

# Golf swing analysis site

Use this when someone gives you a video of their golf swing and wants to see what their body is doing, usually next to a better swing. The result is a static folder (`index.html` plus data and images, no server code) that works from disk or any static host:

- **Left pane:** their swing. **Middle pane:** the reference swing. Both are cropped to the golfer and time-warped onto one timeline by key positions (takeaway, P2, top, P5, impact, finish), so they always show the same moment even when their tempo differs.
- **Bottom:** a chapter bar (Setup, Hip turn, Transition, Hip line, Impact posture, Tempo) with play/pause, speed and scrubbing.
- **On the videos:** the active chapter draws its measurement on both swings: spine line, hip and shoulder lines, hand path, rear-hip line, head height, tempo bar. Each has a callout giving the value.
- **Right panel:** for each chapter, **Theory**, **What you're doing** and **How <reference> does it**, plus a table of both swings' numbers.

Do not use this for face-on footage (camera facing the golfer's chest). Every measurement assumes a down-the-line view.

Files in this skill:

- `scripts/analyze.py` runs MediaPipe Pose on a video and writes `data.js` (per-frame landmarks, phases, metrics and checks) and `swing.mp4` (trimmed, tone-mapped, metadata stripped).
- `scripts/keyframes.py` makes a contact sheet of the detected key positions with the skeleton drawn on, for checking by eye.
- `scripts/build_compare.py` turns two analyzed swings into the site's data: cropped JPEG frames, a low-res sprite per swing, and `compare-data.js` with the chapter text generated from the measured numbers.
- `assets/template.html` is the finished comparison page, with `{{PLACEHOLDERS}}` to fill.
- `assets/favicon.svg` is a pixel golf flag.

## Inputs

- **Their swing video (required).** One swing, filmed **down the line**: the camera behind the golfer, on the line from the hands to the target, at about hand height, with the whole body and club in frame through the finish. A tripod is best; handheld is fine because camera motion is measured and removed. iPhone HDR and slow-motion clips work (see Step 2).
- **Golfer's height** in inches, for converting pixels to inches. Ask; default 70.
- **Handedness** (right by default) and **shot type**: `full` (driver, irons) or `pitch` (short game, which uses different tempo and turn benchmarks).
- **A reference swing (required for the comparison).** Another down-the-line swing, ideally the same club. Ask the person for one. If it's footage they don't own (a tour pro from YouTube, say), tell them that republishing it needs the rights holder's permission. Let them decide, and credit the source wherever they publish it. Trim it to one swing and crop it to the golfer's panel first (Step 1).

**Tools:** Python 3.12 (`uv venv -p 3.12 .venv && uv pip install -r scripts/requirements.txt`, or `python3.12 -m venv`). ffmpeg comes bundled with `imageio-ffmpeg`. Optional: Playwright with WebKit for checking the page at phone size.

## Step 1: Prepare the clips

Each clip should hold **one swing**: a second or two before the takeaway to a second after the finish. `analyze.py` trims to the swing automatically, but a clip with several swings confuses phase detection, so cut long videos first:

```
FF=$(python -c "import imageio_ffmpeg; print(imageio_ffmpeg.get_ffmpeg_exe())")
$FF -ss 4.2 -to 7.1 -i long.mp4 -an -c:v libx264 -crf 16 one_swing.mp4
# side-by-side or letterboxed source: also crop to the golfer's panel, e.g. -vf crop=832:1080:544:0
```

Use the highest-resolution source you can find. Pose tracking fails on small, blurry or low-contrast golfers (dark clothes against dark trees), and the hand path suffers first.

## Step 2: Analyze both swings

```
python scripts/analyze.py THEIR_VIDEO --out work/out/me  --height-in 70 [--shot pitch] [--handed left] [--slowmo 8] [--blur x,y,w,h]
python scripts/analyze.py REF_VIDEO   --out work/out/ref --height-in 73
python scripts/keyframes.py work/out/me  work/kf_me.jpg
python scripts/keyframes.py work/out/ref work/kf_ref.jpg
```

The first run downloads the pose model (~30 MB) into `work/models`; pose results are cached in `work/cache`. Each run prints the key frames, tempo and every check.

**Look at both contact sheets before going on.** The skeleton should sit on the body in every tile, and the labels should match what you see:

- `takeaway`: the club starts back.
- `top`: the club has finished setting at the top. `top_reached` is when the hands stop rising; the gap between the two is reported as a pause at the top.
- `p5`: lead arm about parallel in the downswing. `p6`: shaft about parallel.
- `impact`: hands back at the ball.
- `finish`: the end of the follow-through.

If the tracking is bad, get a better clip. Don't paper over it.

**Slow motion.** An iPhone slow-mo clip exported at 30 fps plays 4× (120 fps capture) or 8× (240 fps) slower than real time. Pass `--slowmo 4` or `--slowmo 8`, or the phases and all seconds come out wrong. If you don't know the factor, run once and look at the downswing time: a real full-swing downswing takes about 0.25–0.4 s, so pick the factor that puts it there. The tempo *ratio* doesn't depend on the factor; the seconds do, so the page labels them as estimates.

**Privacy.** Output videos have their metadata stripped (no GPS). Use `--blur x,y,w,h` (in the 720-px-wide output video, repeatable) to hide names on simulator screens or bystanders' faces. Check the output frames afterwards.

## Step 3: Build the site

```
python scripts/build_compare.py --you work/out/me --ref work/out/ref --ref-name "Reference Name" --site site --work work
sed -e 's#{{BASE}}##g' -e 's#{{TITLE}}#Swing analysis#g' \
    -e 's#{{DESCRIPTION}}#A golf swing compared position by position with ...#g' \
    -e 's#{{PAGE_URL}}#https://example.com/swing/#g' assets/template.html > site/index.html
cp assets/favicon.svg site/
```

`build_compare.py` prints each chapter's verdict and the labels drawn on both swings. Read them.

Template placeholders:

| Placeholder | Fill with |
|---|---|
| `{{BASE}}` | The URL path the folder is served from, with a trailing slash (`/swing/`), or empty when opening from disk. Data and images load from it, so the page works whether or not the URL has a trailing slash. |
| `{{TITLE}}` | The page heading and `<title>`, e.g. "Swing analysis". |
| `{{DESCRIPTION}}` | One sentence for link previews. |
| `{{PAGE_URL}}` | The absolute https URL of the page, ending in `/`. `og.png` is expected there. |

The reference golfer's name, captions and the "How X does it" heading come from `--ref-name` (and `--ref-short`, which defaults to its first word).

**The chapter text** is generated in `chapters()` in `build_compare.py` from the measured numbers, in second person ("you"). Edit it there, not in the page, so re-running keeps it right. Each chapter has `theory`, `you`, `ref`, a `stats` table (You vs. reference), a `status` (good / warn / bad / info, which sets the colors) and the two callout labels. Rules for any text you add:

- Every number must come from the analysis. Never invent or round to a nicer story.
- Say what to feel or practice, not just what's wrong (for example a pump drill, or keeping the lead glute against a wall).
- No medical or injury advice.
- If the person doesn't want to be addressed as "you" (say, a page about someone else's swing), change the wording in `chapters()`.

## Step 4: Check it

- **Numbers:** compare a few chapter values against the `analyze.py` output.
- **Desktop and phone:** open `site/index.html` (any static server, or straight from disk with `{{BASE}}` empty). Click every chapter. On each one the callouts should point at the right body part in both panes, the playhead should land on the chapter's key position, and play, scrub and the arrow keys should work.
- **iPhone:** if you have Playwright, load the page in WebKit with `p.devices["iPhone 13"]`. Confirm both panes show a picture, the console has no errors, and `window.cmp.loaded()` reaches the full frame count. Screenshot a chapter at 390 px wide and look at it.
- **Weight:** about 5 MB of frames per swing. `sprite.jpg` (about 0.2–0.6 MB) gives a picture after a single request.

## Step 5: Share assets and hosting

- **Favicon:** `assets/favicon.svg`. Also render it to `favicon-32.png` and a 180×180 `apple-touch-icon.png` (any SVG renderer or a headless browser screenshot), because the template links all three.
- **Link preview:** put a 1200×630 `og.png` in the site folder. Make it an illustration in the page's style: the title plus two stick-figure skeletons with swing arcs. Don't use frames from the videos, and never use a recognizable person without permission.
- **Hosting:** the folder is fully static. On a site with routing, serve `index.html` at the page's path and the rest as static files. Ask before publishing anything. Then load the live URL on a phone-sized viewport and confirm the frames load.

## How the measurements work (and their limits)

- **Pose:** MediaPipe Pose Landmarker (heavy). 2D image landmarks drive head, pelvis, spine, hand-path and phase measurements. 3D world landmarks drive the joint angles and the hip/shoulder rotation.
- **Scale:** pixels are converted to inches from the golfer's height, so distances are about ±20%. Compare swings, not absolute inches.
- **Camera motion:** background features outside the golfer are tracked frame to frame (Lucas–Kanade), and their median movement is subtracted from the landmarks before anything is measured. Without this, a handheld tilt reads as the head or hips dropping several inches. The page draws reference lines in camera-fixed coordinates using `summary.cam`.
- **Phases:** come from the hand height relative to the torso: rise, plateau (top), the drop halfway back down (downswing), and the lowest point before the hands climb again (impact).
- **Calibrated against a tour swing:** a tour player reads about 3.5" on the "hands outside the backswing path" measure from this angle. So the over-the-top check calls under 4.5" fine and 7"+ a clear over-the-top move.
- **Unreliable from one camera:** 3D hip and shoulder rotation **at impact** (a tour player's ~40° open hips read about square), and absolute rotation degrees in general (under-read). Use rotation only to compare two swings filmed the same way, and don't base advice on rotation at impact.
- **Not measurable from down the line:** club speed, face angle, path in degrees, and lateral sway toward the target.

## Page implementation notes (keep these when changing the template)

- **Frames are JPEGs drawn on a canvas, not `<video>`.** iOS Safari won't load or decode a hidden video the user hasn't played, so the panes stay black. Images also make scrubbing exact.
- **Low-res sprite first.** Each swing's `sprite.jpg` is drawn until its full frames arrive. Full frames load three at a time, with the chapter key frames first.
- **Time warp:** the master clock runs on the reference clip. The other swing is mapped piecewise-linearly between key positions present in both (`warp()`).
- **Chapter bar:** chapters get equal widths. Sizing them by real time makes the downswing chapters slivers.
- **Canvas state:** wrap every `ctx.textAlign` or `ctx.font` change in `save()`/`restore()`. A leaked `textAlign = 'center'` shifts every later label off the left edge.
- **Icons:** use inline SVG for the transport icons. Characters like ⏮ ▶ ⏭ render as color emoji on iOS.
