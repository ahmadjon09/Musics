import hashlib
import io
import json
import os
from pathlib import Path
import socketserver
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import MagicMock, Mock, patch
import zipfile

import yt_dlp

import youtube_egress
from youtube_egress import WarpManager


def archive_with(binary=b"fake usque binary"):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as archive:
        archive.writestr('usque', binary)
    return buf.getvalue()


def fake_session(body):
    response = MagicMock()
    response.__enter__.return_value = response
    response.iter_content.return_value = [body]
    session = MagicMock()
    session.__enter__.return_value = session
    session.get.return_value = response
    return session


def read_exact(conn, n):
    data = b''
    while len(data) < n:
        part = conn.recv(n - len(data))
        if not part:
            raise EOFError('connection closed')
        data += part
    return data


class SocksTraceHandler(socketserver.BaseRequestHandler):
    def handle(self):
        version, count = read_exact(self.request, 2)
        if version != 5:
            return
        read_exact(self.request, count)
        self.request.sendall(b'\x05\x00')
        version, command, _reserved, address_type = read_exact(self.request, 4)
        if version != 5 or command != 1 or address_type != 3:
            return
        host = read_exact(self.request, read_exact(self.request, 1)[0]).decode('ascii')
        read_exact(self.request, 2)  # target port
        self.server.hosts.append(host)
        self.request.sendall(b'\x05\x00\x00\x01\x7f\x00\x00\x01\x00\x00')
        request = b''
        while b'\r\n\r\n' not in request:
            chunk = self.request.recv(4096)
            if not chunk:
                return
            request += chunk
        body = self.server.body
        self.request.sendall(b'HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nContent-Length: '
                             + str(len(body)).encode() + b'\r\nConnection: close\r\n\r\n' + body)


class ThreadedSocksServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


class WarpTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.manager = WarpManager(enabled=True, state_dir=Path(self.temp.name) / 'state')
        self.manager._private_state()

    def test_disabled_manager_has_no_side_effects(self):
        manager = WarpManager(enabled=False, state_dir=Path(self.temp.name) / 'disabled')
        with patch('youtube_egress.requests.Session') as network, \
             patch('youtube_egress.subprocess.Popen') as popen:
            manager.start()
            self.assertIsNone(manager.proxy_url())
            self.assertFalse(manager.state_dir.exists())
            network.assert_not_called()
            popen.assert_not_called()

    def test_state_rejects_repository_and_symlink_locations(self):
        project = Path(youtube_egress.__file__).resolve().parent
        with self.assertRaisesRegex(RuntimeError, 'outside the repository'):
            WarpManager(enabled=True, state_dir=project / '.warp-secret')._private_state()
        self.assertFalse((project / '.warp-secret').exists())
        link = Path(self.temp.name) / 'link'
        link.symlink_to(self.manager.state_dir, target_is_directory=True)
        with self.assertRaisesRegex(RuntimeError, 'private directory'):
            WarpManager(enabled=True, state_dir=link)._private_state()

    def test_download_is_pinned_bounded_and_private(self):
        data = archive_with()
        digest = hashlib.sha256(data).hexdigest()
        session = fake_session(data)
        with patch.dict(youtube_egress.USQUE_ARCHIVES, {'x86_64': ('amd64', digest)}, clear=True), \
             patch('youtube_egress.platform.system', return_value='Linux'), \
             patch('youtube_egress.platform.machine', return_value='x86_64'), \
             patch('youtube_egress.requests.Session', return_value=session):
            binary = self.manager._binary()
            self.assertEqual(binary.read_bytes(), b'fake usque binary')
            self.assertEqual(binary.stat().st_mode & 0o777, 0o700)
            self.assertEqual(self.manager.state_dir.stat().st_mode & 0o777, 0o700)
            self.assertFalse(session.trust_env)
            self.assertIn('/v4.2.1/usque_4.2.1_linux_amd64.zip', session.get.call_args.args[0])
            session.get.reset_mock()
            binary.write_bytes(b'tampered local executable')
            # The verified archive, not the cached executable, supplies every launch.
            self.assertEqual(self.manager._binary().read_bytes(), b'fake usque binary')
            session.get.assert_not_called()
            archive = self.manager.state_dir / 'usque_4.2.1_linux_amd64.zip'
            archive.write_bytes(b'corrupted archive')
            self.assertEqual(self.manager._binary().read_bytes(), b'fake usque binary')
            session.get.assert_called_once()

    def test_wrong_checksum_or_unsupported_architecture_never_runs(self):
        session = fake_session(archive_with())
        with patch.dict(youtube_egress.USQUE_ARCHIVES, {'x86_64': ('amd64', '0' * 64)}, clear=True), \
             patch('youtube_egress.platform.system', return_value='Linux'), \
             patch('youtube_egress.platform.machine', return_value='x86_64'), \
             patch('youtube_egress.requests.Session', return_value=session):
            with self.assertRaisesRegex(RuntimeError, 'checksum'):
                self.manager._binary()
            self.assertFalse((self.manager.state_dir / 'usque-4.2.1').exists())
        with patch('youtube_egress.platform.system', return_value='Linux'), \
             patch('youtube_egress.platform.machine', return_value='unsupported'), \
             patch('youtube_egress.requests.Session') as network:
            with self.assertRaisesRegex(RuntimeError, 'Unsupported'):
                self.manager._binary()
            network.assert_not_called()

    def test_unsafe_archives_are_not_extracted_or_run(self):
        unsafe = io.BytesIO()
        with zipfile.ZipFile(unsafe, 'w') as zf:
            zf.writestr('../usque', b'unsafe')
        missing = unsafe.getvalue()
        symlink = io.BytesIO()
        with zipfile.ZipFile(symlink, 'w') as zf:
            entry = zipfile.ZipInfo('usque')
            entry.create_system = 3
            entry.external_attr = 0o120777 << 16
            zf.writestr(entry, '../outside')
        for data, error in ((missing, 'no executable'), (symlink.getvalue(), 'Invalid')):
            digest = hashlib.sha256(data).hexdigest()
            session = fake_session(data)
            with self.subTest(error=error), \
                 patch.dict(youtube_egress.USQUE_ARCHIVES, {'x86_64': ('amd64', digest)}, clear=True), \
                 patch('youtube_egress.platform.system', return_value='Linux'), \
                 patch('youtube_egress.platform.machine', return_value='x86_64'), \
                 patch('youtube_egress.requests.Session', return_value=session):
                with self.assertRaisesRegex(RuntimeError, error):
                    self.manager._binary()
                self.assertFalse((self.manager.state_dir / 'usque-4.2.1').exists())
                self.assertFalse((self.manager.state_dir.parent / 'usque').exists())
        data = archive_with(b'too long')
        digest = hashlib.sha256(data).hexdigest()
        with patch.dict(youtube_egress.USQUE_ARCHIVES, {'x86_64': ('amd64', digest)}, clear=True), \
             patch('youtube_egress.platform.system', return_value='Linux'), \
             patch('youtube_egress.platform.machine', return_value='x86_64'), \
             patch('youtube_egress.MAX_BINARY_BYTES', 1), \
             patch('youtube_egress.requests.Session', return_value=fake_session(data)):
            with self.assertRaisesRegex(RuntimeError, 'Invalid'):
                self.manager._binary()

    def test_registration_is_opt_in_private_and_never_overwrites_identity(self):
        identity_data = {'private_key': 'private', 'endpoint_pub_key': 'public',
                         'ipv4': '172.16.0.2', 'ipv6': '2606:4700::1'}
        def register(args, **kwargs):
            Path(args[2]).write_text(json.dumps(identity_data), encoding='utf-8')
            proc = Mock()
            proc.wait.return_value = 0
            proc.poll.return_value = 0
            return proc
        with patch('youtube_egress.subprocess.Popen', side_effect=register) as popen:
            identity = self.manager._identity(Path('/tmp/usque'))
            self.assertEqual(identity.stat().st_mode & 0o777, 0o600)
            self.assertIn('--accept-tos', popen.call_args.args[0])
            self.assertEqual(popen.call_args.kwargs['umask'], 0o077)
            self.assertNotEqual(popen.call_args.args[0][2], str(identity))
            self.manager._identity(Path('/tmp/usque'))
            popen.assert_called_once()
            identity.write_text('{}', encoding='utf-8')
            with self.assertRaisesRegex(RuntimeError, 'incomplete'):
                self.manager._identity(Path('/tmp/usque'))
            popen.assert_called_once()  # broken identities are not silently replaced

    def test_failed_registration_removes_partial_credentials(self):
        proc = Mock()
        proc.wait.return_value = 1
        proc.poll.return_value = 1
        def register(args, **_):
            Path(args[2]).write_text('{incomplete', encoding='utf-8')
            return proc
        with patch('youtube_egress.subprocess.Popen', side_effect=register):
            with self.assertRaises(subprocess.CalledProcessError):
                self.manager._identity(Path('/tmp/usque'))
        self.assertFalse((self.manager.state_dir / 'identity.json').exists())
        self.assertEqual(list(self.manager.state_dir.glob('.registration-*')), [])

    def test_stop_cancels_registration_and_prevents_late_launch(self):
        created = threading.Event()
        finished = threading.Event()
        errors = []
        class BlockingProcess:
            def poll(self):
                return -15 if finished.is_set() else None
            def wait(self, timeout):
                if not finished.wait(timeout):
                    raise subprocess.TimeoutExpired('register', timeout)
                return -15
            def terminate(self):
                finished.set()
            def kill(self):
                finished.set()
        def register(args, **_):
            Path(args[2]).write_text('{unfinished', encoding='utf-8')
            created.set()
            return BlockingProcess()
        def run_identity():
            try:
                self.manager._identity(Path('/tmp/usque'))
            except Exception as exc:
                errors.append(exc)
        with patch('youtube_egress.subprocess.Popen', side_effect=register) as popen:
            thread = threading.Thread(target=run_identity)
            thread.start()
            self.assertTrue(created.wait(1))
            self.manager.stop()
            thread.join(timeout=2)
            self.assertFalse(thread.is_alive())
            self.assertTrue(errors)
            self.assertFalse((self.manager.state_dir / 'identity.json').exists())
            self.assertEqual(list(self.manager.state_dir.glob('.registration-*')), [])
            with self.assertRaisesRegex(RuntimeError, 'stopped'):
                self.manager._launch(Path('/tmp/usque'), Path('/tmp/identity'))
            popen.assert_called_once()

    def test_launch_is_loopback_http2_and_never_disables_tls_checks(self):
        proc = Mock()
        proc.poll.return_value = None
        with patch('youtube_egress.subprocess.Popen', return_value=proc) as popen:
            proxy = self.manager._launch(Path('/tmp/usque'), Path('/tmp/identity'))
        args = popen.call_args.args[0]
        self.assertEqual(args[3], 'socks')
        self.assertIn('--http2', args)
        self.assertIn('--always-reconnect', args)
        self.assertNotIn('--insecure', args)
        self.assertEqual(args[args.index('--bind') + 1], '127.0.0.1')
        self.assertEqual(args[args.index('--connect-port') + 1], '443')
        self.assertTrue(proxy.startswith('socks5h://127.0.0.1:'))
        self.assertIsNone(self.manager.proxy_url())  # socket start is not a health check
        self.manager._proxy = proxy
        self.assertEqual(self.manager.proxy_url(), proxy)
        proc.poll.return_value = 1
        self.assertIsNone(self.manager.proxy_url())

    def test_supervisor_publishes_proxy_only_after_successful_probe(self):
        proc = Mock()
        proc.poll.return_value = None
        self.manager._private_state = Mock()
        self.manager._binary = Mock(return_value=Path('/tmp/usque'))
        self.manager._identity = Mock(return_value=Path('/tmp/identity'))
        observed = threading.Event()
        def launch(*_):
            self.manager._process = proc
            return 'socks5h://127.0.0.1:12345'
        def probe(_):
            self.assertIsNone(self.manager.proxy_url())
            observed.set()
            return True
        self.manager._launch = launch
        self.manager._probe = probe
        self.manager.start()
        self.assertTrue(observed.wait(1))
        deadline = time.monotonic() + 2
        while self.manager.proxy_url() is None and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(self.manager.proxy_url(), 'socks5h://127.0.0.1:12345')
        self.manager.stop()
        self.assertIsNone(self.manager.proxy_url())
        proc.terminate.assert_called_once()

    def test_failed_probe_leaves_proxy_unpublished(self):
        proc = Mock()
        proc.poll.return_value = None
        self.manager._private_state = Mock()
        self.manager._binary = Mock(return_value=Path('/tmp/usque'))
        self.manager._identity = Mock(return_value=Path('/tmp/identity'))
        def launch(*_):
            self.manager._process = proc
            return 'socks5h://127.0.0.1:12345'
        def fail(_):
            self.manager._stop.set()
            return False
        self.manager._launch = launch
        self.manager._probe = fail
        self.manager.start()
        self.manager._thread.join(timeout=2)
        self.assertIsNone(self.manager.proxy_url())
        proc.terminate.assert_called_once()

    def test_startup_failure_is_asynchronous_and_keeps_direct_available(self):
        attempted = threading.Event()
        def fail():
            attempted.set()
            raise OSError('network unavailable')
        self.manager._binary = fail
        self.manager.start()
        self.assertTrue(attempted.wait(1))
        self.assertIsNone(self.manager.proxy_url())
        self.manager.stop()
        self.assertFalse(self.manager._thread.is_alive())

    def test_health_failure_unpublishes_proxy_and_stops_child(self):
        proc = Mock()
        proc.poll.return_value = None
        self.manager._private_state = Mock()
        self.manager._binary = Mock(return_value=Path('/tmp/usque'))
        self.manager._identity = Mock(return_value=Path('/tmp/identity'))
        def launch(*_):
            self.manager._process = proc
            return 'socks5h://127.0.0.1:12345'
        self.manager._launch = launch
        self.manager._probe = Mock(side_effect=[True, False])
        class FakeStop:
            stopped = False
            waits = 0
            def is_set(self):
                return self.stopped
            def wait(self, timeout):
                self.waits += 1
                # One periodic health check, then stop instead of waiting for retry.
                self.stopped = self.waits >= 2
                return self.stopped
        self.manager._stop = FakeStop()
        self.manager._supervise()
        self.assertEqual(self.manager._probe.call_count, 2)
        self.assertIsNone(self.manager.proxy_url())
        proc.terminate.assert_called_once()

    def test_end_to_end_with_a_local_fake_usque_process(self):
        # Exercises the real executable/registration/supervisor lifecycle, without
        # registering a real WARP device or contacting Cloudflare/YouTube.
        fake_binary = b'''#!/usr/bin/env python3
import json, socketserver, sys
args = sys.argv[1:]
path = args[1]
if args[2] == "register":
    assert "--accept-tos" in args
    with open(path, "w") as out:
        json.dump({"private_key":"fake", "endpoint_pub_key":"fake", "ipv4":"127.0.0.1", "ipv6":"::1"}, out)
    sys.exit(0)
assert args[2] == "socks" and "--http2" in args
host = args[args.index("--bind") + 1]
port = int(args[args.index("--port") + 1])
def receive(sock, size):
    data = b""
    while len(data) < size:
        part = sock.recv(size - len(data))
        if not part: raise EOFError()
        data += part
    return data
class Handler(socketserver.BaseRequestHandler):
    def handle(self):
        version, count = receive(self.request, 2)
        receive(self.request, count)
        self.request.sendall(b"\\x05\\x00")
        version, command, reserved, kind = receive(self.request, 4)
        assert kind == 3
        receive(self.request, receive(self.request, 1)[0] + 2)
        self.request.sendall(b"\\x05\\x00\\x00\\x01\\x7f\\x00\\x00\\x01\\x00\\x00")
        request = b""
        while b"\\r\\n\\r\\n" not in request:
            request += self.request.recv(4096)
        body = b"warp=on\\n"
        self.request.sendall(b"HTTP/1.1 200 OK\\r\\nContent-Length: " + str(len(body)).encode() + b"\\r\\nConnection: close\\r\\n\\r\\n" + body)
class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True
Server((host, port), Handler).serve_forever()
'''
        data = archive_with(fake_binary)
        digest = hashlib.sha256(data).hexdigest()
        (self.manager.state_dir / 'usque_4.2.1_linux_amd64.zip').write_bytes(data)
        self.addCleanup(self.manager.stop)
        with patch.dict(youtube_egress.USQUE_ARCHIVES, {'x86_64': ('amd64', digest)}, clear=True), \
             patch('youtube_egress.platform.system', return_value='Linux'), \
             patch('youtube_egress.platform.machine', return_value='x86_64'), \
             patch('youtube_egress.TRACE_URL', 'http://trace.example.test/cdn-cgi/trace'):
            self.manager.start()
            deadline = time.monotonic() + 5
            while self.manager.proxy_url() is None and time.monotonic() < deadline:
                time.sleep(0.02)
            proxy = self.manager.proxy_url()
            self.assertIsNotNone(proxy)
            self.assertTrue(self.manager._probe(proxy))
            identity = self.manager.state_dir / 'identity.json'
            self.assertEqual(identity.stat().st_mode & 0o777, 0o600)
            self.assertEqual(json.loads(identity.read_text())['private_key'], 'fake')
            process = self.manager._process
            self.manager.stop()
            self.assertIsNone(self.manager.proxy_url())
            self.assertIsNotNone(process.poll())

    def test_real_loopback_socks_probe_and_ytdlp_use_remote_dns(self):
        server = ThreadedSocksServer(('127.0.0.1', 0), SocksTraceHandler)
        server.body = b'fl=1\nwarp=on\n'
        server.hosts = []
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        proxy = f'socks5h://127.0.0.1:{server.server_address[1]}'
        url = 'http://trace.example.test/cdn-cgi/trace'
        with patch('youtube_egress.TRACE_URL', url), patch.dict(os.environ, {'NO_PROXY': '*'}):
            self.assertTrue(self.manager._probe(proxy))
            with yt_dlp.YoutubeDL({'quiet': True, 'proxy': proxy}) as ydl:
                self.assertIn(b'warp=on', ydl.urlopen(url).read())
            server.body = b'warp=off\n'
            self.assertFalse(self.manager._probe(proxy))
        self.assertEqual(server.hosts, ['trace.example.test'] * 3)


if __name__ == '__main__':
    unittest.main()
