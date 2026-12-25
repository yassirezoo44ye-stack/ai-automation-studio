"""Speak Arabic text from stdin into a WAV file: ``python -I neural_voice.py MODEL OUT.wav``.

Runs as its own short-lived program so Piper (GPL) is never loaded into Flow,
and so its memory is returned at once. A long line is spoken phrase by phrase:
the memory a voice needs grows with the longest phrase, and the server is small.
"""
from __future__ import annotations

import json
import re
import sys
import wave
from pathlib import Path

MAX_WORDS = 7
PACE = 1.2          # slightly slower than the recordings; understood best
_BREAK = re.compile(r"(?<=[.!?؟…:؛،,])\s+")


def phrases(text: str) -> list[tuple[str, float]]:
    """(phrase, silence after it in seconds); every word is kept, in order."""
    out: list[tuple[str, float]] = []
    for clause in _BREAK.split(" ".join(text.split())):
        words = clause.split()
        parts = -(-len(words) // MAX_WORDS)
        for i in range(parts):
            piece = words[len(words) * i // parts:len(words) * (i + 1) // parts]
            last = piece[-1][-1]
            out.append((" ".join(piece), 0.0 if i < parts - 1 else 0.12 if last in "،,:؛" else 0.28))
    if out:
        out[-1] = (out[-1][0], 0.0)
    return out


def main(model: str, target: str) -> None:
    import onnxruntime as ort
    from piper_tts import PiperVoice, SynthesisConfig
    from piper_tts.config import PiperConfig

    ort.set_seed(7)     # the same line always sounds and lasts the same, so finished scenes are reused
    options = ort.SessionOptions()
    options.intra_op_num_threads = options.inter_op_num_threads = 1
    options.enable_cpu_mem_arena = options.enable_mem_pattern = False
    if model.endswith(".ort"):   # read the weights from disk instead of copying them
        for key in ("use_memory_mapped_ort_model", "use_ort_model_bytes_directly",
                    "use_ort_model_bytes_for_initializers", "disable_prepacking"):
            options.add_session_config_entry(f"session.{key}", "1")
    session = ort.InferenceSession(model, sess_options=options, providers=["CPUExecutionProvider"])
    config = PiperConfig.from_dict(json.loads(Path(f"{model}.json").read_text(encoding="utf-8")))
    voice = PiperVoice(session=session, config=config)
    with wave.open(target, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(config.sample_rate)
        for phrase, pause in phrases(sys.stdin.buffer.read().decode("utf-8")):
            for chunk in voice.synthesize(phrase, SynthesisConfig(length_scale=PACE)):
                out.writeframes(chunk.audio_int16_bytes)
            out.writeframes(b"\0\0" * int(config.sample_rate * pause))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
