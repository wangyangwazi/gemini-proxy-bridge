from __future__ import annotations

import argparse
import sys
import time

from gpb import __version__
from gpb.config import BridgeConfig, get_app_dir
from gpb.hosts import install_hosts, is_hosts_configured, uninstall_hosts
from gpb.proxy import SniProxyServer, probe_bridge
from gpb.tray import TrayApp, acquire_single_instance_mutex, show_message


def _handle_hosts_cli(action: str, cfg: BridgeConfig) -> int:
    if action == "status":
        ok = is_hosts_configured(cfg.listen_host, cfg.domains)
        print("configured" if ok else "not_configured")
        return 0 if ok else 2
    if action == "install":
        install_hosts(cfg.listen_host, cfg.domains)
        print("installed")
        return 0
    if action == "uninstall":
        uninstall_hosts()
        print("uninstalled")
        return 0
    return 1


def _handle_check_cli(cfg: BridgeConfig) -> int:
    hosts_ok = is_hosts_configured(cfg.listen_host, cfg.domains)
    print(f"hosts: {'ok' if hosts_ok else 'not configured'}")
    target = cfg.domains[0] if cfg.domains else "www.googleapis.com"
    ok, ms, detail = probe_bridge(cfg.listen_host, cfg.listen_port, target)
    if ok:
        print(f"bridge ({cfg.listen_host}:{cfg.listen_port}) -> {target}: OK ({ms}ms, {detail})")
        return 0
    print(f"bridge ({cfg.listen_host}:{cfg.listen_port}) -> {target}: FAILED ({detail})", file=sys.stderr)
    return 1


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="gemini-proxy-bridge",
        description="Local TLS SNI passthrough bridge for the Gemini Windows desktop app.",
    )
    parser.add_argument("--headless", action="store_true", help="Run without system tray icon.")
    parser.add_argument(
        "--hosts",
        choices=("install", "uninstall", "status"),
        help="Manage Windows hosts entries and exit.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Check hosts state and test TLS connectivity through the running bridge.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    cfg = BridgeConfig.load()

    if args.hosts:
        return _handle_hosts_cli(args.hosts, cfg)
    if args.check:
        return _handle_check_cli(cfg)

    mutex = acquire_single_instance_mutex()
    if mutex is None:
        if not args.headless:
            show_message("GeminiProxyBridge 已在系统托盘中运行。")
        else:
            print("GeminiProxyBridge is already running.", file=sys.stderr)
        return 0

    server = SniProxyServer(
        listen_host=cfg.listen_host,
        listen_port=cfg.listen_port,
        domains=cfg.domains,
        fallback_proxy=cfg.fallback_proxy,
        follow_system_proxy=cfg.follow_system_proxy,
        log_path=get_app_dir() / "bridge.log",
    )

    try:
        server.start()
    except OSError as exc:
        msg = f"无法监听 {cfg.listen_host}:{cfg.listen_port}：\n{exc}"
        if args.headless:
            print(msg, file=sys.stderr)
        else:
            show_message(msg, "GeminiProxyBridge 启动失败", error=True)
        return 1

    try:
        if args.headless:
            upstream = server.resolve_upstream_proxy()
            print(f"Listening on {cfg.listen_host}:{cfg.listen_port} -> {upstream.label}")
            while True:
                time.sleep(1)
        else:
            TrayApp(cfg, server).run()
    except KeyboardInterrupt:
        pass
    finally:
        server.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
