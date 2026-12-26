"""One-pass ffmpeg audio effects for user-sent audio/voice/video.

The classic preset set every music bot ships: slowed + reverb, nightcore
(speed+pitch up) and bass boost. Each effect is a single ffmpeg filter
chain (input is normalised to 48 kHz first so the rate tricks are exact):

- ``slow``:      48k → 40.8k playback (0.85×, darker pitch) + echo reverb
- ``nightcore``: 48k → 60k playback (1.25×, chipmunk pitch)
- ``bass``:      low-shelf boost (+16 dB from 100 Hz)

Output is always MP3 bytes; input may be any ffmpeg-readable audio/video
(container audio is extracted with ``-vn``). Raises EffectError on any
failure — callers show the i18n error, never a partial file.
"""

import logging
import os
import shutil
import subprocess
import tempfile

log = logging.getLogger("musics.audio_effects")

EFFECT_FILTERS = {
    "slow": "aresample=48000,asetrate=40800,aresample=48000,aecho=0.8:0.9:120:0.35",
    "nightcore": "aresample=48000,asetrate=60000,aresample=48000",
    "bass": "aresample=48000,bass=g=16",
}


class EffectError(Exception):
    """The requested effect could not be applied."""


def apply_effect(data, effect, timeout=300):
    """Audio/video bytes + effect name → processed MP3 bytes."""
    chain = EFFECT_FILTERS.get(effect)
    if chain is None:
        raise EffectError(f"unknown effect: {effect!r}")
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise EffectError("ffmpeg is not available")
    if not data:
        raise EffectError("empty input")
    with tempfile.TemporaryDirectory(prefix="musics-effect-") as d:
        src = os.path.join(d, "input")
        dst = os.path.join(d, "effect.mp3")
        with open(src, "wb") as f:
            f.write(data)
        cmd = [ffmpeg, "-nostdin", "-v", "error", "-y", "-i", src,
               "-vn", "-af", chain, "-c:a", "libmp3lame", "-b:a", "192k", dst]
        try:
            subprocess.run(cmd, check=True, capture_output=True, timeout=timeout)
        except Exception as e:
            raise EffectError(f"ffmpeg failed ({type(e).__name__})") from e
        if not os.path.isfile(dst) or os.path.getsize(dst) == 0:
            raise EffectError("ffmpeg produced no output")
        with open(dst, "rb") as f:
            return f.read()
