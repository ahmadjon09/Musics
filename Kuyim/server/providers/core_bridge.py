"""Bridge to the Rust core binary (rust_core/), with exact Python mirrors.

Why a subprocess binary and not PyO3/maturin: on a Gradio-SDK ZeroGPU
Space there is no build hook that runs before app.py — pip installs from
requirements.txt only. A std-only Rust binary therefore arrives one of
three ways, tried in order:

  1. $KUYIM_CORE_BIN or server/bin/kuyim-core (prebuilt, e.g. dropped in
     from the build-rust-core GitHub Actions artifact).
  2. Built on first use from rust_core/src/main.rs with a system rustc
     (`rustc -O`, a few seconds, no network — the crate has no deps).
  3. Pure-Python mirror below (identical algorithms; shared vectors).

Every public function here works in all three modes; `core_mode()` tells
health/logs which one is active. Subprocess calls use pipes (stdin ->
stdout) so audio/samples never touch disk.
"""

import array
import logging
import os
import shutil
import subprocess
import threading

from . import ranking as _ranking_py

log = logging.getLogger("kuyim.core")

_HERE = os.path.dirname(os.path.abspath(__file__))
_SERVER_DIR = os.path.dirname(_HERE)
_RUST_SRC = os.path.join(_SERVER_DIR, "rust_core", "src", "main.rs")

_lock = threading.Lock()
_binary = None          # resolved path or None (python mirror)
_binary_checked = False


def _candidate_paths():
    env = os.getenv("KUYIM_CORE_BIN", "").strip()
    if env:
        yield env
    yield os.path.join(_SERVER_DIR, "bin", "kuyim-core")
    yield "/tmp/kuyim-core"


def _try_build():
    rustc = shutil.which("rustc")
    if not rustc or not os.path.isfile(_RUST_SRC):
        return None
    out = "/tmp/kuyim-core"
    try:
        subprocess.run([rustc, "-O", "-o", out, _RUST_SRC],
                       capture_output=True, timeout=180, check=True)
        os.chmod(out, 0o755)
        if subprocess.run([out, "version"], capture_output=True, timeout=10).returncode == 0:
            return out
    except Exception as e:  # build failure must never break the server
        log.warning("rustc build of kuyim-core failed (%s); using Python mirror", type(e).__name__)
    return None


def binary_path():
    """Resolve (once) the rust binary path, or None for the Python mirror."""
    global _binary, _binary_checked
    if _binary_checked:
        return _binary
    with _lock:
        if _binary_checked:
            return _binary
        for path in _candidate_paths():
            if path and os.path.isfile(path) and os.access(path, os.X_OK):
                try:
                    if subprocess.run([path, "version"], capture_output=True, timeout=10).returncode == 0:
                        _binary = path
                        break
                except Exception:
                    continue
        if _binary is None:
            _binary = _try_build()
        _binary_checked = True
        log.info("kuyim core: %s", _binary or "python mirror (no rust binary)")
        return _binary


def core_mode():
    return "rust" if binary_path() else "python"


def _run(args, stdin_bytes):
    path = binary_path()
    if not path:
        return None
    try:
        proc = subprocess.run([path] + args, input=stdin_bytes,
                              capture_output=True, timeout=120)
        if proc.returncode != 0:
            log.warning("kuyim-core %s exited %s", args[0], proc.returncode)
            return None
        return proc.stdout
    except Exception as e:
        log.warning("kuyim-core %s failed (%s)", args[0], type(e).__name__)
        return None


US = "\x1f"


def rank_order(query, tracks):
    """Indices of `tracks` in ranked order (Rust primary, Python mirror)."""
    payload = "".join(
        US.join([
            str(t.get("id") or ""),
            str(t.get("source") or ""),
            str(t.get("music_score") or 0),
            str(t.get("title") or t.get("name") or "").replace(US, " ").replace("\n", " "),
            str(t.get("artist") or "").replace(US, " ").replace("\n", " "),
        ]) + "\n"
        for t in tracks
    ).encode("utf-8", "replace")
    out = _run(["rank", query or ""], payload)
    if out is not None:
        try:
            order = [int(x) for x in out.decode("utf-8", "replace").split() if x.strip() != ""]
            if sorted(order) == list(range(len(tracks))):
                return order
            log.warning("rust rank returned invalid permutation; using mirror")
        except ValueError:
            log.warning("rust rank returned non-numeric output; using mirror")
    # Index-based mirror (object identity would collapse a duplicated dict).
    def total(item):
        index, track = item
        bonus = _ranking_py.soundcloud_bonus(track)
        return (-(_ranking_py.relevance_score(query, track) + bonus), index)

    order = [i for i, _ in sorted(enumerate(tracks), key=total)]
    # pin_exact_match on indices (legacy semantics: first exact match only)
    top = 3
    if len(order) > top:
        for pos in range(len(order)):
            if _ranking_py.is_exact_match(query, tracks[order[pos]]):
                if pos >= top:
                    order.insert(top - 1, order.pop(pos))
                break
    return order


def rank_tracks(query, tracks):
    return [tracks[i] for i in rank_order(query, tracks)]


# ---------------------------------------------------------------------------
# Audio sample helpers (enhance / wav) — binary f32le over pipes
# ---------------------------------------------------------------------------

def _f32le_bytes(samples):
    arr = array.array("f", samples)
    if arr.itemsize != 4:  # pragma: no cover - f32 is 4 bytes on all targets
        raise RuntimeError("array('f') is not 4 bytes")
    return arr.tobytes()


def enhance_samples(samples, sample_rate=16000, window_seconds=12):
    """DC-remove, keep loudest window, peak-normalize (Rust primary)."""
    out = _run(["enhance", str(sample_rate), str(window_seconds)], _f32le_bytes(samples))
    if out is not None:
        arr = array.array("f")
        arr.frombytes(out[:len(out) - len(out) % 4])
        return list(arr)
    return _enhance_py(list(samples), sample_rate, window_seconds)


def _enhance_py(samples, sample_rate=16000, window_seconds=12):
    """Exact mirror of the Rust enhance (and legacy _enhance_cpu)."""
    if not samples:
        return []
    mean = sum(samples) / len(samples)
    x = [s - mean for s in samples]
    win = sample_rate * window_seconds
    if win > 0 and len(x) > win:
        hop = max(1, sample_rate // 2)
        csum = [0.0]
        acc = 0.0
        for v in x:
            acc += v * v
            csum.append(acc)
        best_start, best_energy = 0, None
        start = 0
        while start + win <= len(x):
            energy = csum[start + win] - csum[start]
            if best_energy is None or energy > best_energy:
                best_energy, best_start = energy, start
            start += hop
        x = x[best_start:best_start + win]
    peak = max((abs(v) for v in x), default=0.0) or 1e-6
    peak = max(peak, 1e-6)
    scale = 0.95 / peak
    return [v * scale for v in x]


def samples_to_wav(samples, sample_rate=16000):
    out = _run(["wav", str(sample_rate)], _f32le_bytes(samples))
    if out is not None:
        return out
    return _wav_py(list(samples), sample_rate)


def _wav_py(samples, sample_rate=16000):
    import io
    import wave as _wave
    buf = io.BytesIO()
    with _wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        pcm = array.array("h", (int(round(max(-1.0, min(1.0, s)) * 32767)) for s in samples))
        if pcm.itemsize != 2:  # pragma: no cover
            raise RuntimeError("array('h') is not 2 bytes")
        w.writeframes(pcm.tobytes())
    return buf.getvalue()


# ---------------------------------------------------------------------------
# MP3 segment cleaning + bitrate planning — mirrors of the Rust helpers
# ---------------------------------------------------------------------------

_MP3_BITRATES = {
    i: b for i, b in enumerate(zip(
        (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320),
        (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160)))
}
_MP3_RATES = {3: (44100, 48000, 32000), 2: (22050, 24000, 16000), 0: (11025, 12000, 8000)}


def clean_mp3_segment(seg):
    out = _run(["clean-segment"], bytes(seg))
    if out is not None:
        return out
    return _clean_mp3_py(bytes(seg))


def _clean_mp3_py(seg):
    if seg[:3] == b"ID3" and len(seg) > 10:
        size = (seg[6] << 21) | (seg[7] << 14) | (seg[8] << 7) | seg[9]
        if 10 + size <= len(seg):
            seg = seg[10 + size:]
    if len(seg) > 4 and seg[0] == 0xFF and (seg[1] & 0xE0) == 0xE0:
        version, bitrate_idx, rate_idx = (seg[1] >> 3) & 3, seg[2] >> 4, (seg[2] >> 2) & 3
        if version in _MP3_RATES and 0 < bitrate_idx < 15 and rate_idx < 3:
            mpeg1 = version == 3
            bitrate = _MP3_BITRATES[bitrate_idx][0 if mpeg1 else 1] * 1000
            frame_len = (144 if mpeg1 else 72) * bitrate // _MP3_RATES[version][rate_idx] + ((seg[2] >> 1) & 1)
            head = seg[:frame_len]
            if b"Xing" in head or b"Info" in head or b"VBRI" in head:
                seg = seg[frame_len:]
    return seg


_BITRATE_LADDER = (48, 64, 96, 128, 160, 192, 224, 256, 320)


def plan_bitrate(duration_seconds, max_bytes):
    out = _run(["bitrate", str(duration_seconds), str(max_bytes)], b"")
    if out is not None:
        try:
            return int(out.decode().strip())
        except ValueError:
            pass
    return _plan_bitrate_py(duration_seconds, max_bytes)


def _plan_bitrate_py(duration_seconds, max_bytes):
    if not duration_seconds or duration_seconds <= 0 or not max_bytes or max_bytes <= 0:
        return 320
    usable_bits = max_bytes * 0.92 * 8.0
    kbps = usable_bits / duration_seconds / 1000.0
    chosen = 48
    for candidate in _BITRATE_LADDER:
        if candidate <= kbps:
            chosen = candidate
    return chosen
