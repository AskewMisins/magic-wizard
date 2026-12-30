"""Reads out loud. This runs in a closed box of its own, without internet: sentences go in, one sound file comes out. It can do nothing else.
In:  {"lines": [[voice, text, seconds of silence after it], ...]}     voice = piper:NAME or kokoro:NAME
Out: Ogg/Opus, what Telegram wants for a voice message."""
import json
import os
import sys
import warnings

sys.path.insert(0, "/programs")
warnings.filterwarnings("ignore")
RATE = 24000
OUT = os.dup(1)
os.dup2(2, 1)                                      # whatever a program wants to say doesn't end up in the sound file


def main():
    import numpy as np
    import soundfile as sf
    import soxr
    have = {}

    def say(voice, text):
        engine, name = voice.split(":", 1)
        if engine == "kokoro":
            if engine not in have:
                from kokoro_onnx import Kokoro
                have[engine] = Kokoro("/voices/kokoro.onnx", "/voices/kokoro-voices.bin")
            a, rate = have[engine].create(text, voice=name, speed=1.0, lang="en-gb" if name[0] == "b" else "en-us")
        else:
            from piper import PiperVoice, SynthesisConfig
            if name not in have:
                have[name] = PiperVoice.load(f"/voices/{name}.onnx")
            parts = [(c.audio_float_array, c.sample_rate) for c in have[name].synthesize(text, SynthesisConfig(length_scale=1.05))]
            if not parts:
                return np.zeros(0, dtype=np.float32)
            a, rate = np.concatenate([x for x, _ in parts]), parts[0][1]
        a = soxr.resample(np.asarray(a, dtype=np.float32), rate, RATE)
        loud = a[np.abs(a) > .01]
        return np.clip(a * (.09 / float(np.sqrt(np.mean(loud ** 2)))), -.97, .97) if len(loud) else a            # every voice equally loud

    parts = []
    for voice, text, pause in json.load(sys.stdin)["lines"]:
        parts += [say(voice, text), np.zeros(int(RATE * pause), dtype=np.float32)]
    a = np.concatenate(parts)
    with sf.SoundFile("/tmp/out.ogg", "w", RATE, 1, format="OGG", subtype="OPUS") as f:
        for i in range(0, len(a), RATE):           # in pieces: one long block can crash the sound library
            f.write(a[i:i + RATE])
    print("seconds", round(len(a) / RATE), file=sys.stderr)
    with open("/tmp/out.ogg", "rb") as f, os.fdopen(OUT, "wb") as o:
        o.write(f.read())


main()
