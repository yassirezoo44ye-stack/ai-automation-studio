"""Flow Cartoon: characters that never drift, acting on cue, and episode checks."""
from __future__ import annotations

import copy
import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from app.cinema import cartoon, composer, episodes, pipeline, tune
from app.cinema.story import build_character, direct

ROOT = Path(__file__).resolve().parents[1] / "channels" / "dars_alasr"
CHANNEL = episodes.load(ROOT / "channel.json")
FIRST = episodes.load(ROOT / "episodes" / "001.json")
SIZE = (270, 480)


def _engine(stage, audio=None, duration=4.0):
    cast = [build_character(c, i) for i, c in enumerate([*CHANNEL["characters"], *FIRST["guests"]])]
    return cartoon.CartoonEngine({"duration": duration, "stage": stage, "seed": 1}, cast, SIZE, audio), cast


@pytest.mark.parametrize("place", cartoon.PLACES)
@pytest.mark.parametrize("time", cartoon.TIMES)
def test_every_set_draws(place, time):
    engine, _ = _engine({"place": place, "time": time, "text": "سلام", "cast": [{"name": "الأستاذ مهله"}]})
    frame = engine.frame(1.0)
    assert frame.shape == (480, 270, 3) and frame.std() > 15


@pytest.mark.parametrize("gesture", cartoon.GESTURES)
def test_every_gesture_draws_the_same_each_time(gesture):
    engine, _ = _engine({"place": "street", "cast": [{"name": "سالم", "gesture": gesture, "facing": -0.8}]})
    assert np.array_equal(engine.frame(0.5), engine.frame(0.5))


def test_only_the_speaker_moves_their_mouth():
    stage = {"place": "street", "cast": [{"name": "الأستاذ مهله", "x": 0.25}, {"name": "الأب", "x": 0.75}]}
    quiet, cast = _engine(stage)
    said = {"turns": [{"who": cast[0]["id"], "start": 0.0, "end": 2.0}], "envelope": [1.0] * 100}
    loud, _ = _engine(stage, said)
    changed = np.abs(loud.frame(1.0).astype(int) - quiet.frame(1.0).astype(int)).sum(axis=2) > 60
    assert changed[:, :135].sum() > 40 and changed[:, 175:].sum() == 0


def test_cue_changes_the_pose_when_its_line_starts():
    actor = {"name": "أ", "x": 0.2, "gesture": "phone"}
    beats = cartoon.timeline(actor, [{"who": "أ", "line": 1, "gesture": "reach", "x": 0.6}],
                             [{"start": 0.3}, {"start": 2.0}])
    assert cartoon.pose_at(beats, 1.9)["prop"] == "phone"
    after = cartoon.pose_at(beats, 5.0)
    assert after["prop"] is None and after["x"] == pytest.approx(0.6) and after["walk"] == 0.0
    assert cartoon.pose_at(beats, 2.3)["walk"] == 1.0


def test_untrusted_look_is_cleaned():
    look = cartoon.clean_look({"hair": "'; drop", "color": "red", "skin": "#12345", "age": 7, "cap": 1})
    assert look["hair"] == "short" and look["age"] == "adult" and look["cap"] is True
    assert look["color"].startswith("#") and len(look["skin"]) == 7


def test_written_script_is_staged_by_itself():
    script = {"title": "ت", "characters": [build_character({"name": "ليلى", "gender": "female"}), build_character({"name": "عمر"}, 1)],
              "scenes": [{"title": "العشاء", "description": "family dinner at night, sad", "narration": "كان الليل طويلًا.", "mood": "",
                          "dialogue": [{"character": "ليلى", "line": "أين أنت؟"}, {"character": "عمر", "line": "هنا."}]}]}
    board = direct(script, mode="cartoon", aspect=None, duration=10)
    stage = board["scenes"][0]["stage"]
    assert (stage["place"], stage["time"]) == ("dining", "night")
    assert [a["name"] for a in stage["cast"]] == ["ليلى", "عمر"] and stage["cast"][0]["mood"] == "sad"
    assert {c["line"] for c in stage["cues"]} == {1, 2}      # line 0 is the narrator
    assert script["characters"][0]["look"]["garment"] == "dress"


def test_captions_follow_the_voice_and_drop_vowel_marks(tmp_path):
    scene = {"duration": 6.0, "stage": {"place": "street"}, "narration": "",
             "dialogue": [{"character": "أ", "line": "كلمةٌ ثانيةٌ ثالثة رابعة خامسة سادسة"}],
             "audio": {"turns": [{"start": 1.0, "end": 5.0}]}}
    composer.cartoon_captions_ass([scene], [10.0], (1080, 1920), tmp_path / "c.ass")
    said = [ln for ln in (tmp_path / "c.ass").read_text(encoding="utf-8").splitlines() if ln.startswith("Dialogue")]
    assert len(said) == 2 and "0:00:11.00" in said[0] and "0:00:15.00" in said[1]
    assert "ٌ" not in "".join(said)


def test_first_episode_passes_and_bad_ones_say_why():
    episodes.check(FIRST, CHANNEL, [])
    with pytest.raises(episodes.EpisodeError) as err:
        episodes.check({**copy.deepcopy(FIRST), "number": 2, "slug": "copy"}, CHANNEL, [FIRST])
    assert any("opening" in p for p in err.value.problems) and any("too close" in p for p in err.value.problems)
    broken = copy.deepcopy(FIRST)
    broken["scenes"][0]["dialogue"][0]["character"] = "غريب"
    broken["scenes"][1]["stage"]["cast"][0]["gesture"] = "fly"
    with pytest.raises(episodes.EpisodeError) as err:
        episodes.check(broken, CHANNEL, [])
    assert len(err.value.problems) == 2


def test_music_has_the_asked_length_and_leaves_headroom(tmp_path):
    import wave

    with wave.open(str(tune.compose(5.0, tmp_path / "m.wav")), "rb") as w:
        data = np.frombuffer(w.readframes(w.getnframes()), np.int16)
        assert abs(w.getnframes() / w.getframerate() - 5.0) < 0.01
    assert 1000 < np.abs(data).max() < 12000


@pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("espeak-ng")), reason="needs ffmpeg and a voice")
async def test_short_episode_end_to_end(tmp_path):
    ep = copy.deepcopy(FIRST)
    ep["scenes"] = [ep["scenes"][3], ep["scenes"][6]]
    own = tmp_path / "me.m4a"          # one line in the owner's own voice
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=300:d=2.0", str(own)], check=True)
    ep["scenes"][0]["dialogue"][0]["recording"] = str(own)
    state = episodes.project(ep, CHANNEL, size=SIZE)
    await pipeline.render(state, pipeline.RenderContext(workdir=tmp_path, quality="final"))
    assert state["status"] == "done", state["events"]
    pack = episodes.package(ep, CHANNEL, state)
    assert pack["approved"] is False and "CC BY 4.0" in pack["description"]
    assert json.dumps(pack, ensure_ascii=False)
    turn = state["scenes"][0]["audio"]["turns"][0]
    assert 1.2 < turn["end"] - turn["start"] < 2.2
    assert all(s["generator"] == "flow-cartoon" for s in state["scenes"])
