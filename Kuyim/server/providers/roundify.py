"""Convert a user-sent video into a Telegram round video (video_note).

Telegram video_note constraints honored here:
  * MP4 (H.264 + AAC), square picture, short (≤60 s), small frame
    (≤512 px side; we keep the native square size when smaller).

ffmpeg does the heavy lifting on the Space (the tgcloud isolate has no
ffmpeg/fs at all): center-crop to square, scale down to ≤512, cap at
30 fps, trim to the first 60 seconds. Oversized results are re-encoded
once with a computed bitrate and a smaller frame.

Pure helpers (parse_probe / round_target / build_args) are unit-tested
without ffmpeg; round_video_bytes needs ffprobe+ffmpeg present.
"""

import json
import logging
import os
import subprocess
import tempfile

from .audio_dl import ram_tempdir

log = logging.getLogger(__name__)

MAX_ROUND_SECONDS = 60
MAX_ROUND_SIDE = 512
MAX_ROUND_BYTES = 19 * 1024 * 1024  # comfortably under Telegram's 50 MB upload


class RoundifyError(ValueError):
    """User-fixable input problem (not a video, no video stream, ...)."""


def parse_probe(data):
    """ffprobe -show_streams -show_format JSON -> normalized meta dict."""
    meta = {"width": 0, "height": 0, "duration": 0.0, "has_audio": False,
            "has_video": False}
    for stream in (data or {}).get("streams") or []:
        if stream.get("codec_type") == "video":
            meta["has_video"] = True
            meta["width"] = int(stream.get("width") or 0)
            meta["height"] = int(stream.get("height") or 0)
            sdur = stream.get("duration")
            if sdur:
                try:
                    meta["duration"] = max(meta["duration"], float(sdur))
                except (TypeError, ValueError):
                    pass
        elif stream.get("codec_type") == "audio":
            meta["has_audio"] = True
    fmt_dur = ((data or {}).get("format") or {}).get("duration")
    if fmt_dur:
        try:
            meta["duration"] = max(meta["duration"], float(fmt_dur))
        except (TypeError, ValueError):
            pass
    return meta


def round_target(width, height, max_side=MAX_ROUND_SIDE):
    """Square side after center-crop + downscale (even, ≥16)."""
    side = min(int(width or 0), int(height or 0))
    if side <= 0:
        raise RoundifyError("could not read the video size")
    if side % 2:
        side -= 1
    side = min(side, max_side)
    if side < 16:
        raise RoundifyError("video frame is too small")
    return side


def build_args(src, dst, meta, bitrate=None, max_side=MAX_ROUND_SIDE):
    """ffmpeg argv for one roundify pass over a probed source."""
    side = min(int(meta["width"]), int(meta["height"]))
    target = round_target(meta["width"], meta["height"], max_side)
    vf = f"crop={side}:{side},scale={target}:{target}:flags=lanczos,fps=30,setsar=1"
    args = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", src]
    if meta.get("duration") and meta["duration"] > MAX_ROUND_SECONDS:
        args += ["-t", str(MAX_ROUND_SECONDS)]
    args += ["-vf", vf, "-c:v", "libx264", "-preset", "veryfast"]
    if bitrate:
        args += ["-b:v", str(bitrate), "-maxrate", str(bitrate),
                 "-bufsize", str(bitrate * 2)]
    else:
        args += ["-crf", "23"]
    if meta.get("has_audio"):
        args += ["-c:a", "aac", "-b:a", "64k"]
    else:
        args += ["-an"]
    args += ["-movflags", "+faststart", dst]
    return args


def _probe(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_streams", "-show_format",
         "-of", "json", path],
        check=True, timeout=60, capture_output=True, text=True)
    return parse_probe(json.loads(out.stdout or "{}"))


def _run_roundify(src, dst, meta, bitrate=None, max_side=MAX_ROUND_SIDE):
    subprocess.run(build_args(src, dst, meta, bitrate, max_side),
                   check=True, timeout=600,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    with open(dst, "rb") as fh:
        return fh.read()


def round_video_bytes(data):
    """Video bytes -> (mp4 bytes, {duration, width, height})."""
    if not data:
        raise RoundifyError("empty file")
    with tempfile.TemporaryDirectory(dir=ram_tempdir()) as tmp:
        src = os.path.join(tmp, "in.mp4")
        with open(src, "wb") as fh:
            fh.write(data)
        try:
            meta = _probe(src)
        except Exception as e:
            raise RoundifyError("could not read this file as a video") from e
        if not meta["has_video"]:
            raise RoundifyError("this file has no video track")
        dst = os.path.join(tmp, "round.mp4")
        out = _run_roundify(src, dst, meta)
        target = round_target(meta["width"], meta["height"])
        if len(out) > MAX_ROUND_BYTES:
            duration = min(meta["duration"] or MAX_ROUND_SECONDS, MAX_ROUND_SECONDS)
            v_bps = max(200_000, int(MAX_ROUND_BYTES * 8 * 0.9 / duration) - 64_000)
            target = round_target(meta["width"], meta["height"], max_side=384)
            out = _run_roundify(src, dst, meta, bitrate=v_bps, max_side=384)
        info = {
            "duration": int(min(meta["duration"] or 0, MAX_ROUND_SECONDS)),
            "width": target,
            "height": target,
        }
        return out, info
