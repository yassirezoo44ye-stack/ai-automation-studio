# Cartoon channel (Flow Cartoon)

One JSON file per episode in, a checked video package out.

- `app/cinema/cartoon.py` — vector puppets: fixed look, moods, gestures, lip sync, nine sets. CPU only, no model.
- `app/cinema/tune.py` — original background tune, synthesised.
- `app/cinema/episodes.py` — episode checks, project, cover, YouTube text.
- `channels/<name>/channel.json` — the recurring cast and the channel's writing rules (`bible.rules`).
- `channels/<name>/episodes/NNN.json` — script and acting. Use `001.json` as the model.

```
python scripts/cartoon_channel.py check  channels/dars_alasr 1
python scripts/cartoon_channel.py render channels/dars_alasr 1 --out /tmp/ep1
```

`--voices FOLDER` uses recorded lines instead of the generated voice (`3-1.m4a` is scene 3, line 1).

`render` needs the Arabic voice (`FLOW_VOICE_MODEL`) and refuses to use the robotic one.
`package.json` has `approved: false`. Nothing in this code publishes.

## Publishing
YouTube locks videos as private when they are uploaded by an API project that has not passed
its audit, so Flow has no uploader of its own yet. Publish through an audited service, or by hand.

## What the checks do not cover
They compare word pairs and openings with earlier episodes, and check structure and length. They cannot judge
whether a story is good, true or sensitive: a person watches each episode before it goes out.

Measured on 2 CPU cores: a 72 s episode at 1080x1920 takes about 3 minutes and peaks at about 640 MB,
so final renders do not fit a 512 MB server.
