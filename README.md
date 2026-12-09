# year-wrapped

An agent skill that turns an Apple Health export into a personalized, Spotify-Wrapped-style story webpage of someone's year: one number, one sentence and one visual per slide, chosen from what *their* data shows.

```
SKILL.md                  instructions the agent follows
scripts/health_stats.py   summarizes export.zip into stats.json (Python 3, standard library only)
assets/template.html      a working story-page engine to build on
```

## Install

Copy this folder into your agent's skills directory, for example:

```
git clone <this repo> ~/.claude/skills/year-wrapped
```

Then ask: "Make me a 2026 wrapped page from my Apple Health export" and point it at your `export.zip` (Health app → profile picture → Export All Health Data).

## Run the summarizer on its own

```
python3 scripts/health_stats.py export.zip > stats.json
```

Your health data stays on your machine. The finished page contains only the aggregates it displays.
