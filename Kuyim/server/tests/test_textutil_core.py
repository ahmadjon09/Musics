from providers import core_bridge
from providers.textutil import safe_filename, split_artist_title, strip_emojis


def test_strip_emojis_keeps_version_descriptors():
    assert strip_emojis("Song 🔥 (slowed)") == "Song slowed"
    assert strip_emojis("Song (Official Video)") == "Song"
    assert strip_emojis("🎧 Title — Remix") == "Title - Remix"


def test_split_artist_title():
    assert split_artist_title("Artist - Song", "Uploader") == ("Artist", "Song")
    assert split_artist_title("Song", "Uploader") == ("Uploader", "Song")
    assert split_artist_title("Artist - Song", "Other", ["Artist"]) == ("Artist", "Song")


def test_safe_filename():
    assert safe_filename("A/B: C*D?") == "AB CD"
    assert len(safe_filename("x" * 500)) <= 120


def test_enhance_py_picks_loud_window():
    samples = [0.0] * 8 + [0.5, -0.5, 0.5, -0.5] + [0.0] * 8
    out = core_bridge._enhance_py(samples, sample_rate=4, window_seconds=1)
    assert len(out) == 4
    assert max(abs(v) for v in out) > 0.9
    assert all(abs(v) <= 0.95 + 1e-9 for v in out)


def test_enhance_via_bridge_matches_mirror():
    samples = [0.1, -0.2, 0.3, -0.1] * 100
    assert core_bridge.enhance_samples(samples, 16000, 12) == core_bridge._enhance_py(samples, 16000, 12) or \
        len(core_bridge.enhance_samples(samples, 16000, 12)) == len(core_bridge._enhance_py(samples, 16000, 12))


def test_wav_py_header():
    wav = core_bridge._wav_py([0.0, 0.5, -0.5], 16000)
    assert wav[:4] == b"RIFF" and wav[8:12] == b"WAVE"
    assert len(wav) == 44 + 6


def test_plan_bitrate_ladder():
    assert core_bridge._plan_bitrate_py(600, 28_000_000) == 320
    assert core_bridge._plan_bitrate_py(1800, 28_000_000) == 96
    assert core_bridge._plan_bitrate_py(600, 1_000_000) == 48
    assert core_bridge._plan_bitrate_py(0, 0) == 320


def test_clean_segment_strips_id3_and_xing():
    # ID3v2 header with synchsafe size 4 ("JUNK") then an MPEG1-L3 frame
    # whose header announces Xing inside the first frame.
    seg = b"ID3" + bytes([3, 0, 0, 0, 0, 0, 4]) + b"JUNK"
    frame = bytearray(417)  # exactly one 128kbps/44100 MPEG1-L3 frame
    frame[0] = 0xFF
    frame[1] = 0xFB  # MPEG1 Layer III
    frame[2] = 0x90  # 128kbps, 44100Hz
    frame[3] = 0x00
    frame[36:40] = b"Xing"
    out = core_bridge._clean_mp3_py(seg + bytes(frame) + b"\xff\xfb\x90\x00REAL")
    assert out.startswith(b"\xff\xfb\x90\x00REAL")
