# kuyim-core (Rust)

Std-only binary (no crates) implementing the server's hot paths:

| subcommand | input | output | used for |
|---|---|---|---|
| `rank <query>` | US-separated track lines | ranked indices | every search |
| `enhance <sr> <window_s>` | f32le samples | f32le samples | recognition prep |
| `wav <sr>` | f32le samples | WAV bytes | Shazam input |
| `clean-segment` | one MP3 HLS segment | cleaned segment | SoundCloud HLS join |
| `bitrate <dur_s> <max_bytes>` | — | kbps | fit-to-budget transcode |
| `version` | — | `kuyim-core 1.0.0` | health probe |

## Build

```bash
cargo build --release          # or, no network / no Cargo needed:
rustc -O -o kuyim-core src/main.rs
cargo test                     # ranking vectors + unit tests
```

Why std-only: a Gradio-SDK Space has no pre-start build hook and may not
have crates.io access during `app.py` startup. `providers/core_bridge.py`
tries, in order: `$KUYIM_CORE_BIN` / `server/bin/kuyim-core` (prebuilt),
a one-shot `rustc -O` build from this source, then an exact Python
mirror. All three must pass `tests/vectors.txt`.

CI: `.github/workflows/build-rust-core.yml` (repo root) builds and tests
this crate on every change under `rust_core/` and uploads the binary as
an artifact; commit that artifact to `server/bin/kuyim-core` to ship it
to the Space verbatim (musl/static build preferred for portability).

TLS note: byte *processing* is Rust; byte *transport* stays Python
because yt-dlp is a Python library and std-only Rust has no TLS stack.
