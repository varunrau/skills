# swing-analysis

An agent skill that turns someone's golf swing video into a standalone, static website. Their swing plays next to a reference swing (a tour pro, say), synced by swing position, with pose-tracking annotations on both videos and six analysis chapters: setup, hip turn, transition, early extension, impact posture and tempo.

```
SKILL.md                    instructions the agent follows
scripts/analyze.py          MediaPipe pose + swing phases, metrics and checks -> data.js, swing.mp4
scripts/keyframes.py        contact sheet of the detected key positions, for checking by eye
scripts/build_compare.py    two analyzed swings -> cropped frames, sprites and compare-data.js
scripts/requirements.txt    Python 3.12 dependencies
assets/template.html        the comparison page, with {{PLACEHOLDERS}}
assets/favicon.svg          pixel golf flag
```

## Install

```
npx skills add https://github.com/varunrau/skills/tree/main/swing-analysis
```

Then ask: "Analyze my golf swing in swing.mov and make a site comparing it to this pro swing", and give it a down-the-line video of your swing and one of the reference.

## Run it by hand

```
uv venv -p 3.12 .venv && uv pip install -r scripts/requirements.txt
.venv/bin/python scripts/analyze.py my_swing.mov --out work/out/me --height-in 70
.venv/bin/python scripts/analyze.py pro_swing.mp4 --out work/out/ref --height-in 73
.venv/bin/python scripts/build_compare.py --you work/out/me --ref work/out/ref --ref-name "Pro Name" --site site
sed -e 's#{{BASE}}##g' -e 's#{{TITLE}}#Swing analysis#g' -e 's#{{DESCRIPTION}}#My swing vs. a pro#g' \
    -e 's#{{PAGE_URL}}#https://example.com/swing/#g' assets/template.html > site/index.html
cp assets/favicon.svg site/
open site/index.html
```

Videos are processed on your machine. The only download is MediaPipe's pose model (about 30 MB) on first run.
