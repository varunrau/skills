#!/usr/bin/env python3
"""
Contact sheet of the detected key positions, with the pose skeleton drawn on, for checking by eye that the
phases (takeaway, top, impact...) and the tracking are right before building the page.

Usage: python keyframes.py work/out/me keyframes.jpg
Then open keyframes.jpg. Each tile is labelled with the phase and its frame number in swing.mp4.
"""
import json
import sys
from pathlib import Path

import cv2
import numpy as np

KEYS = ["address", "takeaway", "p2", "p3", "top_reached", "top", "p5", "p6", "impact", "finish"]
EDGES = [(11, 12), (11, 13), (13, 15), (12, 14), (14, 16), (11, 23), (12, 24), (23, 24),
         (23, 25), (25, 27), (24, 26), (26, 28)]


def main(folder, dst, tile_h=420):
    folder = Path(folder)
    t = (folder / "data.js").read_text()
    d = json.loads(t[len("window.SWING = "):].rstrip().rstrip(";"))
    S, L = d["summary"], d["landmarks"]
    cap = cv2.VideoCapture(str(folder / "swing.mp4"))
    sc = cap.get(cv2.CAP_PROP_FRAME_WIDTH) / S["width"]          # data coords -> swing.mp4 pixels
    tiles = []
    for k in KEYS:
        f = S["key"].get(k)
        if f is None:
            continue
        cap.set(cv2.CAP_PROP_POS_FRAMES, f)
        ok, img = cap.read()
        if not ok:
            continue
        pts = [(int(x * sc), int(y * sc)) for x, y in L[f]]
        for a, b in EDGES:
            cv2.line(img, pts[a], pts[b], (80, 220, 255), 3, cv2.LINE_AA)
        for i in (0, 15, 16, 23, 24):
            cv2.circle(img, pts[i], 6, (40, 40, 255), -1, cv2.LINE_AA)
        s = tile_h / img.shape[0]
        img = cv2.resize(img, (int(img.shape[1] * s), tile_h))
        cv2.rectangle(img, (0, 0), (img.shape[1], 34), (0, 0, 0), -1)
        cv2.putText(img, f"{k} f{f}", (8, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2, cv2.LINE_AA)
        tiles.append(img)
    if not tiles:
        sys.exit("no frames read")
    rows = [np.hstack(tiles[i:i + 5]) for i in range(0, len(tiles), 5)]
    w = max(r.shape[1] for r in rows)
    rows = [np.pad(r, ((0, 0), (0, w - r.shape[1]), (0, 0))) for r in rows]
    cv2.imwrite(str(dst), np.vstack(rows))
    print(dst)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
