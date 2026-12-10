#!/usr/bin/env python3
"""
Golf swing analyzer (down-the-line camera view).

Runs MediaPipe Pose on every frame of a swing video, then computes:
  - swing phases (address, takeaway, backswing, top, downswing, impact, follow-through, finish)
  - pelvis movement vs. address (toward/away from ball, up/down) + estimated pelvis rotation
  - head height and head position vs. address
  - spine (forward) bend and side bend
  - knee flex, trail elbow, estimated shoulder rotation / X-factor
  - tempo (backswing : downswing)
  - top-to-impact checks (early extension, loss of posture, head dip/rise, over-the-top, etc.)

Writes <out>/data.js, <out>/swing.mp4 (trimmed to the swing, metadata stripped) and <out>/analysis.json.
build_compare.py turns two of these (a swing and a reference) into the comparison site.

Usage:
  python analyze.py VIDEO --out work/out/NAME [--height-in 70] [--handed right] [--shot full|pitch]
                    [--slowmo 8] [--blur x,y,w,h] [--work work]
The MediaPipe pose model (~30 MB) is downloaded into <work>/models on first use.
"""
import argparse
import json
import math
import subprocess
import sys
import urllib.request
from pathlib import Path

import numpy as np

import imageio_ffmpeg
import mediapipe as mp
from mediapipe.tasks.python import BaseOptions
from mediapipe.tasks.python import vision

MODEL_URL = ("https://storage.googleapis.com/mediapipe-models/pose_landmarker/"
             "pose_landmarker_heavy/float16/latest/pose_landmarker_heavy.task")
WORK = Path("work")                      # set from --work in main(): pose cache + model live here
MODEL = WORK / "models" / "pose_landmarker_heavy.task"


def ensure_model():
    if not MODEL.exists():
        MODEL.parent.mkdir(parents=True, exist_ok=True)
        print(f"downloading pose model -> {MODEL}", file=sys.stderr)
        urllib.request.urlretrieve(MODEL_URL, MODEL)

# MediaPipe landmark indices
NOSE, L_EAR, R_EAR = 0, 7, 8
L_SH, R_SH, L_EL, R_EL, L_WR, R_WR = 11, 12, 13, 14, 15, 16
L_HIP, R_HIP, L_KNEE, R_KNEE, L_ANK, R_ANK = 23, 24, 25, 26, 27, 28
L_HEEL, R_HEEL, L_TOE, R_TOE = 29, 30, 31, 32


# ----------------------------------------------------------------------------- video + pose

def probe_fps(path):
    """Frame rate as an exact ffmpeg expression (29.97 -> 30000/1001)."""
    import re
    info = subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-i", str(path)],
                          capture_output=True, text=True).stderr
    m = re.search(r"Video:.*?([\d.]+) fps", info)
    f = float(m.group(1)) if m else 30.0
    for ntsc in (24, 30, 60, 120, 240):
        if abs(f - ntsc * 1000 / 1001) < 0.02:
            return f"{ntsc * 1000}/1001"
    return str(round(f))


def fps_value(expr):
    a, _, b = expr.partition("/")
    return float(a) / float(b or 1)


def probe_size(path):
    ff = imageio_ffmpeg.get_ffmpeg_exe()
    out = subprocess.run([ff, "-hide_banner", "-i", str(path)], capture_output=True, text=True).stderr
    import re
    m = re.search(r"Video:.*?(\d{3,5})x(\d{3,5})", out)
    w, h = int(m.group(1)), int(m.group(2))
    rot = re.search(r"rotation of (-?[\d.]+)", out)
    if rot and abs(float(rot.group(1))) % 180 == 90:
        w, h = h, w
    return w, h


def iter_frames(path, w, h, fps_expr):
    ff = imageio_ffmpeg.get_ffmpeg_exe()
    cmd = [ff, "-hide_banner", "-loglevel", "error", "-i", str(path),
           "-vf", f"fps={fps_expr}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE)
    n = w * h * 3
    while True:
        buf = p.stdout.read(n)
        if len(buf) < n:
            break
        yield np.frombuffer(buf, np.uint8).reshape(h, w, 3)
    p.wait()


def run_pose(path):
    w, h = probe_size(path)
    opts = vision.PoseLandmarkerOptions(
        base_options=BaseOptions(model_asset_path=str(ensure_model() or MODEL)),
        running_mode=vision.RunningMode.VIDEO,
        num_poses=1,
        min_pose_detection_confidence=0.5,
        min_pose_presence_confidence=0.5,
        min_tracking_confidence=0.5,
    )
    fps_expr = probe_fps(path)
    fps = fps_value(fps_expr)
    img_pts, world_pts, vis = [], [], []
    with vision.PoseLandmarker.create_from_options(opts) as lm:
        for i, frame in enumerate(iter_frames(path, w, h, fps_expr)):
            ts = int(round(i * 1000 / fps))
            res = lm.detect_for_video(mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(frame)), ts)
            if res.pose_landmarks:
                L = res.pose_landmarks[0]
                W = res.pose_world_landmarks[0]
                img_pts.append([[p.x * w, p.y * h] for p in L])
                world_pts.append([[p.x, p.y, p.z] for p in W])
                vis.append([p.visibility for p in L])
            else:
                img_pts.append([[np.nan, np.nan]] * 33)
                world_pts.append([[np.nan] * 3] * 33)
                vis.append([0.0] * 33)
            if i % 30 == 0:
                print(f"  pose frame {i}", file=sys.stderr)
    return np.array(img_pts, float), np.array(world_pts, float), np.array(vis, float), w, h, fps


def camera_motion(path, img, w, h, work_w=360):
    """Per-frame camera translation (full-res px, relative to frame 0) from background features.

    Handheld phone clips pan/tilt during the swing; without this, a camera tilt reads as the golfer's
    head or hips moving. Features are tracked frame to frame (Lucas-Kanade) outside the golfer + club
    area, and the median displacement is accumulated. On a tripod this stays ~0."""
    import cv2
    s = work_w / w
    ww, hh = work_w, int(round(h * s)) // 2 * 2
    ff = imageio_ffmpeg.get_ffmpeg_exe()
    cmd = [ff, "-hide_banner", "-loglevel", "error", "-i", str(path),
           "-vf", f"fps={probe_fps(path)},scale={ww}:{hh}", "-f", "rawvideo", "-pix_fmt", "gray", "-"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE)
    N = len(img)
    cum = np.zeros((N, 2))
    prev = None

    def golfer_mask(i):
        m = np.full((hh, ww), 255, np.uint8)
        pts = img[i] * s
        ok = np.isfinite(pts).all(1)
        if ok.sum() < 5:
            return m
        x0, y0 = pts[ok].min(0)
        x1, y1 = pts[ok].max(0)
        bh = y1 - y0
        # margin for the hands and club near the body; the median ignores the few club points left over
        x0, x1 = x0 - 0.2 * bh, x1 + 0.2 * bh
        y0, y1 = y0 - 0.25 * bh, y1 + 0.05 * bh
        m[max(0, int(y0)):int(min(hh, y1)), max(0, int(x0)):int(min(ww, x1))] = 0
        return m

    for i in range(N):
        buf = proc.stdout.read(ww * hh)
        if len(buf) < ww * hh:
            break
        g = np.frombuffer(buf, np.uint8).reshape(hh, ww)
        if prev is not None:
            p0 = cv2.goodFeaturesToTrack(prev, 400, 0.01, 6, mask=golfer_mask(i - 1))
            d = np.zeros(2)
            if p0 is not None and len(p0) >= 12:
                p1, st, _ = cv2.calcOpticalFlowPyrLK(prev, g, p0, None, winSize=(21, 21), maxLevel=3)
                good = st.ravel() == 1
                if good.sum() >= 12:
                    d = np.median((p1 - p0).reshape(-1, 2)[good], axis=0)
            cum[i] = cum[i - 1] + d / s
        prev = g
    proc.stdout.close()
    proc.wait()
    return cum


def make_web_video(src, dst, fps_expr, start=0, end=None, width=720, blur=()):
    """Transcode to browser-friendly H.264 at a constant frame rate matching the pose frames.
    iPhone HDR (HLG/PQ) clips are tone-mapped to SDR so they don't look washed out."""
    ff = imageio_ffmpeg.get_ffmpeg_exe()
    info = subprocess.run([ff, "-hide_banner", "-i", str(src)], capture_output=True, text=True).stderr
    hdr = "arib-std-b67" in info or "smpte2084" in info
    vf = (f"zscale=t=linear:npl=203,format=gbrpf32le,zscale=p=bt709,tonemap=hable:desat=0,"
          f"zscale=t=bt709:m=bt709:r=tv,format=yuv420p,scale={width}:-2" if hdr
          else f"scale={width}:-2,format=yuv420p")
    # resample to CFR first so frame numbers match the pose frames, then cut [start, end)
    vf = f"fps={fps_expr}," + (f"trim=start_frame={start}" + (f":end_frame={end}" if end else "") +
                               ",setpts=PTS-STARTPTS," if start or end else "") + vf
    # optional privacy blur boxes (x,y,w,h in output-video pixels), e.g. names on a simulator screen
    graph = f"[0:v]{vf}[v0]"
    for i, (bx, by, bw, bh) in enumerate(blur):
        graph += (f";[v{i}]split[m{i}][c{i}];[c{i}]crop={bw}:{bh}:{bx}:{by},boxblur=16:3[b{i}]"
                  f";[m{i}][b{i}]overlay={bx}:{by}[v{i + 1}]")
    subprocess.run([ff, "-hide_banner", "-loglevel", "error", "-y", "-i", str(src), "-an",
                    "-filter_complex", graph, "-map", f"[v{len(blur)}]",
                    "-c:v", "libx264", "-crf", "18", "-preset", "medium", "-fps_mode", "cfr",
                    "-map_metadata", "-1", "-movflags", "+faststart", str(dst)], check=True)


# ----------------------------------------------------------------------------- signal helpers

def fill_nans(a):
    """Linear-interpolate NaNs along axis 0 for every column."""
    a = a.copy()
    flat = a.reshape(a.shape[0], -1)
    idx = np.arange(len(flat))
    for c in range(flat.shape[1]):
        col = flat[:, c]
        ok = ~np.isnan(col)
        if ok.sum() >= 2:
            flat[:, c] = np.interp(idx, idx[ok], col[ok])
    return flat.reshape(a.shape)


def smooth(a, win=5):
    """Centered moving average (odd window) along axis 0, edge-padded."""
    if win <= 1:
        return a
    k = win // 2
    pad = np.concatenate([np.repeat(a[:1], k, 0), a, np.repeat(a[-1:], k, 0)], 0)
    out = np.zeros_like(a)
    for i in range(win):
        out += pad[i:i + len(a)]
    return out / win


def angle_3pt(a, b, c):
    """Angle at b (degrees) for arrays of 2D points shaped (N,2)."""
    v1, v2 = a - b, c - b
    cos = np.sum(v1 * v2, -1) / (np.linalg.norm(v1, axis=-1) * np.linalg.norm(v2, axis=-1) + 1e-9)
    return np.degrees(np.arccos(np.clip(cos, -1, 1)))


def unwrap_deg(a):
    return np.degrees(np.unwrap(np.radians(a)))


# ----------------------------------------------------------------------------- analysis

def analyze(img, world, vis, w, h, fps, height_in, handed, shot="full", slowmo=1.0):
    video_fps = fps
    fps = fps * slowmo   # real-time frames per second (slow-motion clips play slower than they were shot)
    N = len(img)
    img = smooth(fill_nans(img), 3)
    world = smooth(fill_nans(world), 5)

    # Lead/trail sides (right-handed golfer: lead = left)
    if handed == "right":
        LEAD_SH, TRAIL_SH, LEAD_HIP, TRAIL_HIP = L_SH, R_SH, L_HIP, R_HIP
        LEAD_KNEE, TRAIL_KNEE, LEAD_ANK, TRAIL_ANK = L_KNEE, R_KNEE, L_ANK, R_ANK
        LEAD_EL, TRAIL_EL, LEAD_WR, TRAIL_WR = L_EL, R_EL, L_WR, R_WR
    else:
        LEAD_SH, TRAIL_SH, LEAD_HIP, TRAIL_HIP = R_SH, L_SH, R_HIP, L_HIP
        LEAD_KNEE, TRAIL_KNEE, LEAD_ANK, TRAIL_ANK = R_KNEE, L_KNEE, R_ANK, L_ANK
        LEAD_EL, TRAIL_EL, LEAD_WR, TRAIL_WR = R_EL, L_EL, R_WR, L_WR

    P = lambda i: img[:, i, :]
    mid = lambda a, b: (P(a) + P(b)) / 2
    pelvis = mid(L_HIP, R_HIP)
    shoulders = mid(L_SH, R_SH)
    head = (P(NOSE) + P(L_EAR) + P(R_EAR)) / 3
    hands = mid(L_WR, R_WR)
    ankles = mid(L_ANK, R_ANK)

    # ---- which way is the ball? (DTL: the golfer faces the ball; nose is ahead of ears)
    ear_mid = mid(L_EAR, R_EAR)
    toward_ball = np.sign(np.nanmedian((P(NOSE) - ear_mid)[:15, 0])) or 1.0

    # ---- hand speed for phase detection
    hv = np.linalg.norm(np.diff(hands, axis=0, prepend=hands[:1]), axis=1)  # px / frame
    hv_s = smooth(hv[:, None], 3)[:, 0]

    # ---- phase detection from the hand trajectory (works for real-time and slow-motion clips)
    # 1) Find the swing: first frame where the hands rise well above where they were
    #    in the opening frames (> 70% of torso length, which ignores waggles).
    torso0 = float(np.median(np.linalg.norm(shoulders[:10] - pelvis[:10], axis=1)))
    hy = smooth(hands[:, 1:2], max(3, int(round(slowmo)) | 1))[:, 0]   # smoothed hand height (px, down = +)
    y_ref = float(np.median(hy[:10]))
    rise_idx = next((i for i in range(N) if hy[i] < y_ref - 0.7 * torso0), N // 3)

    # 2) Address = the stillest window before that rise.
    wlen = max(8, int(8 * slowmo))
    best, addr_end = 1e9, 0
    for s in range(0, max(1, rise_idx - wlen)):
        m = hv_s[s:s + wlen].mean()
        if m < best:
            best, addr_end = m, s + wlen - 1
    # 3) Takeaway = last frame before the rise where the hands are still at their address position
    #    (displacement-based, so a slow takeaway in slow-motion footage is still caught).
    thr = max(best * 3, torso0 * 0.01 / slowmo)
    hs2 = smooth(hands, max(3, int(round(slowmo)) | 1))
    home = hs2[max(0, addr_end - wlen + 1):addr_end + 1].mean(0)
    takeaway = addr_end
    for i in range(rise_idx, addr_end - 1, -1):
        if np.linalg.norm(hs2[i] - home) < 0.05 * torso0:
            takeaway = i
            break
    addr_frames = list(range(max(0, takeaway - wlen), takeaway + 1))
    A = lambda arr: np.mean(arr[addr_frames], axis=0)
    addr_hands = A(hands)
    addr_y = float(addr_hands[1])

    # 4) Downswing = first frame (after the rise) where the hands have come back down at least
    #    halfway from their highest point toward address height.
    ymin, down = hy[rise_idx], None
    for i in range(rise_idx, N):
        ymin = min(ymin, hy[i])
        if ymin < addr_y - 0.8 * torso0 and hy[i] > ymin + 0.5 * (addr_y - ymin):
            down = i
            break
    if down is None:
        down = rise_idx + int(np.argmin(hy[rise_idx:]))

    # 5) Impact = lowest hand point after the downswing starts, before the hands climb into the
    #    follow-through (they rise > 30% of torso above that low point).
    runmax, impact = hy[down], down
    for i in range(down, N):
        if hy[i] > runmax:
            runmax, impact = hy[i], i
        elif hy[i] < runmax - 0.3 * torso0:
            break

    # 6) Top = plateau of highest hands between takeaway and the downswing.
    #    top_reached = hands arrive at the top; top = last frame before they start down (transition).
    seg = range(takeaway, down)
    y_top = min(hy[i] for i in seg)
    tol = 0.08 * torso0
    plateau = [i for i in seg if hy[i] <= y_top + tol]
    top_reached, top = plateau[0], plateau[-1]

    # 7) Finish = hands at their high point after impact, once they've settled.
    after = range(impact + 3, min(N, impact + int(40 * slowmo)))
    hi = min(after, key=lambda i: hy[i]) if len(after) else impact
    finish = next((i for i in range(hi, min(N, hi + int(20 * slowmo))) if hv_s[i] < thr * 1.5), hi)

    # Intermediate positions (hand-height based, like P2/P3/P5/P6 checkpoints)
    hip_y_addr = A(pelvis)[1]
    sh_y_addr = A(shoulders)[1]

    def first_cross(rng, level):
        for i in rng:
            if hands[i, 1] <= level:
                return i
        return None

    def first_drop(rng, level):
        for i in rng:
            if hands[i, 1] >= level:
                return i
        return None

    p2 = first_cross(range(takeaway, top + 1), hip_y_addr)            # hands at hip height, backswing
    p3 = first_cross(range(takeaway, top + 1), sh_y_addr)             # hands at shoulder height, backswing
    p5 = first_drop(range(top, impact + 1), sh_y_addr)                # hands at shoulder height, downswing
    p6 = first_drop(range(top, impact + 1), hip_y_addr)               # hands at hip height, downswing

    # ---- scale: pixels -> inches. Torso (shoulder mid -> hip mid) is ~0.30 of standing height.
    torso_px = np.linalg.norm(A(shoulders) - A(pelvis))
    px_per_in = torso_px / (0.30 * height_in)

    # ---- metrics (positive "toward_ball" = moving toward the ball, positive "up" = rising)
    def dx_ball(arr):
        return (arr[:, 0] - A(arr)[0]) * toward_ball / px_per_in

    def dy_up(arr):
        return -(arr[:, 1] - A(arr)[1]) / px_per_in

    # Rear of pelvis ("tush line"): the hip landmark that sits farthest away from the ball
    hips_x = np.stack([P(L_HIP)[:, 0], P(R_HIP)[:, 0]], 1)
    rear_hip_x = hips_x.min(1) if toward_ball > 0 else hips_x.max(1)

    pelvis_fwd = dx_ball(pelvis)
    pelvis_up = dy_up(pelvis)
    rear_hip_fwd = (rear_hip_x - rear_hip_x[addr_frames].mean()) * toward_ball / px_per_in
    head_up = dy_up(head)
    head_fwd = dx_ball(head)

    # Spine forward bend: angle of pelvis->shoulders from vertical, in the image (DTL ≈ sagittal plane)
    sv = shoulders - pelvis
    spine_fwd = np.degrees(np.arctan2(sv[:, 0] * toward_ball, -sv[:, 1]))
    # Side bend from 3D world landmarks (lean of the spine toward trail side, in the frontal plane)
    W = lambda i: world[:, i, :]
    wpel = (W(L_HIP) + W(R_HIP)) / 2
    wsh = (W(L_SH) + W(R_SH)) / 2

    # Rotations from 3D world landmarks: yaw of hip/shoulder line in the ground (x-z) plane
    def yaw(a, b):
        v = W(a) - W(b)
        return unwrap_deg(np.degrees(np.arctan2(v[:, 2], v[:, 0])))

    hip_yaw = yaw(LEAD_HIP, TRAIL_HIP)
    sh_yaw = yaw(LEAD_SH, TRAIL_SH)
    hip_rot = hip_yaw - hip_yaw[addr_frames].mean()
    sh_rot = sh_yaw - sh_yaw[addr_frames].mean()
    # orient so backswing turn is positive
    if sh_rot[top] < 0:
        hip_rot, sh_rot = -hip_rot, -sh_rot
    xfactor = sh_rot - hip_rot

    # Joint angles from MediaPipe's 3D world landmarks: 2D projections of limbs that point at the
    # camera (e.g. the trail forearm at the top) are badly foreshortened.
    trail_knee = angle_3pt(W(TRAIL_HIP), W(TRAIL_KNEE), W(TRAIL_ANK))
    lead_knee = angle_3pt(W(LEAD_HIP), W(LEAD_KNEE), W(LEAD_ANK))
    trail_elbow = angle_3pt(W(TRAIL_SH), W(TRAIL_EL), W(TRAIL_WR))
    lead_elbow = angle_3pt(W(LEAD_SH), W(LEAD_EL), W(LEAD_WR))
    # knee flex = 180 - angle
    trail_knee_flex, lead_knee_flex = 180 - trail_knee, 180 - lead_knee

    hand_speed = hv * fps / px_per_in * 0.0568182  # in/s -> mph (1 in/s = 0.0568 mph)

    # angular velocities (deg/s) for sequencing
    hip_av = np.gradient(smooth(hip_rot[:, None], 3)[:, 0]) * fps
    sh_av = np.gradient(smooth(sh_rot[:, None], 3)[:, 0]) * fps

    # ---- phases per frame: list of (name, start_frame); each phase runs until the next starts
    bs_start = p2 if p2 and p2 < top_reached else min(takeaway + 4, top_reached)
    phase_marks = [
        ("Address", 0), ("Takeaway", takeaway), ("Backswing", bs_start),
        ("Top", top_reached), ("Downswing", top + 1), ("Impact", impact),
        ("Follow-through", impact + 1), ("Finish", finish), ("After swing", min(N - 1, finish + int(25 * slowmo))),
    ]
    phase_of = []
    for i in range(N):
        name = "Address"
        for nm, f in phase_marks:
            if i >= f:
                name = nm
        phase_of.append(name)

    key = {"address": takeaway, "takeaway": takeaway, "p2": p2, "p3": p3, "top_reached": top_reached,
           "top": top, "p5": p5, "p6": p6, "impact": impact, "finish": finish}

    # ---- tempo (top = transition, i.e. the last frame before the hands start down)
    back_f, down_f = top - takeaway, impact - top
    tempo = {
        "backswing_frames": back_f, "downswing_frames": down_f,
        "backswing_s": round(back_f / fps, 3), "downswing_s": round(down_f / fps, 3),
        "ratio": round(back_f / down_f, 2) if down_f else None,
        "pause_frames": top - top_reached, "pause_s": round((top - top_reached) / fps, 3),
        "motion_backswing_s": round((top_reached - takeaway) / fps, 3),
        "total_s": round((impact - takeaway) / fps, 3),
        "frame_ms": round(1000 / fps, 1),
    }

    def at(arr, f):
        return None if f is None else round(float(arr[f]), 1)

    def rng(arr, a, b):
        seg = arr[a:b + 1]
        return round(float(seg.min()), 1), round(float(seg.max()), 1)

    # ---- checks (top -> impact focus, plus setup/backswing context)
    checks = []

    def add(cid, title, status, value, detail, frame=None, metric=None):
        checks.append({"id": cid, "title": title, "status": status, "value": value,
                       "detail": detail, "frame": frame, "metric": metric})

    # Early extension: pelvis / rear hip move toward ball from address to impact
    ee = float(rear_hip_fwd[impact])
    ee_top = float(rear_hip_fwd[top])
    st = "good" if ee < 1.0 else ("warn" if ee < 2.5 else "bad")
    add("early_ext", "Early extension (hips toward ball)", st,
        f"{ee:+.1f} in at impact (top: {ee_top:+.1f} in)",
        "Measures how far the rear of your pelvis (the “tush line”) moves toward the ball from address. "
        "Good players keep it on or behind the line through impact (≤ ~1 in). Moving toward the ball "
        "crowds the arms, forces you to stand up, and leads to blocks/flips.",
        impact, "rear_hip_fwd")

    # Loss of posture / spine angle change
    sp_addr = float(np.mean(spine_fwd[addr_frames]))
    sp_top, sp_imp = float(spine_fwd[top]), float(spine_fwd[impact])
    d_imp = sp_imp - sp_addr
    st = "good" if d_imp > -5 else ("warn" if d_imp > -10 else "bad")
    add("posture", "Spine angle held (loss of posture)", st,
        f"{sp_addr:.0f}° address → {sp_top:.0f}° top → {sp_imp:.0f}° impact ({d_imp:+.0f}°)",
        "Forward bend of the torso measured pelvis→shoulders vs. vertical. Losing more than ~5–8° by "
        "impact means you're standing up out of the shot. Note: some reduction is normal as the "
        "shoulders tilt and open into impact.", impact, "spine_fwd")

    # Head height
    hu_top, hu_imp = float(head_up[top]), float(head_up[impact])
    hu_min = float(head_up[top:impact + 1].min())
    worst = hu_imp if abs(hu_imp) > abs(hu_min) else hu_min
    st = "good" if abs(hu_imp) < 1.5 and abs(hu_min) < 2 else ("warn" if abs(worst) < 3 else "bad")
    add("head_height", "Head height vs. address", st,
        f"{hu_top:+.1f} in at top, {hu_imp:+.1f} in at impact (lowest in downswing {hu_min:+.1f} in)",
        "A small dip (1–2 in) in transition is common in good players. Rising at impact goes with early "
        "extension/standing up; a big drop goes with hitting fat or a stalled turn.", impact, "head_up")

    # Head toward/away from ball
    hf_imp = float(head_fwd[impact])
    st = "good" if abs(hf_imp) < 1.5 else ("warn" if abs(hf_imp) < 3 else "bad")
    add("head_depth", "Head toward/away from ball", st,
        f"{hf_imp:+.1f} in at impact ({'toward' if hf_imp > 0 else 'away from'} the ball)",
        "Head moving toward the ball through the downswing usually pairs with hips moving toward the ball "
        "(early extension). Moving away can mean you're backing up / hanging back.", impact, "head_fwd")

    # Pelvis height (squat / stand up)
    pu_imp = float(pelvis_up[impact])
    pu_min = float(pelvis_up[top:impact + 1].min())
    add("pelvis_height", "Pelvis height (squat & push)", "info",
        f"low point {pu_min:+.1f} in in transition, {pu_imp:+.1f} in at impact",
        "Good players often squat slightly in transition then push up through impact (using the ground). "
        "Rising early with the hips moving toward the ball is the problem pattern.", impact, "pelvis_up")

    # Over the top: compare hand path in downswing vs backswing at shoulder and hip height
    def hand_x_at_level(rng_, level, rising):
        for i in rng_:
            y0, y1 = hands[i - 1, 1], hands[i, 1]
            if (rising and y0 > level >= y1) or (not rising and y0 < level <= y1):
                t = (level - y0) / (y1 - y0 + 1e-9)
                return hands[i - 1, 0] + t * (hands[i, 0] - hands[i - 1, 0])
        return None

    level = (sh_y_addr + hip_y_addr) / 2
    bx = hand_x_at_level(range(takeaway + 1, top + 1), level, True)
    dx = hand_x_at_level(range(top + 1, impact + 1), level, False)
    if bx is not None and dx is not None:
        shift = (dx - bx) * toward_ball / px_per_in
        # calibrated on a tour-pro DTL benchmark, which reads ~3.5 in with this measure
        st = "good" if shift <= 4.5 else ("warn" if shift < 7 else "bad")
        add("hand_path", "Hand path in transition (over-the-top check)", st,
            f"downswing hands {abs(shift):.1f} in {'outside (toward ball)' if shift > 0 else 'inside (closer to body)'} vs. backswing at mid-torso height",
            "From down-the-line, hands that return outside/above their backswing path in the downswing are the "
            "classic over-the-top move (out-to-in path, pulls/slices). A few inches is normal with this "
            "measure (a tour benchmark reads ~3.5 in); 7+ in is a clear over-the-top move.",
            p5 if p5 else top + 1, "hands_path")

    # Trail knee in backswing
    tk_addr = float(np.mean(trail_knee_flex[addr_frames]))
    tk_top = float(trail_knee_flex[top])
    lost = tk_addr - tk_top
    st = "good" if lost < 10 else ("warn" if lost < 18 else "bad")
    add("trail_knee", "Trail knee flex in backswing", st,
        f"{tk_addr:.0f}° at address → {tk_top:.0f}° at top",
        "Some straightening of the trail leg helps the hips turn; losing most of the flex can lead to "
        "a reverse pivot. (3D estimate — approximate.)", top, "trail_knee_flex")

    # Lead knee at impact (posting up)
    lk_addr = float(np.mean(lead_knee_flex[addr_frames]))
    lk_imp = float(lead_knee_flex[impact])
    add("lead_knee", "Lead leg at impact", "info",
        f"{lk_addr:.0f}° flex at address → {lk_imp:.0f}° at impact",
        "Lead leg straightening through impact is a normal way to push off the ground and slow the pelvis "
        "so the club can release. On short pitches the lead knee usually stays softer. (3D estimate.)", impact, "lead_knee_flex")

    # Trail elbow at top
    te_top = float(trail_elbow[top])
    st = "good" if 60 <= te_top <= 110 else "warn"
    add("trail_elbow", "Trail elbow at the top", st,
        f"{te_top:.0f}°",
        "Roughly 90° at the top is the classic structure. Much more open can mean a flying/disconnected "
        "elbow; much more folded (< ~60°) usually means the arms collapsed / overswing. (3D estimate.)", top, "trail_elbow")

    # Rotation / X-factor (3D estimate)
    add("turn", "Turn at the top (3D estimate)", "info",
        f"shoulders ~{sh_rot[top]:.0f}°, hips ~{hip_rot[top]:.0f}°, separation ~{xfactor[top]:.0f}°",
        "Estimated from MediaPipe's 3D landmarks, which are rough from a single camera. " + (
            "Typical full swing: shoulders ~85–100°, hips ~40–50°." if shot == "full" else
            "For a pitch, the turn should match the length of the arm swing; roughly 2:1 shoulders:hips "
            "with quiet hips is typical."), top, "sh_rot")

    hip_open_imp, sh_open_imp = -float(hip_rot[impact]), -float(sh_rot[impact])
    oc = lambda v: f"~{abs(v):.0f}\u00b0 {'open' if v >= 0 else 'closed'}"
    add("impact_open", "Hips/shoulders at impact (3D estimate, low reliability)", "info",
        f"hips {oc(hip_open_imp)}, shoulders {oc(sh_open_imp)} (vs. address)",
        "Low reliability: from a single down-the-line camera the 3D model badly under-reads rotation at impact "
        "(a tour benchmark whose hips are ~40\u00b0 open reads about square). Use it only to compare swings filmed "
        "the same way, not against tour numbers.", impact, "hip_rot")

    # Sequencing in transition: do the hips lead (separation held/grows) or do the shoulders
    # unwind first (separation collapses early)?
    x_top = float(xfactor[top])
    chk = p5 if p5 is not None else min(impact, top + max(2, (impact - top) // 2))
    x_mid = float(xfactor[chk])
    keep = x_mid / x_top if abs(x_top) > 3 else 1.0
    hip_un = float(hip_rot[top] - hip_rot[chk])
    sh_un = float(sh_rot[top] - sh_rot[chk])
    st = "good" if keep >= 0.75 else ("warn" if keep >= 0.4 else "bad")
    add("sequence", "Transition sequence (hips lead?)", st,
        f"separation {x_top:.0f}\u00b0 at top \u2192 {x_mid:.0f}\u00b0 at P5 ({keep * 100:.0f}% kept); "
        f"shoulders unwound {sh_un:.0f}\u00b0 vs hips {hip_un:.0f}\u00b0",
        "In efficient downswings the pelvis starts unwinding first, so hip\u2013shoulder separation holds or briefly "
        "grows in transition. When the shoulders unwind faster than the hips, separation collapses early. That "
        "upper-body-first move usually pushes the hands outside (over the top). 3D rotation estimate \u2014 approximate.",
        chk, "xfactor")

    # Tempo
    r = tempo["ratio"]
    lo, hi_ = (2.5, 3.5) if shot == "full" else (1.8, 3.2)
    st = "good" if r and lo <= r <= hi_ else "warn"
    add("tempo", "Tempo (backswing : downswing)", st,
        f"{r}:1  ({tempo['backswing_s']:.2f}s back incl. {tempo['pause_s']:.2f}s pause at top, {tempo['downswing_s']:.2f}s down)",
        ("Most tour players are close to 3:1 on full swings (e.g. ~0.75s back / 0.25s down). " if shot == "full" else
         "Short-game tempo tends to sit closer to 2:1 with no pause at the top. ") + (
            f"Each frame is {1000 / fps:.0f} ms of real time, so times are accurate to about \u00b11 frame." if slowmo == 1 else
            f"This clip is slow motion; times assume it was shot at {fps:.0f} fps ({slowmo:g}\u00d7 slowdown), so treat "
            "the seconds as estimates. The ratio doesn't depend on that assumption."), top, None)

    # ---- per-frame series for the site
    def r1(a):
        return [None if not np.isfinite(v) else round(float(v), 2) for v in a]

    series = {
        "pelvis_fwd": r1(pelvis_fwd), "rear_hip_fwd": r1(rear_hip_fwd), "pelvis_up": r1(pelvis_up),
        "head_up": r1(head_up), "head_fwd": r1(head_fwd),
        "spine_fwd": r1(spine_fwd),
        "hip_rot": r1(hip_rot), "sh_rot": r1(sh_rot), "xfactor": r1(xfactor),
        "trail_knee_flex": r1(trail_knee_flex), "lead_knee_flex": r1(lead_knee_flex),
        "trail_elbow": r1(trail_elbow), "lead_elbow": r1(lead_elbow),
        "hand_speed": r1(smooth(hand_speed[:, None], 3)[:, 0]),
        "hand_height": r1(dy_up(hands)),
    }

    address_ref = {
        "head": A(head).round(1).tolist(),
        "head_radius": round(float(np.linalg.norm(P(L_EAR)[addr_frames].mean(0) - P(R_EAR)[addr_frames].mean(0))) * 0.5 + 0.06 * torso_px, 1),
        "pelvis": A(pelvis).round(1).tolist(),
        "shoulders": A(shoulders).round(1).tolist(),
        "rear_hip_x": round(float(rear_hip_x[addr_frames].mean()), 1),
        "hands": addr_hands.round(1).tolist(),
        "ankles": A(ankles).round(1).tolist(),
    }

    summary = {
        "frames": N, "fps": round(video_fps, 3), "slowmo": slowmo, "width": w, "height": h,
        "handed": handed, "height_in": height_in, "shot": shot, "px_per_in": round(px_per_in, 3),
        "toward_ball": int(toward_ball), "key": key, "tempo": tempo,
        "phase_marks": phase_marks, "phase": phase_of, "address_ref": address_ref,
        "keyvals": {
            nm: {k: at(series_v, f) for k, series_v in [
                ("spine_fwd", spine_fwd), ("rear_hip_fwd", rear_hip_fwd), ("pelvis_fwd", pelvis_fwd),
                ("pelvis_up", pelvis_up), ("head_up", head_up), ("head_fwd", head_fwd),
                ("hip_rot", hip_rot), ("sh_rot", sh_rot), ("xfactor", xfactor),
                ("trail_knee_flex", trail_knee_flex), ("lead_knee_flex", lead_knee_flex),
                ("trail_elbow", trail_elbow), ("lead_elbow", lead_elbow)]}
            for nm, f in [("address", takeaway), ("p2", p2), ("p3", p3), ("top", top),
                          ("p5", p5), ("p6", p6), ("impact", impact), ("finish", finish)]
            if f is not None
        },
        "checks": checks,
    }
    lms = [[[round(float(x), 1), round(float(y), 1)] for x, y in fr] for fr in img]
    return summary, series, lms, [[round(float(v), 2) for v in fr] for fr in vis]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("video")
    ap.add_argument("--height-in", type=float, default=70, help="golfer height in inches (for px->inch scale)")
    ap.add_argument("--handed", choices=["right", "left"], default="right")
    ap.add_argument("--shot", choices=["full", "pitch"], default="full", help="benchmarks to compare against")
    ap.add_argument("--slowmo", type=float, default=1.0,
                    help="slow-motion factor baked into the clip (e.g. 4 for 120 fps or 8 for 240 fps played at 30)")
    ap.add_argument("--blur", action="append", default=[],
                    help="x,y,w,h box (in the 720-wide output video) to blur, e.g. names on a sim screen; repeatable")
    ap.add_argument("--out", required=True, help="folder for swing.mp4 + data.js, e.g. work/out/me")
    ap.add_argument("--work", default="work", help="folder for the pose cache and the model (default ./work)")
    ap.add_argument("--no-stabilize", action="store_true", help="skip camera-motion compensation")
    ap.add_argument("--no-trim", action="store_true", help="keep the whole clip instead of just the swing")
    args = ap.parse_args()

    global WORK, MODEL
    WORK = Path(args.work)
    MODEL = WORK / "models" / "pose_landmarker_heavy.task"
    video = Path(args.video)
    cache = WORK / "cache" / f"{video.stem}.npz"
    cache.parent.mkdir(parents=True, exist_ok=True)
    if cache.exists() and cache.stat().st_mtime > video.stat().st_mtime:
        d = np.load(cache)
        img, world, vis = d["img"], d["world"], d["vis"]
        w, h, fps = int(d["w"]), int(d["h"]), float(d["fps"])
        print("using cached pose", file=sys.stderr)
    else:
        img, world, vis, w, h, fps = run_pose(video)
        np.savez(cache, img=img, world=world, vis=vis, w=w, h=h, fps=fps)

    cam_file = WORK / "cache" / f"{video.stem}_cam.npy"
    if cam_file.exists() and cam_file.stat().st_mtime > cache.stat().st_mtime:
        cam = np.load(cam_file)
    else:
        print("estimating camera motion...", file=sys.stderr)
        cam = camera_motion(video, img, w, h)
        np.save(cam_file, cam)
    if args.no_stabilize:
        cam = np.zeros_like(cam)
    # measure the golfer in a camera-fixed frame: landmarks minus camera motion
    img_stab = img - cam[:, None, :]

    run = lambda a, b: analyze(img_stab[a:b], world[a:b], vis[a:b], w, h, fps, args.height_in, args.handed, args.shot, args.slowmo)
    start, end = 0, len(img)
    summary, series, lms, vis_l = run(start, end)
    if not args.no_trim:
        # keep ~2 s before the takeaway and ~1.5 s after the finish, then re-analyze that window
        k = summary["key"]
        start = max(0, k["takeaway"] - int(2 * fps))           # video seconds, not real time
        end = min(len(img), k["finish"] + int(1.5 * fps))
        if (start, end) != (0, len(img)):
            summary, series, lms, vis_l = run(start, end)
    summary["source"] = {"file": video.name, "start_frame": start, "end_frame": end}
    # Viewer draws on the raw video: landmarks go back into video coordinates, and `cam` lets it move
    # the address reference lines / hand path with the camera.
    c = cam[start:end]   # absolute: stabilized coords + cam[i] = video coords of frame i
    summary["cam"] = [[round(float(x), 1), round(float(y), 1)] for x, y in c]
    summary["cam_max_px"] = round(float(np.abs(c - c[0]).max()), 1)
    lms = [[[round(x + c[i][0], 1), round(y + c[i][1], 1)] for x, y in fr] for i, fr in enumerate(lms)]

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    data = {"summary": summary, "series": series, "landmarks": lms, "visibility": vis_l}
    web = out / "swing.mp4"
    meta = out / ".source"
    blur = [tuple(int(v) for v in b.split(",")) for b in args.blur]
    stamp = f"{video.resolve()}|{video.stat().st_mtime}|{start}|{end}|{blur}"
    if not web.exists() or not meta.exists() or meta.read_text() != stamp:
        print("transcoding video for the site...", file=sys.stderr)
        make_web_video(video, web, probe_fps(video), start, end, blur=blur)
        meta.write_text(stamp)
    (out / "data.js").write_text("window.SWING = " + json.dumps(data, separators=(",", ":")) + ";\n")
    (out / "analysis.json").write_text(json.dumps({"summary": {k: v for k, v in summary.items() if k != "phase"}}, indent=2))
    s = summary
    print(json.dumps({"key": s["key"], "tempo": s["tempo"], "source": s["source"]}, indent=1))
    for c in s["checks"]:
        print(f"[{c['status']:>4}] {c['title']}: {c['value']}")


if __name__ == "__main__":
    main()
