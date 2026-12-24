from __future__ import annotations

import ctypes
from ctypes import wintypes
import subprocess
import threading
import winreg

from gpb import __version__
from gpb.config import BridgeConfig, get_app_dir, get_entry_command
from gpb.hosts import is_hosts_configured, run_elevated_hosts_action
from gpb.icon import generate_icon
from gpb.proxy import SniProxyServer, probe_bridge

AUTOSTART_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
AUTOSTART_NAME = "GeminiProxyBridge"
MUTEX_NAME = "Local\\GeminiProxyBridgeSingleton"

WM_NULL = 0x0000
WM_DESTROY = 0x0002
WM_COMMAND = 0x0111
WM_USER = 0x0400
WM_TRAYICON = WM_USER + 20
WM_LBUTTONUP = 0x0202
WM_RBUTTONUP = 0x0205
WM_CONTEXTMENU = 0x007B

NIM_ADD = 0x00000000
NIM_MODIFY = 0x00000001
NIM_DELETE = 0x00000002
NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004
NIF_INFO = 0x00000010
NIIF_INFO = 0x00000001
NIIF_WARNING = 0x00000002

IMAGE_ICON = 1
LR_LOADFROMFILE = 0x00000010
LR_DEFAULTSIZE = 0x00000040

MF_STRING = 0x00000000
MF_GRAYED = 0x00000001
MF_CHECKED = 0x00000008
MF_SEPARATOR = 0x00000800
TPM_LEFTALIGN = 0x0000
TPM_BOTTOMALIGN = 0x0020
TPM_RIGHTBUTTON = 0x0002

MB_OK = 0x00000000
MB_ICONERROR = 0x00000010
MB_ICONINFORMATION = 0x00000040

ID_INSTALL_HOSTS = 1001
ID_UNINSTALL_HOSTS = 1002
ID_PROBE = 1003
ID_RELOAD_CONFIG = 1004
ID_TOGGLE_AUTOSTART = 1005
ID_OPEN_LOG = 1006
ID_OPEN_DIR = 1007
ID_EXIT = 1008

LRESULT = ctypes.c_ssize_t
WPARAM = ctypes.c_size_t
LPARAM = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, WPARAM, LPARAM)


class WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HANDLE),
        ("hIcon", wintypes.HANDLE),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HANDLE),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
    ]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hWnd", wintypes.HWND),
        ("uID", wintypes.UINT),
        ("uFlags", wintypes.UINT),
        ("uCallbackMessage", wintypes.UINT),
        ("hIcon", wintypes.HANDLE),
        ("szTip", wintypes.WCHAR * 128),
        ("dwState", wintypes.DWORD),
        ("dwStateMask", wintypes.DWORD),
        ("szInfo", wintypes.WCHAR * 256),
        ("uVersion", wintypes.UINT),
        ("szInfoTitle", wintypes.WCHAR * 64),
        ("dwInfoFlags", wintypes.DWORD),
        ("guidItem", ctypes.c_byte * 16),
        ("hBalloonIcon", wintypes.HANDLE),
    ]


class POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("message", wintypes.UINT),
        ("wParam", WPARAM),
        ("lParam", LPARAM),
        ("time", wintypes.DWORD),
        ("pt", POINT),
    ]


user32 = ctypes.windll.user32
shell32 = ctypes.windll.shell32
kernel32 = ctypes.windll.kernel32

user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, WPARAM, LPARAM]
user32.DefWindowProcW.restype = LRESULT
user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
user32.RegisterClassW.restype = wintypes.ATOM
user32.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
user32.RegisterWindowMessageW.restype = wintypes.UINT
user32.CreateWindowExW.argtypes = [
    wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.HWND, wintypes.HANDLE, wintypes.HANDLE, wintypes.LPVOID,
]
user32.CreateWindowExW.restype = wintypes.HWND
user32.DestroyWindow.argtypes = [wintypes.HWND]
user32.DestroyWindow.restype = wintypes.BOOL
user32.PostQuitMessage.argtypes = [ctypes.c_int]
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, WPARAM, LPARAM]
user32.PostMessageW.restype = wintypes.BOOL
user32.GetMessageW.argtypes = [ctypes.POINTER(MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
user32.GetMessageW.restype = wintypes.BOOL
user32.TranslateMessage.argtypes = [ctypes.POINTER(MSG)]
user32.DispatchMessageW.argtypes = [ctypes.POINTER(MSG)]
user32.DispatchMessageW.restype = LRESULT
user32.LoadImageW.argtypes = [
    wintypes.HANDLE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT
]
user32.LoadImageW.restype = wintypes.HANDLE
user32.CreatePopupMenu.restype = wintypes.HANDLE
user32.AppendMenuW.argtypes = [wintypes.HANDLE, wintypes.UINT, WPARAM, wintypes.LPCWSTR]
user32.AppendMenuW.restype = wintypes.BOOL
user32.TrackPopupMenu.argtypes = [
    wintypes.HANDLE, wintypes.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND, wintypes.LPVOID
]
user32.TrackPopupMenu.restype = wintypes.BOOL
user32.DestroyMenu.argtypes = [wintypes.HANDLE]
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.GetCursorPos.argtypes = [ctypes.POINTER(POINT)]
user32.MessageBoxW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT]
shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
shell32.Shell_NotifyIconW.restype = wintypes.BOOL
kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
kernel32.GetModuleHandleW.restype = wintypes.HANDLE
kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.CreateMutexW.restype = wintypes.HANDLE
kernel32.GetLastError.restype = wintypes.DWORD


def acquire_single_instance_mutex():
    handle = kernel32.CreateMutexW(None, False, MUTEX_NAME)
    if handle and kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
        return None
    return handle


def is_autostart_enabled() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, AUTOSTART_KEY) as key:
            val, _ = winreg.QueryValueEx(key, AUTOSTART_NAME)
            return bool(val)
    except OSError:
        return False


def set_autostart(enabled: bool) -> None:
    exe, args = get_entry_command()
    cmd = f'"{exe}"' + (f" {args}" if args else "")
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, AUTOSTART_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            winreg.SetValueEx(key, AUTOSTART_NAME, 0, winreg.REG_SZ, cmd)
        else:
            try:
                winreg.DeleteValue(key, AUTOSTART_NAME)
            except FileNotFoundError:
                pass


def show_message(text: str, title: str = "GeminiProxyBridge", error: bool = False) -> None:
    flags = MB_OK | (MB_ICONERROR if error else MB_ICONINFORMATION)
    user32.MessageBoxW(None, text, title, flags)


class TrayApp:
    def __init__(self, cfg: BridgeConfig, server: SniProxyServer) -> None:
        self.cfg = cfg
        self.server = server
        self.app_dir = get_app_dir()
        self.log_path = self.app_dir / "bridge.log"
        self.icon_path = self.app_dir / "icon.ico"
        self.hwnd = None
        self.hicon = None
        self._wndproc = WNDPROC(self._on_message)
        self._taskbar_created_msg = user32.RegisterWindowMessageW("TaskbarCreated")

    def _build_nid(
        self,
        tip: str,
        info_title: str = "",
        info_text: str = "",
        warning: bool = False,
    ) -> NOTIFYICONDATAW:
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self.hwnd
        nid.uID = 1
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAYICON
        nid.hIcon = self.hicon
        nid.szTip = tip[:127]
        if info_text:
            nid.uFlags |= NIF_INFO
            nid.szInfoTitle = info_title[:63]
            nid.szInfo = info_text[:255]
            nid.dwInfoFlags = NIIF_WARNING if warning else NIIF_INFO
        return nid

    def _current_tip(self) -> str:
        upstream = self.server.resolve_upstream_proxy()
        stats = self.server.get_stats()
        hosts_ok = is_hosts_configured(self.cfg.listen_host, self.cfg.domains)
        state = "hosts已写入" if hosts_ok else "hosts未配置"
        return (
            f"GeminiProxyBridge v{__version__} ({state})\n"
            f"{self.cfg.listen_host}:{self.cfg.listen_port} -> {upstream.label}\n"
            f"已转发 {stats.total_connections} 次"
        )

    def _notify(self, title: str, text: str, warning: bool = False) -> None:
        if not self.hwnd:
            return
        nid = self._build_nid(self._current_tip(), title, text, warning=warning)
        shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))

    def _update_tip(self) -> None:
        if not self.hwnd:
            return
        nid = self._build_nid(self._current_tip())
        shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))

    def _add_tray_icon(self, initial: bool = False) -> None:
        if initial and not is_hosts_configured(self.cfg.listen_host, self.cfg.domains):
            nid = self._build_nid(
                self._current_tip(),
                "GeminiProxyBridge 已启动",
                "尚未写入 hosts 规则，请右键托盘图标点击「写入 hosts 规则」。",
            )
        else:
            nid = self._build_nid(self._current_tip())
        shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))

    def _remove_tray_icon(self) -> None:
        if self.hwnd:
            nid = NOTIFYICONDATAW()
            nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
            nid.hWnd = self.hwnd
            nid.uID = 1
            shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))

    def _show_menu(self) -> None:
        menu = user32.CreatePopupMenu()
        upstream = self.server.resolve_upstream_proxy()
        stats = self.server.get_stats()
        hosts_ok = is_hosts_configured(self.cfg.listen_host, self.cfg.domains)
        autostart_ok = is_autostart_enabled()

        user32.AppendMenuW(
            menu,
            MF_STRING | MF_GRAYED,
            0,
            f"监听 {self.cfg.listen_host}:{self.cfg.listen_port} -> {upstream.label}",
        )
        user32.AppendMenuW(
            menu,
            MF_STRING | MF_GRAYED,
            0,
            f"hosts: {'已写入' if hosts_ok else '未配置'} | 转发: {stats.total_connections} | 失败: {stats.failed_connections}",
        )
        user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
        user32.AppendMenuW(
            menu,
            MF_STRING,
            ID_INSTALL_HOSTS,
            "更新 hosts 规则（管理员）" if hosts_ok else "写入 hosts 规则（管理员）",
        )
        user32.AppendMenuW(menu, MF_STRING, ID_UNINSTALL_HOSTS, "清理 hosts 规则（管理员）")
        user32.AppendMenuW(menu, MF_STRING, ID_PROBE, "检测代理连通性")
        user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
        user32.AppendMenuW(
            menu,
            MF_STRING | (MF_CHECKED if autostart_ok else 0),
            ID_TOGGLE_AUTOSTART,
            "开机自启",
        )
        user32.AppendMenuW(menu, MF_STRING, ID_RELOAD_CONFIG, "重载 config.json")
        user32.AppendMenuW(menu, MF_STRING, ID_OPEN_LOG, "查看日志")
        user32.AppendMenuW(menu, MF_STRING, ID_OPEN_DIR, "打开目录")
        user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
        user32.AppendMenuW(menu, MF_STRING, ID_EXIT, "退出")

        pt = POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        user32.SetForegroundWindow(self.hwnd)
        user32.TrackPopupMenu(
            menu,
            TPM_LEFTALIGN | TPM_BOTTOMALIGN | TPM_RIGHTBUTTON,
            pt.x,
            pt.y,
            0,
            self.hwnd,
            None,
        )
        user32.PostMessageW(self.hwnd, WM_NULL, 0, 0)
        user32.DestroyMenu(menu)
        self._update_tip()

    def _run_hosts_async(self, action: str) -> None:
        def _worker() -> None:
            launched, code = run_elevated_hosts_action(action)
            if not launched:
                self._notify("操作已取消", "未获取管理员权限，hosts 未变更。", warning=True)
                return
            if code == 0:
                msg = (
                    "hosts 规则已写入并刷新 DNS。"
                    if action == "install"
                    else "hosts 规则已清理并刷新 DNS。"
                )
                self._notify("hosts 更新完成", msg)
            else:
                self._notify("hosts 操作失败", f"退出码: {code}，请检查安全软件拦截。", warning=True)

        threading.Thread(target=_worker, daemon=True).start()

    def _run_probe_async(self) -> None:
        def _worker() -> None:
            target = self.cfg.domains[0] if self.cfg.domains else "www.googleapis.com"
            upstream = self.server.resolve_upstream_proxy()
            ok, ms, detail = probe_bridge(self.cfg.listen_host, self.cfg.listen_port, target)
            if ok:
                self._notify(
                    "连通性测试通过",
                    f"{target} -> {upstream.label}\n{detail}，耗时 {ms}ms",
                )
            else:
                self._notify(
                    "连通性测试失败",
                    f"目标: {target}，上游: {upstream.label}\n错误: {detail}",
                    warning=True,
                )

        threading.Thread(target=_worker, daemon=True).start()

    def _reload_config(self) -> None:
        try:
            new_cfg = BridgeConfig.load()
            self.cfg = new_cfg
            self.server.update_rules(
                domains=new_cfg.domains,
                fallback_proxy=new_cfg.fallback_proxy,
                follow_system_proxy=new_cfg.follow_system_proxy,
            )
            self._notify("配置已重载", f"当前白名单域名数: {len(new_cfg.domains)}")
        except Exception as exc:
            show_message(f"读取 config.json 失败:\n{exc}", error=True)

    def _handle_command(self, cmd_id: int) -> None:
        if cmd_id == ID_INSTALL_HOSTS:
            self._run_hosts_async("install")
        elif cmd_id == ID_UNINSTALL_HOSTS:
            self._run_hosts_async("uninstall")
        elif cmd_id == ID_PROBE:
            self._run_probe_async()
        elif cmd_id == ID_RELOAD_CONFIG:
            self._reload_config()
        elif cmd_id == ID_TOGGLE_AUTOSTART:
            try:
                set_autostart(not is_autostart_enabled())
            except OSError as exc:
                show_message(f"修改开机自启失败:\n{exc}", error=True)
        elif cmd_id == ID_OPEN_LOG:
            if not self.log_path.exists():
                self.log_path.write_text("", encoding="utf-8")
            subprocess.Popen(["notepad.exe", str(self.log_path)])
        elif cmd_id == ID_OPEN_DIR:
            subprocess.Popen(["explorer.exe", str(self.app_dir)])
        elif cmd_id == ID_EXIT:
            user32.DestroyWindow(self.hwnd)

    def _on_message(self, hwnd, msg, wparam, lparam):
        if msg == self._taskbar_created_msg:
            self._add_tray_icon(initial=False)
            return 0
        if msg == WM_TRAYICON:
            if lparam in (WM_RBUTTONUP, WM_LBUTTONUP, WM_CONTEXTMENU):
                self._show_menu()
            return 0
        if msg == WM_COMMAND:
            self._handle_command(wparam & 0xFFFF)
            return 0
        if msg == WM_DESTROY:
            self._remove_tray_icon()
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def run(self) -> None:
        if not self.icon_path.exists():
            generate_icon(self.icon_path)
        self.hicon = user32.LoadImageW(
            None, str(self.icon_path), IMAGE_ICON, 32, 32, LR_LOADFROMFILE | LR_DEFAULTSIZE
        )

        hinstance = kernel32.GetModuleHandleW(None)
        class_name = "GeminiProxyBridgeTrayClass"
        wc = WNDCLASSW()
        wc.lpfnWndProc = self._wndproc
        wc.hInstance = hinstance
        wc.lpszClassName = class_name
        user32.RegisterClassW(ctypes.byref(wc))

        self.hwnd = user32.CreateWindowExW(
            0, class_name, "GeminiProxyBridge", 0, 0, 0, 0, 0, None, None, hinstance, None
        )
        self._add_tray_icon(initial=True)

        msg = MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
