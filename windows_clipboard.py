"""Windows file-drop and SVG image clipboard support."""

import ctypes
import math
import pathlib
import re
import struct
import sys
import time
import uuid
from xml.dom import minidom


CF_HDROP = 15
GMEM_MOVEABLE = 0x0002
HWND_MESSAGE = ctypes.c_void_p(-3)
SVG_CLIPBOARD_FORMAT_NAMES = ("SVG Image", "image/svg+xml")


class ClipboardError(RuntimeError):
    """Raised when the Windows clipboard cannot accept a file."""


class _WindowsApi:
    """Small typed boundary around the Win32 functions this module needs."""

    def __init__(self):
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

        self._global_alloc = kernel32.GlobalAlloc
        self._global_alloc.argtypes = (ctypes.c_uint, ctypes.c_size_t)
        self._global_alloc.restype = ctypes.c_void_p

        self._global_lock = kernel32.GlobalLock
        self._global_lock.argtypes = (ctypes.c_void_p,)
        self._global_lock.restype = ctypes.c_void_p

        self._global_unlock = kernel32.GlobalUnlock
        self._global_unlock.argtypes = (ctypes.c_void_p,)
        self._global_unlock.restype = ctypes.c_int

        self._global_free = kernel32.GlobalFree
        self._global_free.argtypes = (ctypes.c_void_p,)
        self._global_free.restype = ctypes.c_void_p

        self._open_clipboard = user32.OpenClipboard
        self._open_clipboard.argtypes = (ctypes.c_void_p,)
        self._open_clipboard.restype = ctypes.c_int

        self._empty_clipboard = user32.EmptyClipboard
        self._empty_clipboard.argtypes = ()
        self._empty_clipboard.restype = ctypes.c_int

        self._set_clipboard_data = user32.SetClipboardData
        self._set_clipboard_data.argtypes = (ctypes.c_uint, ctypes.c_void_p)
        self._set_clipboard_data.restype = ctypes.c_void_p

        self._register_clipboard_format = user32.RegisterClipboardFormatW
        self._register_clipboard_format.argtypes = (ctypes.c_wchar_p,)
        self._register_clipboard_format.restype = ctypes.c_uint

        self._create_window_ex = user32.CreateWindowExW
        self._create_window_ex.argtypes = (
            ctypes.c_ulong,
            ctypes.c_wchar_p,
            ctypes.c_wchar_p,
            ctypes.c_ulong,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_void_p,
        )
        self._create_window_ex.restype = ctypes.c_void_p

        self._destroy_window = user32.DestroyWindow
        self._destroy_window.argtypes = (ctypes.c_void_p,)
        self._destroy_window.restype = ctypes.c_int

        self._close_clipboard = user32.CloseClipboard
        self._close_clipboard.argtypes = ()
        self._close_clipboard.restype = ctypes.c_int

    @property
    def last_error(self):
        return ctypes.get_last_error()

    def clear_last_error(self):
        ctypes.set_last_error(0)

    def global_alloc(self, flags, size):
        return self._global_alloc(flags, size)

    def global_lock(self, handle):
        return self._global_lock(handle)

    def global_unlock(self, handle):
        return self._global_unlock(handle)

    def global_free(self, handle):
        return self._global_free(handle)

    def create_clipboard_owner(self):
        return self._create_window_ex(
            0, "STATIC", "svgtex clipboard owner", 0,
            0, 0, 0, 0, HWND_MESSAGE, None, None, None,
        )

    def destroy_window(self, handle):
        return self._destroy_window(handle)

    def open_clipboard(self, owner):
        return self._open_clipboard(owner)

    def empty_clipboard(self):
        return self._empty_clipboard()

    def set_clipboard_data(self, format_id, handle):
        return self._set_clipboard_data(format_id, handle)

    def register_clipboard_format(self, name):
        return self._register_clipboard_format(name)

    def close_clipboard(self):
        return self._close_clipboard()


def build_dropfiles_payload(path: pathlib.Path) -> bytes:
    """Build a UTF-16 ``DROPFILES`` payload for an absolute file path."""
    absolute_path = pathlib.Path(path).resolve()
    header = struct.pack("<IiiII", 20, 0, 0, 0, 1)
    return header + str(absolute_path).encode("utf-16le") + b"\x00\x00\x00\x00"


def _clipboard_error(operation, api):
    return ClipboardError(f"{operation} failed (Windows error {api.last_error})")


def _unlock_global_memory(api, handle):
    """Unlock a handle, distinguishing a zero lock count from API failure."""
    api.clear_last_error()
    if api.global_unlock(handle) or api.last_error == 0:
        return
    raise _clipboard_error("GlobalUnlock", api)


def _scaled_svg(source: bytes, scale: float) -> bytes:
    with minidom.parseString(source) as document:
        svg = document.documentElement
        if svg.localName != "svg" or not svg.getAttribute("viewBox").strip():
            raise ValueError("scaling requires an SVG with a viewBox")
        for dimension in ("width", "height"):
            length = re.fullmatch(
                r"([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)(px|pt|pc|mm|cm|in|Q)?",
                svg.getAttribute(dimension).strip(),
            )
            if length is None:
                raise ValueError(f"scaling requires an absolute SVG {dimension}")
            value = float(length[1]) * scale
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f"scaled SVG {dimension} must be finite and positive")
            svg.setAttribute(dimension, f"{value:.15g}{length[2] or ''}")
        return document.toxml(encoding="utf-8")


def copy_file_to_clipboard(
    path: pathlib.Path,
    retries: int = 5,
    delay: float = 0.05,
    *,
    scale: float = 1.0,
) -> None:
    """Copy an SVG and its file-drop fallback, scaling the copied dimensions."""
    if not math.isfinite(scale) or scale <= 0:
        raise ValueError("scale must be a finite positive number")
    path = pathlib.Path(path)
    if not path.is_file():
        raise FileNotFoundError(path)
    if sys.platform != "win32":
        raise ClipboardError("Windows clipboard integration is only available on Windows")

    svg_source = path.read_bytes()
    if scale != 1.0:
        svg_source = _scaled_svg(svg_source, scale)
        path = path.with_name(f"{path.stem}-scaled-{uuid.uuid4().hex}.svg")
        with path.open("xb") as file:
            file.write(svg_source)

    api = _WindowsApi()
    formats_and_payloads = []
    svg_payload = svg_source + b"\x00"
    for format_name in SVG_CLIPBOARD_FORMAT_NAMES:
        format_id = api.register_clipboard_format(format_name)
        if not format_id:
            raise _clipboard_error("RegisterClipboardFormatW", api)
        formats_and_payloads.append((format_id, svg_payload))
    formats_and_payloads.append((CF_HDROP, build_dropfiles_payload(path)))

    owner = api.create_clipboard_owner()
    if not owner:
        raise _clipboard_error("CreateWindowExW", api)

    allocations = []
    try:
        for format_id, payload in formats_and_payloads:
            handle = api.global_alloc(GMEM_MOVEABLE, len(payload))
            if not handle:
                raise _clipboard_error("GlobalAlloc", api)
            allocation = {
                "format_id": format_id,
                "handle": handle,
                "locked": False,
                "transferred": False,
            }
            allocations.append(allocation)

            pointer = api.global_lock(handle)
            if not pointer:
                raise _clipboard_error("GlobalLock", api)
            allocation["locked"] = True
            ctypes.memmove(pointer, payload, len(payload))
            _unlock_global_memory(api, handle)
            allocation["locked"] = False

        opened = False
        for attempt in range(max(0, retries)):
            if api.open_clipboard(owner):
                opened = True
                break
            if attempt + 1 < retries:
                time.sleep(delay)
        if not opened:
            raise _clipboard_error("OpenClipboard", api)

        primary_error = None
        try:
            if not api.empty_clipboard():
                raise _clipboard_error("EmptyClipboard", api)
            for allocation in allocations:
                if not api.set_clipboard_data(
                    allocation["format_id"], allocation["handle"]
                ):
                    raise _clipboard_error("SetClipboardData", api)
                allocation["transferred"] = True
        except BaseException as error:
            primary_error = error
            raise
        finally:
            if not api.close_clipboard():
                close_error = _clipboard_error("CloseClipboard", api)
                if primary_error is None:
                    raise close_error
                primary_error.add_note(str(close_error))
    finally:
        cleanup_error = None
        for allocation in allocations:
            if allocation["locked"]:
                try:
                    _unlock_global_memory(api, allocation["handle"])
                    allocation["locked"] = False
                except ClipboardError as error:
                    cleanup_error = cleanup_error or error
            if not allocation["transferred"] and not allocation["locked"]:
                api.global_free(allocation["handle"])
        if not api.destroy_window(owner):
            cleanup_error = cleanup_error or _clipboard_error("DestroyWindow", api)
        if cleanup_error is not None:
            raise cleanup_error
