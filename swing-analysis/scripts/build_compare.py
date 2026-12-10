#!/usr/bin/env python3
"""
Build the side-by-side comparison site: one golfer's swing vs. a reference swing (e.g. a tour pro).

Inputs are two folders written by analyze.py (data.js + swing.mp4 each). Writes into --site:
  swings/you/data.js, swings/ref/data.js   pose landmarks, phases and metrics per frame
  frames/<id>/NNN.jpg                      the swing cropped to the golfer, ~60 frames per real second
  frames/<id>/sprite.jpg                   every frame at low resolution in one image (instant preview)
  compare-data.js                          window.COMPARE: crop + frame mapping and six analysis
                                           chapters (theory / what you're doing / how <ref> does it)

The page (assets/template.html -> <site>/index.html) draws JPEG frames on a canvas instead of seeking a
<video>: iOS Safari won't load or decode a hidden video the user hasn't played (the panes stay black),
and images make scrubbing exact everywhere.

Usage:
  python build_compare.py --you work/out/me --ref work/out/pro --ref-name "Pro Name" --site site
"""
import argparse
import json
import subprocess
from pathlib import Path

import imageio_ffmpeg

ENC_FPS = 30            # container frame rate of the comparison clips (frames are seeked, never "played")
REAL_FPS_TARGET = 60    # resample every swing to about this many frames per real second
PANE_W, PANE_H = 600, 800      # encode size of the intermediate clip
FRAME_W, FRAME_H = 480, 640    # shipped JPEG frames
SPRITE_W, SPRITE_H, SPRITE_COLS = 150, 200, 12   # low-res preview sheet

def load(folder):
    t = (Path(folder) / "data.js").read_text()
    return json.loads(t[len("window.SWING = "):].rstrip().rstrip(";"))


def crop_box(d, aspect=PANE_W / PANE_H):
    """Pane crop (video px): centred on the golfer at address, tall enough for the club at the top."""
    S, L = d["summary"], d["landmarks"]
    a = L[S["key"]["address"]]
    head_y = a[0][1]
    ankle_y = max(a[27][1], a[28][1])
    bh = ankle_y - head_y                                    # head-to-ankle height at address
    pelvis_x = (a[23][0] + a[24][0]) / 2
    hands_x = (a[15][0] + a[16][0]) / 2
    hh = 1.75 * bh
    w = hh * aspect
    W, H = S["width"], S["height"]
    if w > W:
        w, hh = W, W / aspect
    if hh > H:
        hh, w = H, H * aspect
    cx = (pelvis_x + hands_x) / 2
    x0 = max(0, min(W - w, cx - w / 2))
    y0 = max(0, min(H - hh, ankle_y + 0.12 * bh - hh))
    return {"x": int(x0) // 2 * 2, "y": int(y0) // 2 * 2, "w": int(w) // 2 * 2, "h": int(hh) // 2 * 2}


def encode_clip(folder, d, crop, dst):
    S = d["summary"]
    K = S["key"]
    real_fps = S["fps"] * S.get("slowmo", 1)
    step = max(1, round(real_fps / REAL_FPS_TARGET))
    pad = int(0.45 * real_fps)  # ~0.45 s real before the takeaway / after the finish
    a = max(0, K["takeaway"] - pad)
    b = min(S["frames"] - 1, K["finish"] + pad)
    src = Path(folder) / "swing.mp4"
    # swing.mp4 is 720 px wide; data coordinates are in the original video's pixels
    sc = 720 / S["width"]
    cx, cy, cw, ch = (round(v * sc) // 2 * 2 for v in (crop["x"], crop["y"], crop["w"], crop["h"]))
    vf = (f"select='between(n\\,{a}\\,{b})*not(mod(n-{a}\\,{step}))',setpts=N/{ENC_FPS}/TB,"
          f"crop={cw}:{ch}:{cx}:{cy},scale={PANE_W}:{PANE_H},format=yuv420p")
    ff = imageio_ffmpeg.get_ffmpeg_exe()
    subprocess.run([ff, "-hide_banner", "-loglevel", "error", "-y", "-i", str(src), "-an", "-vf", vf,
                    "-r", str(ENC_FPS), "-c:v", "libx264", "-preset", "medium", "-crf", "24",
                    "-g", "1", "-keyint_min", "1", "-sc_threshold", "0",   # all-intra: exact, fast seeks
                    "-map_metadata", "-1", "-movflags", "+faststart", str(dst)], check=True)
    n = (b - a) // step + 1
    return {"start": a, "step": step, "count": n, "encFps": ENC_FPS}


# ------------------------------------------------------------------------------------------ text

def kv(d, key, m):
    v = d["summary"]["keyvals"].get(key)
    return None if v is None else v.get(m)


def check(d, cid):
    return next((c for c in d["summary"]["checks"] if c["id"] == cid), None)


def sep_kept(d):
    x_top, x_p5 = kv(d, "top", "xfactor"), kv(d, "p5", "xfactor")
    if x_top is None or x_p5 is None or abs(x_top) < 3:
        return None
    return round(100 * x_p5 / x_top)


def hand_shift(d):
    c = check(d, "hand_path")
    if not c:
        return None
    import re
    m = re.search(r"([\d.]+) in (outside|inside)", c["value"])
    return None if not m else float(m.group(1)) * (1 if m.group(2) == "outside" else -1)


def fmt_in(v):
    return f"{'+' if v > 0 else ''}{v:.1f}\""


def chapters(d, t, pitch, RN):
    """Six analysis chapters comparing swing d with reference t, whose golfer is called RN."""
    T, Tt = d["summary"]["tempo"], t["summary"]["tempo"]
    out = []

    # 1. Setup ------------------------------------------------------------------------------
    sp, spt = kv(d, "address", "spine_fwd"), kv(t, "address", "spine_fwd")
    tk, tkt = kv(d, "address", "trail_knee_flex"), kv(t, "address", "trail_knee_flex")
    diff = sp - spt
    verdict = (f"same forward bend as {RN}" if abs(diff) <= 4 else
               f"more bent over than {RN}" if diff > 0 else f"more upright than {RN}")
    out.append({
        "id": "setup", "title": "Posture at address", "start": "start", "anchor": "takeaway",
        "annot": "setup",
        "label": {"you": f"spine {sp:.0f}° · {verdict.split(' than')[0] if abs(diff) > 4 else 'matches'}",
                  "ref": f"spine {spt:.0f}°"},
        "status": "good" if abs(diff) <= 4 else "info",
        "theory": "Everything in the swing rotates around the spine angle you set at address. A forward bend of "
                  "roughly 25–35° from the hips, with soft knees, lets the arms hang and gives the hips room to turn "
                  "back and then clear through impact. The rest of the swing tries to keep that angle.",
        "you": f"You set up with about <b>{sp:.0f}°</b> of forward bend and about {tk:.0f}° of trail-knee flex: "
               + (f"essentially {RN}'s posture." if abs(diff) <= 4 else
                  f"{abs(diff):.0f}° {'more bent over' if diff > 0 else 'more upright'} than {RN}.")
               + (" This is a pitch, so a slightly narrower, more upright stance is normal." if pitch else ""),
        "ref": f"{RN} sets up at about <b>{spt:.0f}°</b> of forward bend with about {tkt:.0f}° of trail-knee flex.",
        "stats": [["Spine bend", f"{sp:.0f}°", f"{spt:.0f}°"], ["Trail knee flex", f"{tk:.0f}°", f"{tkt:.0f}°"]],
    })

    # 2. Hip turn ----------------------------------------------------------------------------
    h, ht = kv(d, "top", "hip_rot"), kv(t, "top", "hip_rot")
    s, st = kv(d, "top", "sh_rot"), kv(t, "top", "sh_rot")
    if pitch:
        verdict, status = "pitch-length turn", "info"
    elif h < 0.75 * ht:
        verdict, status = "too little hip turn", "bad"
    elif h > 1.3 * ht:
        verdict, status = "too much hip turn", "warn"
    else:
        verdict, status = f"hip turn like {RN}'s", "good"
    out.append({
        "id": "hipturn", "title": "Hip rotation in the backswing", "start": "p2", "anchor": "top",
        "annot": "hipturn",
        "label": {"you": f"{verdict} · hips {h:.0f}°", "ref": f"hips {ht:.0f}° · shoulders {st:.0f}°"},
        "status": status,
        "theory": "Your hips should turn enough going back to let the torso coil fully, typically about half as "
                  "much as the shoulders. Too little and the arms and shoulders have to do the work, which "
                  "usually brings the hips toward the ball on the way down. Too much and you lose the stretch "
                  "between hips and shoulders that powers the downswing.",
        "you": (f"At the top your hips have turned about <b>{h:.0f}°</b> and your shoulders about <b>{s:.0f}°</b>. "
                + ("For a pitch that's the right idea: a smaller turn to match a shorter swing." if pitch else
                   "Your hips are " + ("well short of" if status == "bad" else "past" if status == "warn" else "close to")
                   + f" {RN}'s turn, so " + ("the shoulders are carrying the backswing. Let the trail hip pocket "
                   "turn back behind you and the lead knee point behind the ball."
                   if status == "bad" else "there's less stretch to release." if status == "warn" else
                   "the coil is built the same way."))),
        "ref": f"{RN} turns the hips about <b>{ht:.0f}°</b> against about <b>{st:.0f}°</b> of shoulder turn: a "
               f"{st - ht:.0f}° gap between the two, the coil that gets unwound from the ground up.",
        "stats": [["Hip turn", f"{h:.0f}°", f"{ht:.0f}°"], ["Shoulder turn", f"{s:.0f}°", f"{st:.0f}°"],
                  ["Separation", f"{s - h:.0f}°", f"{st - ht:.0f}°"]],
    })

    # 3. Transition ---------------------------------------------------------------------------
    k, kt = sep_kept(d), sep_kept(t)
    hs, hst = hand_shift(d), hand_shift(t)
    status = "good" if (k or 0) >= 75 and (hs or 0) < 4.5 else ("bad" if (hs or 0) >= 7 or (k or 100) < 40 else "warn")
    out.append({
        "id": "transition", "title": "Transition: who starts the downswing", "start": "top", "anchor": "p5",
        "annot": "transition",
        "label": {"you": f"{k}% of coil kept · hands {hs:.1f}\" outside" if hs is not None else f"{k}% of coil kept",
                  "ref": f"{kt}% kept · hands {hst:.1f}\""},
        "status": status,
        "theory": "The downswing should start from the ground up. The lead hip begins unwinding while the chest is "
                  "still turned away, so the gap between hips and shoulders holds or even grows for a moment. "
                  "That drops the hands onto the same path they went back on, or slightly inside it. When the "
                  "shoulders fire first, the hands are thrown outside that path: over the top.",
        "you": f"By the time your hands reach shoulder height (P5) you've kept <b>{k}%</b> of your hip–shoulder "
               f"separation, and your hands come down <b>{abs(hs):.1f}\" {'outside' if hs > 0 else 'inside'}</b> "
               "the path they went back on. "
               + ("That's tour-like sequencing." if status == "good" else
                  "Your shoulders unwind faster than your hips, which is what pushes the hands out over the top."
                  if status == "bad" else "The shoulders are a little early; let the lower body start it."),
        "ref": f"{RN} still has <b>{kt}%</b> of the separation at P5, and the hands come down {hst:.1f}\" from "
               "the backswing path (a few inches is normal from this camera angle).",
        "stats": [["Separation kept at P5", f"{k}%", f"{kt}%"], ["Hands vs. backswing path", f"{hs:.1f}\"", f"{hst:.1f}\""]],
    })

    # 4. Hip line ------------------------------------------------------------------------------
    e, et = kv(d, "impact", "rear_hip_fwd"), kv(t, "impact", "rear_hip_fwd")
    status = "good" if e < 1 else ("warn" if e < 2.5 else "bad")
    out.append({
        "id": "hipline", "title": "Hip line: early extension", "start": "p6", "anchor": "impact",
        "annot": "hipline",
        "label": {"you": ("hips held on the line" if status == "good" else "hips moving toward the ball")
                  + f" {fmt_in(e)}", "ref": ("hips on the line " if et < 1 else "hips ") + fmt_in(et)},
        "status": status,
        "theory": "Through impact the hips should rotate open while staying back on the line they started on (the "
                  "dashed line). If they thrust toward the ball instead (early extension), the arms get crowded, "
                  "the chest stands up, and you have to flip the hands to find the ball.",
        "you": f"At impact your rear hip is <b>{fmt_in(e)}</b> from its address line. "
               + ("You're holding the line like a tour player." if status == "good" else
                  "Your pelvis is moving toward the ball instead of turning, which is classic early extension. "
                  "Feel the lead glute stay against a wall behind you through impact."),
        "ref": f"{RN}'s rear hip is <b>{fmt_in(et)}</b> from its address line at impact"
               + (": the pelvis turns but stays on the line." if et < 1 else "."),
        "stats": [["Rear hip at impact", fmt_in(e), fmt_in(et)], ["at the top", fmt_in(kv(d, 'top', 'rear_hip_fwd')),
                                                                  fmt_in(kv(t, 'top', 'rear_hip_fwd'))]],
    })

    # 5. Posture & head at impact --------------------------------------------------------------
    sp0, sp1 = kv(d, "address", "spine_fwd"), kv(d, "impact", "spine_fwd")
    tp0, tp1 = kv(t, "address", "spine_fwd"), kv(t, "impact", "spine_fwd")
    hh, hht = kv(d, "impact", "head_up"), kv(t, "impact", "head_up")
    ch, cht = sp1 - sp0, tp1 - tp0
    status = "good" if ch > -5 else ("warn" if ch > -10 else "bad")
    out.append({
        "id": "posture", "title": "Posture & head at impact", "start": "impact", "anchor": "impact",
        "annot": "posture",
        "label": {"you": ("posture held" if status == "good" else "standing up") + f" · spine {sp1:.0f}° ({ch:+.0f}°)",
                  "ref": f"spine {tp1:.0f}° ({cht:+.0f}°) · head {fmt_in(hht)}"},
        "status": status,
        "theory": "At impact the spine should still be close to its address angle: the chest stays down over the "
                  "ball and the head stays level or drops slightly as the body squats into the ground. Losing "
                  "more than about 5° means you're standing up out of the shot, which leads to thin and heel strikes.",
        "you": f"Your spine bend goes from {sp0:.0f}° at address to <b>{sp1:.0f}° at impact ({ch:+.0f}°)</b>, and your "
               f"head is {fmt_in(hh)} from where it started. "
               + ("That's tour-level posture through the ball." if status == "good" else
                  "You're coming up out of your posture as the hips move toward the ball."),
        "ref": f"{RN}'s spine bend changes <b>{cht:+.0f}°</b> by impact and the head is {fmt_in(hht)} from where it "
               "started" + (": the body squats into the ground instead of standing up." if hht < -1 and cht > -5 else "."),
        "stats": [["Spine bend change", f"{ch:+.0f}°", f"{cht:+.0f}°"], ["Head height", fmt_in(hh), fmt_in(hht)]],
    })

    # 6. Tempo -----------------------------------------------------------------------------------
    r, rt = T["ratio"], Tt["ratio"]
    lo, hi = (1.8, 3.2) if pitch else (2.5, 3.5)
    status = "good" if lo <= r <= hi else "warn"
    sm = d["summary"].get("slowmo", 1) > 1
    out.append({
        "id": "tempo", "title": "Tempo", "start": "finish", "anchor": "finish", "annot": "tempo",
        "label": {"you": f"tempo {r:.1f} : 1", "ref": f"tempo {rt:.1f} : 1"},
        "status": status,
        "theory": "Tempo is the ratio of backswing time to downswing time. Tour players cluster around 3 : 1 on full "
                  "swings (short-game swings closer to 2 : 1). The ratio matters more than the speed. The two "
                  "videos here are synced by swing position, so they always match; the numbers are measured in "
                  "real time.",
        "you": f"Your backswing takes about <b>{T['backswing_s']:.2f} s</b> and your downswing <b>"
               f"{T['downswing_s']:.2f} s</b>: <b>{r:.1f} : 1</b>. "
               + ("That's a good rhythm." if status == "good" else
                  "That's a slow backswing followed by a quick hit from the top. A smoother change of direction "
                  "gives the lower body time to lead." if r > hi else "A slightly longer, smoother backswing would help.")
               + (" (Slow-motion clip, so the seconds are estimates; the ratio isn't affected.)" if sm else ""),
        "ref": f"{RN}: {Tt['backswing_s']:.2f} s back, {Tt['downswing_s']:.2f} s down, <b>{rt:.1f} : 1</b>"
               + (", right in the tour range." if 2.5 <= rt <= 3.5 else "."),
        "stats": [["Ratio", f"{r:.1f} : 1", f"{rt:.1f} : 1"], ["Backswing", f"{T['backswing_s']:.2f} s", f"{Tt['backswing_s']:.2f} s"],
                  ["Downswing", f"{T['downswing_s']:.2f} s", f"{Tt['downswing_s']:.2f} s"]],
        "tempo": {"you": [T["backswing_s"], T["downswing_s"]], "ref": [Tt["backswing_s"], Tt["downswing_s"]]},
    })
    return out


def entry(folder, sid, label, site, work, ref=None, ref_name=None):
    d = load(folder)
    (site / "swings" / sid).mkdir(parents=True, exist_ok=True)
    (site / "swings" / sid / "data.js").write_text((Path(folder) / "data.js").read_text())
    crop = crop_box(d)
    tmp = work / "cache" / f"compare_{sid}.mp4"
    tmp.parent.mkdir(parents=True, exist_ok=True)
    clip = encode_clip(folder, d, crop, tmp)
    fdir = site / "frames" / sid
    if fdir.exists():
        for old in fdir.glob("*.jpg"):
            old.unlink()
    fdir.mkdir(parents=True, exist_ok=True)
    ff = imageio_ffmpeg.get_ffmpeg_exe()
    subprocess.run([ff, "-hide_banner", "-loglevel", "error", "-y", "-i", str(tmp),
                    "-vf", f"scale={FRAME_W}:{FRAME_H}", "-q:v", "5", "-start_number", "0",
                    str(fdir / "%03d.jpg")], check=True)
    n = len(list(fdir.glob("[0-9]*.jpg")))
    assert n == clip["count"], (sid, n, clip["count"])
    # one low-res sprite of every frame: shows the swing after a single request while full frames stream in
    rows = (n + SPRITE_COLS - 1) // SPRITE_COLS
    subprocess.run([ff, "-hide_banner", "-loglevel", "error", "-y", "-framerate", "30",
                    "-start_number", "0", "-i", str(fdir / "%03d.jpg"),
                    "-vf", f"scale={SPRITE_W}:{SPRITE_H},tile={SPRITE_COLS}x{rows}", "-frames:v", "1", "-q:v", "8",
                    str(fdir / "sprite.jpg")], check=True)
    e = {"id": sid, "label": label, "data": f"swings/{sid}/data.js", "frames": f"frames/{sid}/",
         "sprite": {"cols": SPRITE_COLS, "w": SPRITE_W, "h": SPRITE_H}, "crop": crop, "pane": [FRAME_W, FRAME_H],
         **clip}
    if ref is not None:
        e["chapters"] = chapters(d, ref, d["summary"].get("shot") == "pitch", ref_name)
    return e, d


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--you", required=True, help="analyze.py output folder for the golfer's swing")
    ap.add_argument("--ref", required=True, help="analyze.py output folder for the reference swing")
    ap.add_argument("--ref-name", required=True, help='reference golfer as shown on the page, e.g. "Jane Pro"')
    ap.add_argument("--ref-short", help="short name for the table header and text (default: first word of --ref-name)")
    ap.add_argument("--you-label", default="Your swing", help="caption under the golfer's pane")
    ap.add_argument("--site", default="site", help="output folder for the static site")
    ap.add_argument("--work", default="work", help="scratch folder (intermediate clips)")
    a = ap.parse_args()
    site, work = Path(a.site), Path(a.work)
    site.mkdir(parents=True, exist_ok=True)
    short = a.ref_short or a.ref_name.split()[0]
    ref_e, ref_d = entry(a.ref, "ref", a.ref_name, site, work)
    ref_e["short"] = short
    you_e, _ = entry(a.you, "you", a.you_label, site, work, ref=ref_d, ref_name=short)
    data = {"ref": ref_e, "swings": [you_e]}
    (site / "compare-data.js").write_text("window.COMPARE = " + json.dumps(data, ensure_ascii=False) + ";\n")
    for e in (ref_e, you_e):
        size = sum(f.stat().st_size for f in (site / e["frames"]).glob("*.jpg")) / 1e6
        print(f"{e['id']:4s} crop={e['crop']} frames={e['count']} step={e['step']} images={size:.1f} MB")
    for c in you_e["chapters"]:
        print(f"  [{c['status']:>4}] {c['title']}: {c['label']['you']}  |  ref: {c['label']['ref']}")


if __name__ == "__main__":
    main()
