"""Caixa nativa do Windows na abertura, antes da janela do Flet.

A primeira instancia mostra o aviso assim que o processo sobe. A caixa e
modeless: o processo segue carregando o Flet. Se a janela nativa nao puder
ser criada, a MessageBox do Windows aparece numa thread a parte. O aviso
fecha quando a janela do Flet fica pronta.
"""
from __future__ import annotations

import atexit
import sys
import threading

OPENING_TITLE = "Suite"
OPENING_TEXT = "A Suite esta abrindo."

_CLASS_NAME = "SuiteOpeningNotice"
_CLIENT_W = 440
_CLIENT_H = 120

_WS_CAPTION = 0x00C00000
_WS_SYSMENU = 0x00080000
_WS_VISIBLE = 0x10000000
_WS_CHILD = 0x40000000
_WS_EX_DLGMODALFRAME = 0x00000001
_WS_EX_TOPMOST = 0x00000008
_SS_CENTER = 0x00000001
_SS_ICON = 0x00000003
_CS_HREDRAW = 0x0002
_CS_VREDRAW = 0x0001
_SW_SHOWNORMAL = 1
_WM_CLOSE = 0x0010
_WM_DESTROY = 0x0002
_WM_SETFONT = 0x0030
_WM_COMMAND = 0x0111
_STM_SETICON = 0x0170
_IDOK = 1
_COLOR_BTNFACE = 15
_IDC_ARROW = 32512
_IDI_INFORMATION = 32516
_DEFAULT_GUI_FONT = 17
_SM_CXSCREEN = 0
_SM_CYSCREEN = 1
_SWP_NOSIZE = 0x0001
_SWP_NOMOVE = 0x0002
_SWP_SHOWWINDOW = 0x0040
_MB_OK = 0x00000000
_MB_ICONINFORMATION = 0x00000040
_MB_SETFOREGROUND = 0x00010000
_MB_TOPMOST = 0x00040000
_MB_OPENING = _MB_OK | _MB_ICONINFORMATION | _MB_SETFOREGROUND | _MB_TOPMOST
_ERROR_CLASS_ALREADY_EXISTS = 1410

_notice: OpeningNotice | None = None
_guard = threading.Lock()
_atexit_ready = False


def modeless_spec() -> dict[str, object]:
    """Parametros da caixa modeless. Nao e a MessageBox do Windows."""
    return {
        "class_name": _CLASS_NAME,
        "title": OPENING_TITLE,
        "text": OPENING_TEXT,
        "ex_style": _WS_EX_DLGMODALFRAME | _WS_EX_TOPMOST,
        "style": _WS_CAPTION | _WS_SYSMENU | _WS_VISIBLE,
    }


class OpeningNotice:
    """Aviso de abertura. show() volta assim que a caixa esta na tela."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._ready = threading.Event()
        self._box_done = threading.Event()
        self._close_requested = False
        self._closed = False
        self._started = False
        self._kind = ""
        self._hwnd = None
        self._thread: threading.Thread | None = None
        self._wndproc = None
        self._user32 = None

    def show(self) -> None:
        if not sys.platform.startswith("win"):
            return
        with self._lock:
            if self._started or self._closed:
                return
            self._started = True
        thread = threading.Thread(
            target=self._run,
            name="suite-opening-notice",
            daemon=True,
        )
        self._thread = thread
        thread.start()
        self._ready.wait(2.0)

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._close_requested = True
            hwnd = self._hwnd
            kind = self._kind
            thread = self._thread
        try:
            if kind == "modeless" and hwnd:
                self._post_close(hwnd)
            elif kind == "messagebox":
                found = self._find_message_box()
                if found:
                    self._post_message_box_close(found)
        except Exception:
            pass
        if (
            thread is not None
            and thread is not threading.current_thread()
            and thread.is_alive()
        ):
            thread.join(0.5)

    def _run(self) -> None:
        try:
            hwnd = self._open_modeless()
            if hwnd:
                with self._lock:
                    self._hwnd = hwnd
                    self._kind = "modeless"
                self._ready.set()
                if self._close_requested:
                    try:
                        self._post_close(hwnd)
                    except Exception:
                        pass
                self._pump_until_closed()
                return
            with self._lock:
                self._kind = "messagebox"
            if self._close_requested:
                return
            watcher = threading.Thread(
                target=self._watch_message_box,
                name="suite-opening-notice-watch",
                daemon=True,
            )
            watcher.start()
            try:
                self._open_message_box()
            except Exception:
                pass
            finally:
                self._box_done.set()
        except Exception:
            pass
        finally:
            self._destroy_modeless()
            self._ready.set()

    def _destroy_modeless(self) -> None:
        with self._lock:
            hwnd = self._hwnd
            kind = self._kind
            user32 = self._user32
            self._hwnd = None
        if kind != "modeless" or not hwnd or user32 is None:
            return
        try:
            user32.DestroyWindow(hwnd)
        except Exception:
            pass

    def _watch_message_box(self) -> None:
        try:
            while not self._box_done.is_set():
                hwnd = 0
                try:
                    hwnd = self._find_message_box() or 0
                except Exception:
                    hwnd = 0
                if hwnd:
                    self._ready.set()
                if self._close_requested and hwnd:
                    try:
                        self._post_message_box_close(hwnd)
                    except Exception:
                        pass
                    return
                if self._box_done.wait(0.02):
                    break
        finally:
            self._ready.set()

    def _open_modeless(self):
        try:
            return _create_modeless_window(self)
        except Exception:
            return 0

    def _pump_until_closed(self) -> None:
        user32 = self._user32
        if user32 is None:
            return
        _pump_messages(user32)

    def _open_message_box(self) -> None:
        _show_message_box()

    def _find_message_box(self):
        return _find_message_box()

    def _post_close(self, hwnd) -> None:
        _post_message(hwnd, _WM_CLOSE, 0, 0)

    def _post_message_box_close(self, hwnd) -> None:
        _post_message(hwnd, _WM_COMMAND, _IDOK, 0)
        _post_message(hwnd, _WM_CLOSE, 0, 0)


def show_opening_notice() -> None:
    """Mostra o aviso uma vez. Fora do Windows nao faz nada."""
    global _notice, _atexit_ready
    try:
        with _guard:
            if _notice is None:
                _notice = OpeningNotice()
            notice = _notice
            if not _atexit_ready:
                atexit.register(close_opening_notice)
                _atexit_ready = True
        notice.show()
    except Exception:
        return


def close_opening_notice() -> None:
    """Fecha o aviso. Pode ser chamada mais de uma vez."""
    try:
        with _guard:
            notice = _notice
        if notice is not None:
            notice.close()
    except Exception:
        return


def _makeintresource(value: int):
    import ctypes

    return ctypes.cast(value, ctypes.c_wchar_p)


def _create_modeless_window(notice: OpeningNotice):
    import ctypes
    from ctypes import wintypes

    spec = modeless_spec()
    ex_style = int(spec["ex_style"])
    style = int(spec["style"])
    LRESULT = ctypes.c_ssize_t
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    notice._user32 = user32

    user32.DefWindowProcW.restype = LRESULT
    user32.DefWindowProcW.argtypes = [
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    ]
    user32.RegisterClassW.restype = wintypes.ATOM
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.CreateWindowExW.argtypes = [
        wintypes.DWORD,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.HWND,
        wintypes.HMENU,
        wintypes.HINSTANCE,
        wintypes.LPVOID,
    ]
    user32.SetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPCWSTR]
    user32.SetWindowTextW.restype = wintypes.BOOL
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.ShowWindow.restype = wintypes.BOOL
    user32.UpdateWindow.argtypes = [wintypes.HWND]
    user32.UpdateWindow.restype = wintypes.BOOL
    user32.DestroyWindow.argtypes = [wintypes.HWND]
    user32.DestroyWindow.restype = wintypes.BOOL
    user32.PostQuitMessage.argtypes = [ctypes.c_int]
    user32.LoadCursorW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR]
    user32.LoadCursorW.restype = wintypes.HANDLE
    user32.LoadIconW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR]
    user32.LoadIconW.restype = wintypes.HICON
    user32.SendMessageW.argtypes = [
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    ]
    user32.SendMessageW.restype = LRESULT
    user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    user32.GetSystemMetrics.restype = ctypes.c_int
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.SetForegroundWindow.restype = wintypes.BOOL
    user32.SetWindowPos.argtypes = [
        wintypes.HWND,
        wintypes.HWND,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.UINT,
    ]
    user32.SetWindowPos.restype = wintypes.BOOL
    kernel32.GetModuleHandleW.restype = wintypes.HINSTANCE
    kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    gdi32.GetStockObject.argtypes = [ctypes.c_int]
    gdi32.GetStockObject.restype = wintypes.HGDIOBJ

    class RECT(ctypes.Structure):
        _fields_ = [
            ("left", ctypes.c_long),
            ("top", ctypes.c_long),
            ("right", ctypes.c_long),
            ("bottom", ctypes.c_long),
        ]

    user32.AdjustWindowRectEx.argtypes = [
        ctypes.POINTER(RECT),
        wintypes.DWORD,
        wintypes.BOOL,
        wintypes.DWORD,
    ]
    user32.AdjustWindowRectEx.restype = wintypes.BOOL

    WNDPROC = ctypes.WINFUNCTYPE(
        LRESULT,
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    )

    class WNDCLASSW(ctypes.Structure):
        _fields_ = [
            ("style", wintypes.UINT),
            ("lpfnWndProc", WNDPROC),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", wintypes.HINSTANCE),
            ("hIcon", wintypes.HICON),
            ("hCursor", wintypes.HANDLE),
            ("hbrBackground", wintypes.HBRUSH),
            ("lpszMenuName", wintypes.LPCWSTR),
            ("lpszClassName", wintypes.LPCWSTR),
        ]

    def _wndproc(hwnd, msg, wparam, lparam):
        if msg == _WM_CLOSE:
            user32.DestroyWindow(hwnd)
            return 0
        if msg == _WM_DESTROY:
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    notice._wndproc = WNDPROC(_wndproc)
    hinst = kernel32.GetModuleHandleW(None)
    wc = WNDCLASSW()
    wc.style = _CS_HREDRAW | _CS_VREDRAW
    wc.lpfnWndProc = notice._wndproc
    wc.hInstance = hinst
    wc.hIcon = user32.LoadIconW(None, _makeintresource(_IDI_INFORMATION))
    wc.hCursor = user32.LoadCursorW(None, _makeintresource(_IDC_ARROW))
    wc.hbrBackground = wintypes.HBRUSH(_COLOR_BTNFACE + 1)
    wc.lpszClassName = str(spec["class_name"])
    ctypes.set_last_error(0)
    atom = user32.RegisterClassW(ctypes.byref(wc))
    if not atom and ctypes.get_last_error() != _ERROR_CLASS_ALREADY_EXISTS:
        return 0

    rect = RECT(0, 0, _CLIENT_W, _CLIENT_H)
    if not user32.AdjustWindowRectEx(ctypes.byref(rect), style, False, ex_style):
        rect.left = 0
        rect.top = 0
        rect.right = _CLIENT_W
        rect.bottom = _CLIENT_H
    outer_w = int(rect.right - rect.left)
    outer_h = int(rect.bottom - rect.top)
    cx = int(user32.GetSystemMetrics(_SM_CXSCREEN) or 0)
    cy = int(user32.GetSystemMetrics(_SM_CYSCREEN) or 0)
    x = max(0, (cx - outer_w) // 2) if cx > outer_w else 40
    y = max(0, (cy - outer_h) // 2) if cy > outer_h else 40

    hwnd = user32.CreateWindowExW(
        ex_style,
        str(spec["class_name"]),
        str(spec["title"]),
        style,
        x,
        y,
        outer_w,
        outer_h,
        None,
        None,
        hinst,
        None,
    )
    if not hwnd:
        return 0

    icon = user32.LoadIconW(None, _makeintresource(_IDI_INFORMATION))
    icon_hwnd = user32.CreateWindowExW(
        0,
        "STATIC",
        None,
        _WS_CHILD | _WS_VISIBLE | _SS_ICON,
        18,
        36,
        32,
        32,
        hwnd,
        None,
        hinst,
        None,
    )
    if icon_hwnd and icon:
        user32.SendMessageW(icon_hwnd, _STM_SETICON, icon, 0)
    text_x = 64 if icon_hwnd else 16
    static = user32.CreateWindowExW(
        0,
        "STATIC",
        str(spec["text"]),
        _WS_CHILD | _WS_VISIBLE | _SS_CENTER,
        text_x,
        42,
        _CLIENT_W - text_x - 16,
        28,
        hwnd,
        None,
        hinst,
        None,
    )
    if static:
        font = gdi32.GetStockObject(_DEFAULT_GUI_FONT)
        if font:
            user32.SendMessageW(static, _WM_SETFONT, font, 1)
    else:
        user32.SetWindowTextW(hwnd, str(spec["text"]))

    user32.ShowWindow(hwnd, _SW_SHOWNORMAL)
    user32.UpdateWindow(hwnd)
    try:
        user32.SetWindowPos(
            hwnd,
            ctypes.c_void_p(-1),
            0,
            0,
            0,
            0,
            _SWP_NOMOVE | _SWP_NOSIZE | _SWP_SHOWWINDOW,
        )
    except Exception:
        pass
    try:
        user32.SetForegroundWindow(hwnd)
    except Exception:
        pass
    return hwnd


def _pump_messages(user32) -> None:
    import ctypes
    from ctypes import wintypes

    class POINT(ctypes.Structure):
        _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]

    class MSG(ctypes.Structure):
        _fields_ = [
            ("hwnd", wintypes.HWND),
            ("message", wintypes.UINT),
            ("wParam", wintypes.WPARAM),
            ("lParam", wintypes.LPARAM),
            ("time", wintypes.DWORD),
            ("pt", POINT),
        ]

    user32.GetMessageW.argtypes = [
        ctypes.POINTER(MSG),
        wintypes.HWND,
        wintypes.UINT,
        wintypes.UINT,
    ]
    user32.GetMessageW.restype = ctypes.c_int
    user32.TranslateMessage.argtypes = [ctypes.POINTER(MSG)]
    user32.DispatchMessageW.restype = ctypes.c_ssize_t
    msg = MSG()
    while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        user32.TranslateMessage(ctypes.byref(msg))
        user32.DispatchMessageW(ctypes.byref(msg))


def _show_message_box() -> None:
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.MessageBoxW.argtypes = [
        wintypes.HWND,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.UINT,
    ]
    user32.MessageBoxW.restype = ctypes.c_int
    user32.MessageBoxW(None, OPENING_TEXT, OPENING_TITLE, _MB_OPENING)


def _find_message_box():
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
    user32.FindWindowW.restype = wintypes.HWND
    return user32.FindWindowW("#32770", OPENING_TITLE)


def _post_message(hwnd, message: int, wparam: int, lparam: int) -> None:
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.PostMessageW.argtypes = [
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    ]
    user32.PostMessageW.restype = wintypes.BOOL
    user32.PostMessageW(hwnd, message, wparam, lparam)
