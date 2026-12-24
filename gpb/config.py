from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
import sys
from typing import List


DEFAULT_DOMAINS = [
    "www.googleapis.com",
    "accounts.google.com",
    "robinfrontend-pa.googleapis.com",
    "oauth2.googleapis.com",
]


def get_app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def get_entry_command(extra_args: str = "") -> tuple[str, str]:
    """Return (executable, arguments) suitable for Run registry or ShellExecute."""
    if getattr(sys, "frozen", False):
        return str(Path(sys.executable).resolve()), extra_args

    python_exe = Path(sys.executable).resolve()
    pythonw = python_exe.with_name("pythonw.exe")
    exe = str(pythonw if pythonw.exists() else python_exe)
    script = str(get_app_dir() / "bridge.py")
    args = f'"{script}"' + (f" {extra_args}" if extra_args else "")
    return exe, args


@dataclass
class BridgeConfig:
    listen_host: str = "127.0.24.1"
    listen_port: int = 443
    follow_system_proxy: bool = True
    fallback_proxy: str = "http://127.0.0.1:7897"
    domains: List[str] = field(default_factory=lambda: list(DEFAULT_DOMAINS))

    @classmethod
    def load(cls, path: Path | None = None) -> "BridgeConfig":
        cfg_path = path or (get_app_dir() / "config.json")
        if not cfg_path.exists():
            cfg = cls()
            cfg.save(cfg_path)
            return cfg

        with cfg_path.open("r", encoding="utf-8") as f:
            raw = json.load(f)

        domains = [
            str(d).strip().lower()
            for d in raw.get("domains", DEFAULT_DOMAINS)
            if str(d).strip()
        ]
        port = int(raw.get("listen_port", 443))
        if not (1 <= port <= 65535):
            raise ValueError(f"Invalid listen_port: {port}")

        return cls(
            listen_host=str(raw.get("listen_host", "127.0.24.1")).strip(),
            listen_port=port,
            follow_system_proxy=bool(raw.get("follow_system_proxy", True)),
            fallback_proxy=str(raw.get("fallback_proxy", "http://127.0.0.1:7897")).strip(),
            domains=domains or list(DEFAULT_DOMAINS),
        )

    def save(self, path: Path | None = None) -> None:
        cfg_path = path or (get_app_dir() / "config.json")
        payload = {
            "listen_host": self.listen_host,
            "listen_port": self.listen_port,
            "follow_system_proxy": self.follow_system_proxy,
            "fallback_proxy": self.fallback_proxy,
            "domains": self.domains,
        }
        cfg_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
