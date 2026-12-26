"""Photo/video → Telegram sticker (512×512 WebP).

Static stickers are a single 512×512 WebP with the image fitted inside
(aspect preserved, transparent padding). Video stickers are animated
WebP: the first STICKER_VIDEO_SECONDS at 15 fps, looped — exactly the
format Telegram accepts via send_sticker for uploaded WebPs.
"""

import logging
import os
import shutil
import subprocess
import tempfile

log = logging.getLogger("musics.sticker")

STICKER_SIZE = 512
STICKER_VIDEO_SECONDS = 3
STICKER_FPS = 15

# fit-inside 512×512 with transparent padding, square pixels
_FIT_FILTER = ("scale=512:512:force_original_aspect_ratio=decrease,"
               "pad=512:512:(ow-iw)/2:(oh-ih)/2,setsar=1")


class StickerError(Exception):
    """The media could not be turned into a sticker."""


def make_sticker(data, is_video=False, timeout=120):
    """Image bytes (or video bytes when is_video) → WebP sticker bytes."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise StickerError("ffmpeg is not available")
    if not data:
        raise StickerError("empty input")
    vf = (f"fps={STICKER_FPS}," if is_video else "") + _FIT_FILTER
    with tempfile.TemporaryDirectory(prefix="musics-sticker-") as d:
        src = os.path.join(d, "input")
        dst = os.path.join(d, "sticker.webp")
        with open(src, "wb") as f:
            f.write(data)
        cmd = [ffmpeg, "-nostdin", "-v", "error", "-y"]
        if is_video:
            cmd += ["-t", str(STICKER_VIDEO_SECONDS)]
        cmd += ["-i", src, "-vf", vf, "-c:v", "libwebp"]
        if is_video:
            cmd += ["-loop", "0"]
        else:
            cmd += ["-frames:v", "1"]
        cmd += [dst]
        try:
            subprocess.run(cmd, check=True, capture_output=True, timeout=timeout)
        except Exception as e:
            raise StickerError(f"ffmpeg failed ({type(e).__name__})") from e
        if not os.path.isfile(dst) or os.path.getsize(dst) == 0:
            raise StickerError("ffmpeg produced no output")
        with open(dst, "rb") as f:
            return f.read()
