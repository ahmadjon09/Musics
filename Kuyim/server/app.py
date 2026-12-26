"""Kuyim audio engine — Hugging Face Space entry point (Gradio SDK, ZeroGPU).

The bot lives in tgcloud (Kuyim/bot); this Space is only the audio
engine: search, recognition and byte streaming over /api/v1 (mounted
on the Gradio app, same pattern the legacy bot used for its Mini App).

ZeroGPU reality check: a GPU is allocated only while a @spaces.GPU
function runs, and the visitor who triggers it pays quota (free
accounts ~5 min/day). Audio enhancement takes milliseconds on CPU
(Rust core), so the BOT path never touches the GPU. The one decorated
function below backs the human-facing Identify tab — that keeps the
Space ZeroGPU-legal (at least one decorated function) without burning
quota on every bot recognition. Import `spaces` before torch.
"""

try:
    import spaces  # noqa: I001
except ImportError:  # local dev without the ZeroGPU shim
    import types as _types

    class _GPUMarker:
        def __call__(self, *args, **kwargs):
            def deco(fn):
                return fn
            return deco

        def __get__(self, obj, objtype=None):
            return self

    _spaces = _types.ModuleType("spaces")
    _spaces.GPU = _GPUMarker()
    spaces = _spaces

import logging
import shlex
import subprocess
import threading
import time

import gradio as gr

try:
    import torch
except ImportError:  # local run without torch: GPU tab degrades to CPU mirror
    torch = None

from providers import config, core_bridge, recognize as recognize_mod
from providers import search as search_mod
from providers import soundcloud as sc_mod
from providers import ytdlp_client
from providers.http_api import build_app as build_api_app
from providers.textutil import format_duration

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("kuyim.space")


# ---------------------------------------------------------------------------
# GPU enhancement for the Identify tab (torch mirror of the Rust core)
# ---------------------------------------------------------------------------

def _enhance_torch(samples, device):
    import numpy as np

    x = torch.from_numpy(np.ascontiguousarray(samples, dtype=np.float32)).to(device)
    x = x - x.mean()
    win = config.RECOGNITION_WINDOW_SECONDS * config.SAMPLE_RATE
    if x.numel() > win:
        hop = config.SAMPLE_RATE // 2
        energy = x.double().pow(2)
        csum = torch.cat([torch.zeros(1, dtype=energy.dtype, device=device), energy.cumsum(0)])
        window_energy = csum[win::hop] - csum[:-win:hop]
        start = int(window_energy.argmax().item()) * hop
        x = x[start:start + win]
    peak = x.abs().max().clamp(min=1e-6)
    x = x / peak * 0.95
    return x.float().cpu().numpy()


@spaces.GPU(duration=20)
def enhance_on_gpu(samples):
    """ZeroGPU tab enhancement; falls back to the CPU/Rust mirror."""
    if torch is None:
        return core_bridge.enhance_samples(samples, config.SAMPLE_RATE,
                                           config.RECOGNITION_WINDOW_SECONDS)
    return list(_enhance_torch(samples, "cuda"))


def _enhance_for_ui(samples):
    try:
        return enhance_on_gpu(samples)
    except Exception as e:  # quota/queue issues -> CPU mirror, never fail the tab
        log.warning("GPU enhancement unavailable (%s), using CPU core", type(e).__name__)
        return core_bridge.enhance_samples(samples, config.SAMPLE_RATE,
                                           config.RECOGNITION_WINDOW_SECONDS)


# ---------------------------------------------------------------------------
# Gradio tabs (human-facing only; the bot uses /api/v1)
# ---------------------------------------------------------------------------

def _status_html():
    runtimes = ytdlp_client.js_runtime_status()
    return f"""
    <h3>Kuyim audio engine</h3>
    <p>Core: <b>{core_bridge.core_mode()}</b> · yt-dlp {runtimes['yt_dlp']} ·
    deno: {'yes' if runtimes['deno'] else 'no'} · node: {'yes' if runtimes['node'] else 'no'}</p>
    <p>API token configured: <b>{'yes' if config.KUYIM_API_TOKEN else 'NO — /api/v1 answers 503'}</b> ·
    PO provider: <b>{config.POT_PROVIDER_URL}</b> · WARP: <b>{'on' if config.WARP_ENABLED else 'off'}</b></p>
    <p>Bot API lives at <code>/api/v1/…</code> (Bearer auth). This page is only a status/demo surface.</p>
    """


def ui_search(query, limit=20):
    try:
        tracks = search_mod.search_tracks(query or "", int(limit or 20))
    except Exception as e:
        return f"Search failed: {type(e).__name__}", []
    rows = [[t.get("artist"), t.get("title"), format_duration(t.get("duration")),
             t.get("source"), t.get("url")] for t in tracks]
    return f"{len(rows)} tracks", rows


def ui_identify(audio_path):
    if not audio_path:
        return "Upload an audio/video file first.", None
    try:
        samples = recognize_mod.decode_audio_file(audio_path)
        recognized = recognize_mod.identify_samples(samples, enhance_fn=_enhance_for_ui)
    except ValueError as e:
        return str(e), None
    except Exception as e:
        log.warning("UI identify failed (%s)", type(e).__name__)
        return "Recognition failed.", None
    if not recognized:
        return "Nothing matched.", None
    query, tracks = recognize_mod.search_by_recognition(recognized, limit=15)
    rows = [[t.get("artist"), t.get("title"), format_duration(t.get("duration")),
             t.get("source"), t.get("url")] for t in tracks]
    text = (f"🎵 {recognized['artist']} — {recognized['title']}\n"
            f" via search: {query or '-'}\n{len(rows)} downloadable candidates")
    return text, rows


with gr.Blocks(title="Kuyim audio engine") as demo:
    gr.HTML(_status_html())
    with gr.Tab("Search"):
        q = gr.Textbox(label="Query", placeholder="Artist Title")
        n = gr.Number(label="Limit", value=20, precision=0)
        out_text = gr.Textbox(label="Result", interactive=False)
        out_table = gr.Dataframe(headers=["Artist", "Title", "Duration", "Source", "URL"],
                                 interactive=False)
        gr.Button("Search").click(ui_search, [q, n], [out_text, out_table])
    with gr.Tab("Identify (ZeroGPU enhance)"):
        audio_in = gr.Audio(label="Audio / voice / video file", type="filepath")
        id_text = gr.Textbox(label="Recognition", interactive=False, lines=4)
        id_table = gr.Dataframe(headers=["Artist", "Title", "Duration", "Source", "URL"],
                                interactive=False)
        gr.Button("Identify").click(ui_identify, [audio_in], [id_text, id_table])


# ---------------------------------------------------------------------------
# Local bgutil PO-token provider (optional sidecar inside the Space)
# ---------------------------------------------------------------------------

_bgutil_proc = None


def start_bgutil_provider():
    """Spawn the operator-configured bgutil server command, if any.

    BGUTIL_SERVER_CMD is a full command line, e.g.
    ``node /data/bgutil/server/build/main.js`` after cloning and building
    Brainicism/bgutil-ytdlp-pot-provider. Kept deliberately explicit:
    this module does not guess paths inside a third-party repo.
    """
    global _bgutil_proc
    cmd = config.BGUTIL_SERVER_CMD
    if not cmd:
        return
    try:
        _bgutil_proc = subprocess.Popen(
            shlex.split(cmd), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        log.info("bgutil PO-token provider started (pid %s)", _bgutil_proc.pid)
    except Exception as e:
        log.warning("bgutil provider start failed (%s); continuing without it", type(e).__name__)


def _mount_api():
    try:
        demo.app.mount("/api", build_api_app(), name="kuyim-api")
        log.info("Kuyim API mounted at /api/v1")
    except Exception as e:
        log.error("Failed to mount Kuyim API: %s", e)


def _warm_soundcloud_client():
    try:
        sc_mod.client_id()
    except Exception as e:
        log.info("SoundCloud client_id warmup deferred (%s)", type(e).__name__)


if __name__ == "__main__":
    ytdlp_client.start_warp()  # no-op unless WARP_ENABLED=1
    start_bgutil_provider()
    threading.Thread(target=_warm_soundcloud_client, daemon=True).start()
    # Gradio recreates the ASGI app inside launch(); mount onto the final
    # app object afterwards (legacy-proven pattern on this Space).
    demo.launch(prevent_thread_lock=True)
    _mount_api()
    try:
        while True:
            time.sleep(3600)
    except (KeyboardInterrupt, OSError):
        pass
