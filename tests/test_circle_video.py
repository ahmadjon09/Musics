"""Circle video conversion (circle_video.py): filter construction from the
header probe, and the ffmpeg invocation contract (square, ≤60 s, muted)."""

import os
import shutil
import subprocess
import unittest
from unittest.mock import patch

import circle_video


class CircleFilterTests(unittest.TestCase):
    def test_landscape_center_crops_to_square(self):
        vf = circle_video.circle_filter(1920, 1080)
        self.assertIn("crop=1080:1080:420:0", vf)
        self.assertIn("scale=512:512", vf)
        self.assertIn("fps=30", vf)
        self.assertIn("setsar=1", vf)

    def test_portrait_center_crops_to_square(self):
        vf = circle_video.circle_filter(720, 1280)
        self.assertIn("crop=720:720:0:280", vf)

    def test_square_input_keeps_full_frame(self):
        vf = circle_video.circle_filter(512, 512)
        self.assertIn("crop=512:512:0:0", vf)

    def test_unknown_dimensions_use_generic_crop(self):
        vf = circle_video.circle_filter(None, None)
        self.assertIn(r"crop=min(iw\,ih):min(iw\,ih)", vf)


class MakeCircleTests(unittest.TestCase):
    def test_missing_ffmpeg_raises_circle_error(self):
        with patch.object(circle_video.shutil, "which", return_value=None):
            with self.assertRaises(circle_video.CircleError):
                circle_video.make_circle(b"whatever")

    def test_empty_input_raises(self):
        with self.assertRaises(circle_video.CircleError):
            circle_video.make_circle(b"")

    def test_ffmpeg_command_shape(self):
        # Fake ffmpeg: capture argv, write the expected output file.
        captured = {}

        def fake_run(cmd, **kwargs):
            captured["cmd"] = cmd
            with open(cmd[-1], "wb") as f:
                f.write(b"circle-bytes")
            return subprocess.CompletedProcess(cmd, 0)

        fake_ffmpeg = shutil.which("ffmpeg") or "/usr/bin/ffmpeg"
        with patch.object(circle_video.shutil, "which", return_value=fake_ffmpeg), \
                patch.object(circle_video.subprocess, "run", fake_run):
            out = circle_video.make_circle(b"\x00" * 64)
        self.assertEqual(out, b"circle-bytes")
        cmd = captured["cmd"]
        self.assertIn("-t", cmd)
        self.assertEqual(cmd[cmd.index("-t") + 1], str(circle_video.CIRCLE_MAX_SECONDS))
        self.assertNotIn("-an", cmd)  # sound is KEPT (clients start muted, tap = sound)
        self.assertEqual(cmd[cmd.index("-c:a") + 1], "aac")
        self.assertIn("libx264", cmd)
        vf = cmd[cmd.index("-vf") + 1]
        self.assertIn("scale=512:512", vf)

    def test_ffmpeg_failure_raises_circle_error(self):
        fake_ffmpeg = shutil.which("ffmpeg") or "/usr/bin/ffmpeg"
        with patch.object(circle_video.shutil, "which", return_value=fake_ffmpeg), \
                patch.object(circle_video.subprocess, "run",
                             side_effect=subprocess.CalledProcessError(1, "ffmpeg")):
            with self.assertRaises(circle_video.CircleError):
                circle_video.make_circle(b"\x00" * 64)


if __name__ == "__main__":
    unittest.main()
