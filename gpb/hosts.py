from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import stat
import subprocess
from typing import Iterable, List, Tuple

from gpb.config import get_app_dir, get_entry_command

HOSTS_PATH = (
    Path(os.environ.get("SystemRoot", r"C:\Windows"))
    / "System32"
    / "drivers"
    / "etc"
    / "hosts"
)
START_MARKER = "# >>> GeminiProxyBridge START >>>"
END_MARKER = "# <<< GeminiProxyBridge END <<<"

SEE_MASK_NOCLOSEPROCESS = 0x00000040
SW_HIDE = 0
INFINITE = 0xFFFFFFFF


class SHELLEXECUTEINFOW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("fMask", wintypes.ULONG),
        ("hwnd", wintypes.HWND),
        ("lpVerb", wintypes.LPCWSTR),
        ("lpFile", wintypes.LPCWSTR),
        ("lpParameters", wintypes.LPCWSTR),
        ("lpDirectory", wintypes.LPCWSTR),
        ("nShow", ctypes.c_int),
        ("hInstApp", wintypes.HANDLE),
        ("lpIDList", wintypes.LPVOID),
        ("lpClass", wintypes.LPCWSTR),
        ("hkeyClass", wintypes.HKEY),
        ("dwHotKey", wintypes.DWORD),
        ("hIconOrMonitor", wintypes.HANDLE),
        ("hProcess", wintypes.HANDLE),
    ]


def _read_lines(path: Path = HOSTS_PATH) -> List[str]:
    if not path.exists():
        return []
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "gbk", "latin-1"):
        try:
            return raw.decode(enc).splitlines()
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace").splitlines()


def _strip_block(lines: List[str]) -> List[str]:
    result: List[str] = []
    inside = False
    for line in lines:
        s = line.strip()
        if s == START_MARKER:
            inside = True
            continue
        if s == END_MARKER:
            inside = False
            continue
        if not inside:
            result.append(line)
    while result and result[-1].strip() == "":
        result.pop()
    return result


def is_hosts_configured(
    listen_host: str, domains: Iterable[str], path: Path = HOSTS_PATH
) -> bool:
    expected = {f"{listen_host} {d.strip().lower()}" for d in domains if d.strip()}
    if not expected:
        return False

    found = set()
    inside = False
    for line in _read_lines(path):
        s = line.strip()
        if s == START_MARKER:
            inside = True
            continue
        if s == END_MARKER:
            inside = False
            continue
        if inside and s and not s.startswith("#"):
            parts = s.split()
            if len(parts) >= 2:
                found.add(f"{parts[0]} {parts[1].lower()}")
    return expected.issubset(found)


def _write_hosts_text(content: str, path: Path = HOSTS_PATH) -> None:
    if path.exists():
        try:
            os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
        except OSError:
            pass
    path.write_text(content, encoding="utf-8")


def _flush_dns() -> None:
    try:
        subprocess.run(
            ["ipconfig", "/flushdns"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            timeout=10,
            check=False,
        )
    except OSError:
        pass


def install_hosts(
    listen_host: str, domains: Iterable[str], path: Path = HOSTS_PATH, flush: bool = True
) -> None:
    base = _strip_block(_read_lines(path))
    block = ["", START_MARKER]
    for d in domains:
        host = d.strip().lower()
        if host:
            block.append(f"{listen_host} {host}")
    block.append(END_MARKER)
    content = "\r\n".join(base + block) + "\r\n"
    _write_hosts_text(content, path)
    if flush:
        _flush_dns()


def uninstall_hosts(path: Path = HOSTS_PATH, flush: bool = True) -> None:
    base = _strip_block(_read_lines(path))
    content = ("\r\n".join(base) + "\r\n") if base else ""
    _write_hosts_text(content, path)
    if flush:
        _flush_dns()


def run_elevated_hosts_action(action: str, timeout_ms: int = 30000) -> Tuple[bool, int]:
    """Run `--hosts <action>` elevated via UAC and wait for completion.

    Returns (launched, exit_code). If the user cancels UAC, returns (False, -1).
    """
    exe, params = get_entry_command(f"--hosts {action}")

    sei = SHELLEXECUTEINFOW()
    sei.cbSize = ctypes.sizeof(SHELLEXECUTEINFOW)
    sei.fMask = SEE_MASK_NOCLOSEPROCESS
    sei.lpVerb = "runas"
    sei.lpFile = exe
    sei.lpParameters = params
    sei.lpDirectory = str(get_app_dir())
    sei.nShow = SW_HIDE

    shell32 = ctypes.windll.shell32
    kernel32 = ctypes.windll.kernel32
    shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(SHELLEXECUTEINFOW)]
    shell32.ShellExecuteExW.restype = wintypes.BOOL
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.GetExitCodeProcess.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    if not shell32.ShellExecuteExW(ctypes.byref(sei)):
        return False, -1

    if not sei.hProcess:
        return True, 0

    try:
        kernel32.WaitForSingleObject(sei.hProcess, timeout_ms)
        exit_code = wintypes.DWORD(1)
        kernel32.GetExitCodeProcess(sei.hProcess, ctypes.byref(exit_code))
        return True, int(exit_code.value)
    finally:
        kernel32.CloseHandle(sei.hProcess)
