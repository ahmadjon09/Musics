"""Convert any short video into a Telegram round video (video_note).

Telegram video notes are square and — for anything a client records —
at most a minute long. The bot-side conversion is a single ffmpeg pass:
take at most the first CIRCLE_MAX_SECONDS, center-crop to a square, scale
to CIRCLE_SIZE, force 30 fps, H.264 ``yuv420p`` (plays in every Telegram
client). The SOUND IS KEPT (AAC): clients start circles muted, but the
track is there — tap the note and the sound plays. Dropping it with ``-an``
was a bug users heard immediately on voice-y clips.

Dimensions/duration come from `media_probe` header parsing (no full decode,
no extra ffprobe spawn in the common case); when the probe knows nothing,
ffmpeg's own ``min(iw,ih)`` crop expression does the same thing generically.
"""

import logging
import os
import shutil
import subprocess
import tempfile

from media_probe import probe_bytes

log = logging.getLogger("musics.circle_video")

CIRCLE_MAX_SECONDS = 60
CIRCLE_SIZE = 512  # even, Telegram-friendly
CIRCLE_FPS = 30


class ConversionError(Exception):
    """A media conversion failed."""


class CircleError(ConversionError):
    """The video could not be turned into a round video note."""


def circle_filter(width=None, height=None, size=CIRCLE_SIZE, fps=CIRCLE_FPS):
    """ffmpeg -vf chain: square center crop → size×size → fps, SAR=1.

    With known dimensions the crop rectangle is precomputed (identical for
    every frame, so the encoder sees a constant size); without them,
    ``min(iw,ih)`` lets ffmpeg derive it per stream.
    """
    if width and height and width > 0 and height > 0:
        side = min(width, height)
        x = (width - side) // 2
        y = (height - side) // 2
        crop = f"crop={side}:{side}:{x}:{y}"
    else:
        crop = "crop=min(iw\\,ih):min(iw\\,ih)"
    return f"{crop},scale={size}:{size},fps={fps},setsar=1"


def make_circle(data, timeout=120):
    """Video bytes (any ffmpeg-readable container) → round video_note MP4
    bytes. Raises CircleError on any failure; never returns partial output."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise CircleError("ffmpeg is not available")
    if not data:
        raise CircleError("empty input")
    info = probe_bytes(data)
    vf = circle_filter(info.get("width"), info.get("height"))
    with tempfile.TemporaryDirectory(prefix="musics-circle-") as d:
        src = os.path.join(d, "input")
        dst = os.path.join(d, "circle.mp4")
        with open(src, "wb") as f:
            f.write(data)
        cmd = [ffmpeg, "-nostdin", "-v", "error", "-y", "-i", src,
               "-t", str(CIRCLE_MAX_SECONDS), "-vf", vf,
               "-map", "0:v:0", "-map", "0:a:0?",
               "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
               "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k",
               "-movflags", "+faststart", dst]
        try:
            subprocess.run(cmd, check=True, capture_output=True, timeout=timeout)
        except Exception as e:
            raise CircleError(f"ffmpeg failed ({type(e).__name__})") from e
        if not os.path.isfile(dst) or os.path.getsize(dst) == 0:
            raise CircleError("ffmpeg produced no output")
        with open(dst, "rb") as f:
            return f.read()


GIF_MAX_SECONDS = 10
GIF_WIDTH = 480
GIF_FPS = 15


def make_gif(data, timeout=180):
    """Video/animation bytes → looping GIF animation bytes (first
    GIF_MAX_SECONDS, ≤480px wide). One ffmpeg pass with the classic
    split → palettegen → paletteuse graph (one shared 256-colour palette
    for the whole clip — no banding soup)."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise ConversionError("ffmpeg is not available")
    if not data:
        raise ConversionError("empty input")
    vf = (f"fps={GIF_FPS},scale={GIF_WIDTH}:-2:flags=lanczos,"
          "split[a][b];[a]palettegen[p];[b][p]paletteuse")
    with tempfile.TemporaryDirectory(prefix="musics-gif-") as d:
        src = os.path.join(d, "input")
        dst = os.path.join(d, "clip.gif")
        with open(src, "wb") as f:
            f.write(data)
        cmd = [ffmpeg, "-nostdin", "-v", "error", "-y", "-i", src,
               "-t", str(GIF_MAX_SECONDS), "-vf", vf, "-loop", "0", dst]
        try:
            subprocess.run(cmd, check=True, capture_output=True, timeout=timeout)
        except Exception as e:
            raise ConversionError(f"ffmpeg failed ({type(e).__name__})") from e
        if not os.path.isfile(dst) or os.path.getsize(dst) == 0:
            raise ConversionError("ffmpeg produced no output")
        with open(dst, "rb") as f:
            return f.read()
