from __future__ import annotations

import asyncio
from pathlib import Path
import socket
import tempfile
import threading
import unittest

from gpb.hosts import install_hosts, is_hosts_configured, uninstall_hosts
from gpb.proxy import SniProxyServer, UpstreamProxy, parse_proxy_string, probe_bridge
from gpb.sni import extract_sni


def build_client_hello(hostname: str | None) -> bytes:
    extensions = b""
    if hostname is not None:
        host_bytes = hostname.encode("ascii")
        entry = b"\x00" + len(host_bytes).to_bytes(2, "big") + host_bytes
        sni_list = len(entry).to_bytes(2, "big") + entry
        extensions = b"\x00\x00" + len(sni_list).to_bytes(2, "big") + sni_list

    body = (
        b"\x03\x03"
        + b"\x00" * 32
        + b"\x00"
        + b"\x00\x02\x13\x01"
        + b"\x01\x00"
        + len(extensions).to_bytes(2, "big")
        + extensions
    )
    hs = b"\x01" + len(body).to_bytes(3, "big") + body
    return b"\x16\x03\x01" + len(hs).to_bytes(2, "big") + hs


class TestSni(unittest.TestCase):
    def test_valid_sni(self) -> None:
        sni, more = extract_sni(build_client_hello("WWW.GOOGLEAPIS.COM"))
        self.assertEqual(sni, "www.googleapis.com")
        self.assertFalse(more)

    def test_fragmented(self) -> None:
        raw = build_client_hello("accounts.google.com")
        sni, more = extract_sni(raw[:16])
        self.assertIsNone(sni)
        self.assertTrue(more)

    def test_missing_sni(self) -> None:
        sni, more = extract_sni(build_client_hello(None))
        self.assertIsNone(sni)
        self.assertFalse(more)

    def test_non_tls(self) -> None:
        sni, more = extract_sni(b"GET / HTTP/1.1\r\nHost: example.com\r\n\r\n")
        self.assertIsNone(sni)
        self.assertFalse(more)


class TestProxyParser(unittest.TestCase):
    def test_formats(self) -> None:
        self.assertEqual(
            parse_proxy_string("127.0.0.1:8890"),
            UpstreamProxy("http", "127.0.0.1", 8890),
        )
        self.assertEqual(
            parse_proxy_string("http://127.0.0.1:7897"),
            UpstreamProxy("http", "127.0.0.1", 7897),
        )
        self.assertEqual(
            parse_proxy_string("socks5://127.0.0.1:7898"),
            UpstreamProxy("socks5", "127.0.0.1", 7898),
        )
        self.assertEqual(
            parse_proxy_string("http=127.0.0.1:8890;https=127.0.0.1:8891"),
            UpstreamProxy("http", "127.0.0.1", 8891),
        )
        self.assertEqual(
            parse_proxy_string("socks=127.0.0.1:10808"),
            UpstreamProxy("socks5", "127.0.0.1", 10808),
        )
        self.assertIsNone(parse_proxy_string(""))
        self.assertIsNone(parse_proxy_string("invalid"))


class TestHostsFile(unittest.TestCase):
    def test_install_uninstall_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            hosts_file = Path(tmp) / "hosts"
            hosts_file.write_text("127.0.0.1 localhost\r\n", encoding="utf-8")
            domains = ["www.googleapis.com", "accounts.google.com"]

            self.assertFalse(is_hosts_configured("127.0.24.1", domains, path=hosts_file))

            install_hosts("127.0.24.1", domains, path=hosts_file, flush=False)
            install_hosts("127.0.24.1", domains, path=hosts_file, flush=False)
            self.assertTrue(is_hosts_configured("127.0.24.1", domains, path=hosts_file))
            content = hosts_file.read_text(encoding="utf-8")
            self.assertEqual(content.count("127.0.24.1 www.googleapis.com"), 1)
            self.assertIn("127.0.0.1 localhost", content)

            uninstall_hosts(path=hosts_file, flush=False)
            self.assertFalse(is_hosts_configured("127.0.24.1", domains, path=hosts_file))
            self.assertEqual(hosts_file.read_text(encoding="utf-8").strip(), "127.0.0.1 localhost")


class _MockProxyBase:
    """Tiny local HTTP CONNECT / SOCKS5 echo proxy for offline tunnel tests."""

    def __init__(self, mode: str) -> None:
        self.mode = mode
        self.port = 0
        self.seen_targets: list[tuple[str, int]] = []
        self._loop = asyncio.new_event_loop()
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    async def _handle(self, r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        try:
            if self.mode == "http":
                req = await r.readuntil(b"\r\n\r\n")
                first = req.split(b"\r\n", 1)[0].decode("ascii")
                target = first.split()[1]
                host, port = target.rsplit(":", 1)
                self.seen_targets.append((host, int(port)))
                w.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                await w.drain()
            else:
                ver_n = await r.readexactly(2)
                await r.readexactly(ver_n[1])
                w.write(b"\x05\x00")
                await w.drain()
                hdr = await r.readexactly(4)
                assert hdr[3] == 0x03
                dlen = (await r.readexactly(1))[0]
                host = (await r.readexactly(dlen)).decode("ascii")
                port = int.from_bytes(await r.readexactly(2), "big")
                self.seen_targets.append((host, port))
                w.write(b"\x05\x00\x00\x01\x7f\x00\x00\x01\x00\x00")
                await w.drain()

            # Echo back ClientHello so caller verifies end-to-end payload integrity
            data = await r.read(4096)
            w.write(b"ECHO:" + data)
            await w.drain()
        finally:
            w.close()

    def _run(self) -> None:
        asyncio.set_event_loop(self._loop)

        async def _start():
            srv = await asyncio.start_server(self._handle, "127.0.0.1", 0)
            self.port = srv.sockets[0].getsockname()[1]
            return srv

        srv = self._loop.run_until_complete(_start())
        self._ready.set()
        try:
            self._loop.run_forever()
        finally:
            srv.close()
            self._loop.run_until_complete(srv.wait_closed())
            self._loop.close()

    def start(self) -> None:
        self._thread.start()
        self._ready.wait(timeout=3.0)

    def stop(self) -> None:
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(timeout=3.0)


class TestMockTunnels(unittest.TestCase):
    def _pick_free_port(self) -> int:
        with socket.socket() as s:
            s.bind(("127.0.24.1", 0))
            return s.getsockname()[1]

    def _run_tunnel_case(self, mode: str) -> None:
        upstream = _MockProxyBase(mode)
        upstream.start()
        bridge_port = self._pick_free_port()
        proxy_url = f"{'socks5' if mode == 'socks5' else 'http'}://127.0.0.1:{upstream.port}"
        bridge = SniProxyServer(
            listen_host="127.0.24.1",
            listen_port=bridge_port,
            domains=["www.googleapis.com"],
            fallback_proxy=proxy_url,
            follow_system_proxy=False,
        )
        bridge.start()
        try:
            hello = build_client_hello("www.googleapis.com")
            with socket.create_connection(("127.0.24.1", bridge_port), timeout=3.0) as sock:
                sock.sendall(hello)
                resp = sock.recv(4096)
            self.assertEqual(resp, b"ECHO:" + hello)
            self.assertEqual(upstream.seen_targets, [("www.googleapis.com", 443)])

            # Non-allowlisted domain should be dropped without hitting upstream
            bad_hello = build_client_hello("example.com")
            with socket.create_connection(("127.0.24.1", bridge_port), timeout=3.0) as sock:
                sock.sendall(bad_hello)
                self.assertEqual(sock.recv(1024), b"")
            self.assertEqual(len(upstream.seen_targets), 1)
        finally:
            bridge.stop()
            upstream.stop()

    def test_http_connect_tunnel(self) -> None:
        self._run_tunnel_case("http")

    def test_socks5_tunnel(self) -> None:
        self._run_tunnel_case("socks5")


if __name__ == "__main__":
    unittest.main(verbosity=2)
