from __future__ import annotations

import asyncio
from dataclasses import dataclass
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import socket
import ssl
import threading
import time
import winreg
from typing import Iterable, Optional, Set, Tuple

from gpb.sni import extract_sni

INTERNET_SETTINGS_KEY = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"


@dataclass(frozen=True)
class UpstreamProxy:
    scheme: str  # "http" or "socks5"
    host: str
    port: int

    @property
    def label(self) -> str:
        prefix = "socks5://" if self.scheme == "socks5" else ""
        return f"{prefix}{self.host}:{self.port}"


def parse_proxy_string(proxy_str: str) -> Optional[UpstreamProxy]:
    """Parse Windows ProxyServer or URL string into UpstreamProxy.

    Supports:
      - 127.0.0.1:8890
      - http://127.0.0.1:8890
      - socks5://127.0.0.1:7898 / socks://127.0.0.1:7898
      - http=127.0.0.1:8890;https=127.0.0.1:8890;socks=127.0.0.1:7898
    """
    if not proxy_str:
        return None

    raw = proxy_str.strip()
    scheme = "http"

    if "=" in raw and "://" not in raw:
        mapping = {}
        for part in raw.split(";"):
            part = part.strip()
            if "=" in part:
                k, v = part.split("=", 1)
                mapping[k.strip().lower()] = v.strip()
        if "https" in mapping:
            raw = mapping["https"]
        elif "http" in mapping:
            raw = mapping["http"]
        elif "socks" in mapping:
            raw = mapping["socks"]
            scheme = "socks5"
        else:
            return None

    lower = raw.lower()
    for prefix, target_scheme in (
        ("socks5h://", "socks5"),
        ("socks5://", "socks5"),
        ("socks://", "socks5"),
        ("https://", "http"),
        ("http://", "http"),
    ):
        if lower.startswith(prefix):
            scheme = target_scheme
            raw = raw[len(prefix) :]
            break

    raw = raw.split("/", 1)[0].strip()
    if ":" not in raw:
        return None

    host, port_str = raw.rsplit(":", 1)
    host = host.strip("[] ")
    try:
        port = int(port_str)
    except ValueError:
        return None
    if not host or not (1 <= port <= 65535):
        return None

    return UpstreamProxy(scheme=scheme, host=host, port=port)


def get_system_proxy() -> Optional[UpstreamProxy]:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, INTERNET_SETTINGS_KEY) as key:
            enabled, _ = winreg.QueryValueEx(key, "ProxyEnable")
            if not enabled:
                return None
            server, _ = winreg.QueryValueEx(key, "ProxyServer")
            return parse_proxy_string(str(server))
    except OSError:
        return None


@dataclass
class BridgeStats:
    total_connections: int = 0
    active_connections: int = 0
    failed_connections: int = 0
    last_domain: str = ""
    last_proxy: str = ""
    last_error: str = ""


def _build_logger(log_path: Optional[Path]) -> logging.Logger:
    logger = logging.getLogger(f"gpb.proxy.{id(log_path)}")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    logger.handlers.clear()
    if log_path is not None:
        handler = RotatingFileHandler(
            log_path, maxBytes=512 * 1024, backupCount=2, encoding="utf-8"
        )
        handler.setFormatter(
            logging.Formatter("[%(asctime)s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
        )
        logger.addHandler(handler)
    else:
        logger.addHandler(logging.NullHandler())
    return logger


class SniProxyServer:
    def __init__(
        self,
        listen_host: str,
        listen_port: int,
        domains: Iterable[str],
        fallback_proxy: str = "http://127.0.0.1:7897",
        follow_system_proxy: bool = True,
        log_path: Optional[Path] = None,
    ) -> None:
        self.listen_host = listen_host
        self.listen_port = listen_port
        self._lock = threading.Lock()
        self.allowed_domains: Set[str] = {d.strip().lower() for d in domains if d.strip()}
        self.fallback_proxy = parse_proxy_string(fallback_proxy) or UpstreamProxy(
            "http", "127.0.0.1", 7897
        )
        self.follow_system_proxy = follow_system_proxy
        self.stats = BridgeStats()
        self._logger = _build_logger(log_path)
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._server: Optional[asyncio.base_events.Server] = None
        self._thread: Optional[threading.Thread] = None
        self._ready = threading.Event()
        self._startup_error: Optional[Exception] = None

    def update_rules(
        self,
        domains: Iterable[str],
        fallback_proxy: str,
        follow_system_proxy: bool,
    ) -> None:
        parsed = parse_proxy_string(fallback_proxy) or UpstreamProxy("http", "127.0.0.1", 7897)
        with self._lock:
            self.allowed_domains = {d.strip().lower() for d in domains if d.strip()}
            self.fallback_proxy = parsed
            self.follow_system_proxy = follow_system_proxy
        self._logger.info(
            "Reloaded config (follow_system_proxy=%s, fallback=%s, domains=%s)",
            follow_system_proxy,
            parsed.label,
            sorted(self.allowed_domains),
        )

    def resolve_upstream_proxy(self) -> UpstreamProxy:
        with self._lock:
            follow = self.follow_system_proxy
            fallback = self.fallback_proxy
        if follow:
            sys_proxy = get_system_proxy()
            if sys_proxy is not None:
                return sys_proxy
        return fallback

    async def _read_client_hello(
        self, reader: asyncio.StreamReader
    ) -> Tuple[Optional[str], bytes]:
        buf = bytearray()
        while len(buf) < 16384:
            chunk = await asyncio.wait_for(reader.read(4096), timeout=5.0)
            if not chunk:
                break
            buf.extend(chunk)
            sni, need_more = extract_sni(bytes(buf))
            if sni is not None or not need_more:
                return sni, bytes(buf)
        return None, bytes(buf)

    async def _open_http_tunnel(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        target_host: str,
        target_port: int,
    ) -> None:
        req = (
            f"CONNECT {target_host}:{target_port} HTTP/1.1\r\n"
            f"Host: {target_host}:{target_port}\r\n"
            f"Proxy-Connection: Keep-Alive\r\n\r\n"
        ).encode("ascii")
        writer.write(req)
        await writer.drain()

        resp = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=10.0)
        status_line = resp.split(b"\r\n", 1)[0].decode("latin-1", errors="replace")
        if " 200" not in status_line:
            raise ConnectionError(f"HTTP CONNECT failed: {status_line}")

    async def _open_socks5_tunnel(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        target_host: str,
        target_port: int,
    ) -> None:
        writer.write(b"\x05\x01\x00")
        await writer.drain()
        greeting = await asyncio.wait_for(reader.readexactly(2), timeout=5.0)
        if greeting != b"\x05\x00":
            raise ConnectionError(f"SOCKS5 auth rejected: {greeting.hex()}")

        host_bytes = target_host.encode("ascii")
        if len(host_bytes) > 255:
            raise ValueError("Target hostname exceeds SOCKS5 limit")

        req = (
            b"\x05\x01\x00\x03"
            + bytes([len(host_bytes)])
            + host_bytes
            + target_port.to_bytes(2, "big")
        )
        writer.write(req)
        await writer.drain()

        header = await asyncio.wait_for(reader.readexactly(4), timeout=10.0)
        if header[0] != 0x05 or header[1] != 0x00:
            raise ConnectionError(f"SOCKS5 CONNECT failed (rep={header[1]})")

        atyp = header[3]
        if atyp == 0x01:
            await asyncio.wait_for(reader.readexactly(6), timeout=5.0)
        elif atyp == 0x03:
            dlen = (await asyncio.wait_for(reader.readexactly(1), timeout=5.0))[0]
            await asyncio.wait_for(reader.readexactly(dlen + 2), timeout=5.0)
        elif atyp == 0x04:
            await asyncio.wait_for(reader.readexactly(18), timeout=5.0)
        else:
            raise ConnectionError(f"SOCKS5 unknown ATYP: {atyp}")

    async def _pipe(self, src: asyncio.StreamReader, dst: asyncio.StreamWriter) -> None:
        try:
            while True:
                data = await src.read(65536)
                if not data:
                    break
                dst.write(data)
                await dst.drain()
        except (ConnectionError, OSError, asyncio.CancelledError):
            pass
        finally:
            try:
                if dst.can_write_eof():
                    dst.write_eof()
            except Exception:
                pass

    async def _handle_client(
        self, client_reader: asyncio.StreamReader, client_writer: asyncio.StreamWriter
    ) -> None:
        upstream_writer: Optional[asyncio.StreamWriter] = None
        counted_active = False
        try:
            sni, initial_bytes = await self._read_client_hello(client_reader)
            if not sni:
                self._record_failure("invalid_sni")
                self._logger.warning("Rejected connection: missing or invalid TLS SNI")
                return

            with self._lock:
                allowed = sni in self.allowed_domains
            if not allowed:
                self._record_failure(f"blocked:{sni}")
                self._logger.warning("Rejected connection: %s not in allowlist", sni)
                return

            upstream = self.resolve_upstream_proxy()
            if upstream.host == self.listen_host and upstream.port == self.listen_port:
                self._record_failure("proxy_loop")
                self._logger.error("Rejected connection: upstream points to bridge itself")
                return

            upstream_reader, upstream_writer = await asyncio.wait_for(
                asyncio.open_connection(upstream.host, upstream.port), timeout=5.0
            )
            if upstream.scheme == "socks5":
                await self._open_socks5_tunnel(upstream_reader, upstream_writer, sni, 443)
            else:
                await self._open_http_tunnel(upstream_reader, upstream_writer, sni, 443)

            with self._lock:
                self.stats.total_connections += 1
                self.stats.active_connections += 1
                self.stats.last_domain = sni
                self.stats.last_proxy = upstream.label
                self.stats.last_error = ""
            counted_active = True
            self._logger.info("Tunneled %s:443 -> %s", sni, upstream.label)

            upstream_writer.write(initial_bytes)
            await upstream_writer.drain()

            await asyncio.gather(
                self._pipe(client_reader, upstream_writer),
                self._pipe(upstream_reader, client_writer),
                return_exceptions=True,
            )
        except Exception as exc:
            self._record_failure(str(exc))
            self._logger.warning("Connection failed: %s", exc)
        finally:
            if counted_active:
                with self._lock:
                    self.stats.active_connections = max(0, self.stats.active_connections - 1)
            for writer in (upstream_writer, client_writer):
                if writer is not None:
                    try:
                        writer.close()
                    except Exception:
                        pass

    def _record_failure(self, err: str) -> None:
        with self._lock:
            self.stats.failed_connections += 1
            self.stats.last_error = err

    def get_stats(self) -> BridgeStats:
        with self._lock:
            return BridgeStats(
                total_connections=self.stats.total_connections,
                active_connections=self.stats.active_connections,
                failed_connections=self.stats.failed_connections,
                last_domain=self.stats.last_domain,
                last_proxy=self.stats.last_proxy,
                last_error=self.stats.last_error,
            )

    def _run_loop(self) -> None:
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)

        async def _start() -> None:
            self._server = await asyncio.start_server(
                self._handle_client, self.listen_host, self.listen_port
            )

        try:
            self._loop.run_until_complete(_start())
            upstream = self.resolve_upstream_proxy()
            self._logger.info(
                "Listening on %s:%d (upstream=%s, domains=%s)",
                self.listen_host,
                self.listen_port,
                upstream.label,
                sorted(self.allowed_domains),
            )
        except Exception as exc:
            self._startup_error = exc
            self._logger.error("Startup failed: %s", exc)
            self._ready.set()
            return

        self._ready.set()
        try:
            self._loop.run_forever()
        finally:
            if self._server is not None:
                self._server.close()
                try:
                    self._loop.run_until_complete(self._server.wait_closed())
                except Exception:
                    pass
            self._loop.close()
            self._logger.info("Stopped")
            for h in list(self._logger.handlers):
                try:
                    h.close()
                except Exception:
                    pass

    def start(self) -> None:
        self._ready.clear()
        self._startup_error = None
        self._thread = threading.Thread(target=self._run_loop, name="gpb-loop", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=5.0)
        if self._startup_error is not None:
            raise self._startup_error

    def stop(self) -> None:
        if self._loop and self._loop.is_running():
            self._loop.call_soon_threadsafe(self._loop.stop)
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=3.0)


def probe_bridge(
    listen_host: str,
    listen_port: int,
    domain: str = "www.googleapis.com",
    timeout: float = 6.0,
) -> Tuple[bool, int, str]:
    """Perform a real TLS handshake through the local bridge.

    Returns (ok, elapsed_ms, detail).
    """
    t0 = time.perf_counter()
    ctx = ssl.create_default_context()
    try:
        with socket.create_connection((listen_host, listen_port), timeout=timeout) as raw_sock:
            with ctx.wrap_socket(raw_sock, server_hostname=domain) as tls_sock:
                cipher = tls_sock.cipher()
                proto = tls_sock.version() or "TLS"
                elapsed_ms = int((time.perf_counter() - t0) * 1000)
                return True, elapsed_ms, f"{proto} ({cipher[0] if cipher else 'ok'})"
    except Exception as exc:
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        return False, elapsed_ms, str(exc)
