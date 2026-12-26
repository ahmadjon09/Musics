"""Header-only media probing (media_probe.py): the pure-Python fallback must
classify/dimension files from magic bytes alone — this is what corrects the
extension-based kind guesses that broke X/carousel GIFs."""

import struct
import tempfile
import unittest

import media_probe as mp


def _png(w=640, h=480):
    return (b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR"
            + struct.pack(">II", w, h) + b"\x08\x02\x00\x00\x00" + b"\x00\x00\x00\x00")


def _jpeg(w=800, h=600):
    return (b"\xff\xd8\xff\xe0\x00\x10" + b"\x00" * 14
            + b"\xff\xc0\x00\x11\x08" + struct.pack(">HH", h, w) + b"\x03" * 10)


def _gif_frame(w=320, h=240):
    return (b"\x2c" + struct.pack("<HHHH", 0, 0, w, h) + b"\x00"
            + b"\x02" + b"\x02\x44\x01\x00")


def _gif(frames=2, w=320, h=240):
    data = b"GIF89a" + struct.pack("<HH", w, h) + b"\x00\x00\x00"
    for _ in range(frames):
        data += _gif_frame(w, h)
    return data + b"\x3b"


def _webp(w=1024, h=768):
    return (b"RIFF" + b"\x00" * 4 + b"WEBP" + b"VP8X" + struct.pack("<I", 10)
            + b"\x00\x00\x00\x00" + (w - 1).to_bytes(3, "little") + (h - 1).to_bytes(3, "little"))


def _box(typ, payload):
    return struct.pack(">I", 8 + len(payload)) + typ + payload


def _mp4(width=1280, height=720, timescale=1000, duration=65000, frames=1234):
    mvhd = b"\x00\x00\x00\x00" + struct.pack(">IIII", 0, 0, timescale, duration) + b"\x00" * 80
    tkhd = b"\x00\x00\x00\x07" + b"\x00" * 32 + struct.pack(">II", width << 16, height << 16)
    hdlr = b"\x00" * 8 + b"vide" + b"\x00" * 20
    stsz = b"\x00" * 8 + struct.pack(">I", frames)
    mdia = _box(b"hdlr", hdlr) + _box(b"minf", _box(b"stbl", _box(b"stsz", stsz)))
    trak = _box(b"tkhd", tkhd) + _box(b"mdia", mdia)
    return (_box(b"ftyp", b"isom\x00\x00\x02\x00isomiso2")
            + _box(b"moov", _box(b"mvhd", mvhd) + _box(b"trak", trak)))


def _mp3(payload=1000):
    id3 = b"ID3\x03\x00\x00" + bytes([0, 0, 0, 10]) + b"\x00" * 10
    frame = bytes([0xFF, 0xFB, 0x90, 0x00]) + b"\x00" * payload
    return id3 + frame


class ProbeBytesTests(unittest.TestCase):
    def test_png_dimensions(self):
        info = mp.probe_bytes(_png())
        self.assertEqual((info["kind"], info["width"], info["height"]), ("photo", 640, 480))

    def test_jpeg_sof_dimensions(self):
        info = mp.probe_bytes(_jpeg())
        self.assertEqual((info["kind"], info["width"], info["height"]), ("photo", 800, 600))

    def test_animated_gif_counts_frames(self):
        info = mp.probe_bytes(_gif(frames=3))
        self.assertEqual(info["kind"], "animation")
        self.assertEqual(info["frames"], 3)
        self.assertTrue(info["animated"])

    def test_single_frame_gif_not_animated(self):
        info = mp.probe_bytes(_gif(frames=1))
        self.assertEqual(info["frames"], 1)
        self.assertFalse(info["animated"])

    def test_webp_vp8x_dimensions(self):
        info = mp.probe_bytes(_webp())
        self.assertEqual((info["kind"], info["width"], info["height"]), ("photo", 1024, 768))

    def test_mp4_boxes(self):
        info = mp.probe_bytes(_mp4())
        self.assertEqual(info["kind"], "video")
        self.assertEqual((info["width"], info["height"]), (1280, 720))
        self.assertEqual(info["frames"], 1234)
        self.assertAlmostEqual(info["duration"], 65.0)

    def test_mp3_frame_header(self):
        info = mp.probe_bytes(_mp3())
        self.assertEqual(info["kind"], "audio")
        self.assertEqual(info["bitrate"], 128000)
        self.assertGreater(info["duration"], 0)

    def test_unknown_and_empty(self):
        self.assertIsNone(mp.probe_bytes(b"hello world")["kind"])
        self.assertIsNone(mp.probe_bytes(b"")["kind"])
        self.assertIsNone(mp.sniff_kind(b"\x00" * 32))

    def test_sniff_corrects_mislabelled_bytes(self):
        # the carousel-GIF class of bug: bytes say GIF/MP4 regardless of name
        self.assertEqual(mp.sniff_kind(_gif()), "animation")
        self.assertEqual(mp.sniff_kind(_mp4()), "video")
        self.assertEqual(mp.sniff_kind(_png()), "photo")

    def test_probe_file_without_rust_binary(self):
        # probe_file must work with only the Python parser (no binary/shutil)
        self.assertIsNone(mp.rust_binary_path())
        with tempfile.NamedTemporaryFile(suffix=".bin", delete=False) as f:
            f.write(_mp4())
            path = f.name
        info = mp.probe_file(path)
        self.assertEqual(info["kind"], "video")
        self.assertEqual(info["width"], 1280)
        self.assertAlmostEqual(info["duration"], 65.0)


if __name__ == "__main__":
    unittest.main()
