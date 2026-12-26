"""Optional, rootless Cloudflare WARP egress for YouTube.

This is deliberately opt-in: starting it registers a WARP device and accepts
Cloudflare's terms. The local proxy is never exposed outside the container.

Ported unchanged (logic and pinned usque hashes) from the legacy
``youtube_egress.py`` at the repository root — it was already correct and
tested; Kuyim keeps it behind the ``WARP_ENABLED=1`` opt-in.
"""

import atexit
import hashlib
import io
import json
import logging
import os
from pathlib import Path
import platform
import socket
import stat
import subprocess
import tempfile
import threading
import time
import zipfile

import requests

log = logging.getLogger("musics.warp")

# Pin both version and archive digest; do not execute an unverified download.
# The release is a third-party, unofficial WARP client, not Cloudflare software.
USQUE_VERSION = "4.2.1"
USQUE_ARCHIVES = {
    "x86_64": ("amd64", "4117e20695078af9c11edecd1a826c009bbc7ea0b7f64458612b4198910bc313"),
    "amd64": ("amd64", "4117e20695078af9c11edecd1a826c009bbc7ea0b7f64458612b4198910bc313"),
    "aarch64": ("arm64", "c88b061c2a567f30813d7505637d1fb6fe7ec5898b5b61fd05122409fa5ad925"),
    "arm64": ("arm64", "c88b061c2a567f30813d7505637d1fb6fe7ec5898b5b61fd05122409fa5ad925"),
}
MAX_ARCHIVE_BYTES = 12 * 1024 * 1024
MAX_BINARY_BYTES = 32 * 1024 * 1024
TRACE_URL = "https://www.cloudflare.com/cdn-cgi/trace"


class WarpManager:
    """Supervise an optional usque SOCKS proxy; leave normal traffic untouched."""

    def __init__(self, enabled=False, state_dir=None):
        self.enabled = enabled
        self.state_dir = Path(state_dir or (Path.home() / ".cache" / "musics-warp")).expanduser()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self._process = None
        self._proxy = None

    def start(self):
        if not self.enabled:
            return
        with self._lock:
            if self._thread is not None or self._stop.is_set():
                return
            self._thread = threading.Thread(target=self._supervise, name="youtube-warp", daemon=True)
            self._thread.start()
        atexit.register(self.stop)

    def proxy_url(self):
        """Return the loopback proxy only after a successful WARP traffic probe."""
        with self._lock:
            if self._stop.is_set() or self._process is None or self._process.poll() is not None:
                return None
            return self._proxy

    def stop(self):
        self._stop.set()
        self._stop_child()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2)

    def _private_state(self):
        # Never create device credentials inside this Git checkout, including
        # via a parent symlink that resolves into the checkout.
        project = Path(__file__).resolve().parent
        resolved = self.state_dir.resolve()
        if resolved == project or project in resolved.parents:
            raise RuntimeError("WARP state directory must be outside the repository")
        self.state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.state_dir.is_symlink() or not self.state_dir.is_dir():
            raise RuntimeError("WARP state directory must be a private directory")
        self.state_dir.chmod(0o700)

    @staticmethod
    def _write_private(path, data, mode):
        fd, name = tempfile.mkstemp(prefix=".usque-", dir=path.parent)
        try:
            os.fchmod(fd, mode)
            with os.fdopen(fd, "wb") as output:
                output.write(data)
            os.replace(name, path)
        finally:
            if os.path.exists(name):
                os.unlink(name)

    def _binary(self):
        if platform.system() != "Linux" or platform.machine().lower() not in USQUE_ARCHIVES:
            raise RuntimeError("Unsupported platform for the optional WARP client")
        arch, digest = USQUE_ARCHIVES[platform.machine().lower()]
        name = f"usque_{USQUE_VERSION}_linux_{arch}.zip"
        archive_path = self.state_dir / name
        archive = b""
        try:
            if not archive_path.is_symlink() and archive_path.stat().st_size <= MAX_ARCHIVE_BYTES:
                archive = archive_path.read_bytes()
        except FileNotFoundError:
            pass
        if hashlib.sha256(archive).hexdigest() != digest:
            url = f"https://github.com/Diniboy1123/usque/releases/download/v{USQUE_VERSION}/{name}"
            with requests.Session() as session:
                # Do not inherit an ambient proxy which could point back to usque.
                session.trust_env = False
                with session.get(url, stream=True, timeout=(5, 30)) as response:
                    response.raise_for_status()
                    chunks = bytearray()
                    for chunk in response.iter_content(128 * 1024):
                        chunks.extend(chunk)
                        if len(chunks) > MAX_ARCHIVE_BYTES:
                            raise RuntimeError("WARP archive exceeds size limit")
            archive = bytes(chunks)
            if hashlib.sha256(archive).hexdigest() != digest:
                raise RuntimeError("WARP archive checksum mismatch")
            self._write_private(archive_path, archive, 0o600)
        with zipfile.ZipFile(io.BytesIO(archive)) as zf:
            try:
                entry = zf.getinfo("usque")
            except KeyError as exc:
                raise RuntimeError("WARP archive has no executable") from exc
            if (entry.is_dir() or stat.S_ISLNK(entry.external_attr >> 16) or
                    entry.file_size == 0 or entry.file_size > MAX_BINARY_BYTES):
                raise RuntimeError("Invalid WARP binary in archive")
            # Read exactly one named entry; never extract arbitrary archive paths.
            binary = zf.read(entry)
        path = self.state_dir / f"usque-{USQUE_VERSION}"
        self._write_private(path, binary, 0o700)
        return path

    @staticmethod
    def _validate_identity(path):
        with path.open(encoding="utf-8") as f:
            identity = json.load(f)
        if not all(identity.get(key) for key in ("private_key", "endpoint_pub_key", "ipv4", "ipv6")):
            raise RuntimeError("WARP identity is incomplete")

    def _identity(self, binary):
        path = self.state_dir / "identity.json"
        if path.is_symlink():
            raise RuntimeError("WARP identity cannot be a symlink")
        if not path.exists():
            # Write an incomplete registration separately so a timeout or shutdown
            # cannot leave behind an identity that blocks future startup.
            fd, name = tempfile.mkstemp(prefix=".registration-", dir=self.state_dir)
            os.close(fd)
            try:
                # WARP_ENABLED is explicit consent to this registration and its terms.
                command = [str(binary), "-c", name, "register", "--accept-tos", "--name", "musics"]
                proc = self._spawn(command)
                try:
                    code = proc.wait(timeout=45)
                    if code:
                        raise subprocess.CalledProcessError(code, command)
                finally:
                    self._stop_child()
                self._validate_identity(Path(name))
                with self._lock:
                    if self._stop.is_set():
                        raise RuntimeError("WARP supervisor stopped")
                    os.replace(name, path)
            finally:
                if os.path.exists(name):
                    os.unlink(name)
        path.chmod(0o600)
        # Never silently overwrite a broken or existing registration.
        self._validate_identity(path)
        return path

    def _spawn(self, args):
        # Serialize launch with stop: a late-spawned child must not outlive shutdown.
        with self._lock:
            if self._stop.is_set():
                raise RuntimeError("WARP supervisor stopped")
            proc = subprocess.Popen(
                args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                umask=0o077,
            )
            self._process = proc
            return proc

    @staticmethod
    def _available_port():
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            return sock.getsockname()[1]

    def _launch(self, binary, identity):
        port = self._available_port()
        proxy = f"socks5h://127.0.0.1:{port}"
        self._spawn(
            [str(binary), "-c", str(identity), "socks", "--http2", "--always-reconnect",
             "--bind", "127.0.0.1", "--port", str(port), "--connect-port", "443"]
        )
        return proxy

    @staticmethod
    def _probe(proxy):
        with requests.Session() as session:
            # Force the test through this SOCKS proxy, even if NO_PROXY is set.
            session.trust_env = False
            response = session.get(TRACE_URL, proxies={"http": proxy, "https": proxy}, timeout=(4, 8))
            response.raise_for_status()
            return any(line.strip() in ("warp=on", "warp=plus") for line in response.text.splitlines())

    def _stop_child(self):
        with self._lock:
            self._proxy = None
            proc, self._process = self._process, None
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=3)
            except (OSError, subprocess.TimeoutExpired):
                # It may have exited between poll() and terminate().
                log.warning("Could not stop WARP child cleanly")

    def _supervise(self):
        while not self._stop.is_set():
            stage = "preparing private state"
            try:
                self._private_state()
                stage = "fetching or verifying the pinned client"
                binary = self._binary()
                if self._stop.is_set():
                    break
                stage = "registering or loading the device"
                identity = self._identity(binary)
                if self._stop.is_set():
                    break
                stage = "starting the local proxy"
                proxy = self._launch(binary, identity)
                stage = "checking the WARP tunnel"
                # A listening port alone is not proof that WARP can carry traffic.
                started = time.monotonic()
                healthy = False
                while not self._stop.is_set() and time.monotonic() - started < 15:
                    with self._lock:
                        proc = self._process
                    if proc is None or proc.poll() is not None:
                        break
                    try:
                        if self._probe(proxy):
                            healthy = True
                            break
                    except requests.RequestException:
                        pass
                    self._stop.wait(1)
                if not healthy:
                    raise RuntimeError("WARP connection check failed")
                with self._lock:
                    if self._stop.is_set() or self._process is not proc or proc.poll() is not None:
                        raise RuntimeError("WARP child stopped during health check")
                    self._proxy = proxy
                log.info("Optional WARP proxy is connected; YouTube downloads can try it")
                while not self._stop.wait(60):
                    if self.proxy_url() is None or not self._probe(proxy):
                        raise RuntimeError("WARP connection check failed")
            except Exception as exc:
                if not self._stop.is_set():
                    # No command output, URLs, private keys or access tokens in logs.
                    log.warning("WARP unavailable while %s (%s); continuing without it", stage, type(exc).__name__)
            finally:
                self._stop_child()
            if not self._stop.is_set():
                self._stop.wait(60)
