"""macOS platform integration for MaaPetit (《星布谷地》 under MacGacha / Wine + D3DMetal).

Centralizes all macOS-specific implementations in a single standalone module so
upstream Windows modules require only minimal ``if sys.platform == "darwin":``
entry-point hooks:

- Desktop window discovery & activation (``Toolkit.find_desktop_windows``,
  Quartz ``CGWindowListCopyWindowInfo``, ``AppKit.NSRunningApplication`` / ``osascript``).
- 32px macOS window titlebar dynamic calculation, top-crop in ``CustomController``,
  and ``y + titlebar_h`` logical coordinate translation for ``MacOSController``.
- Complete Win32 VK / key-name → macOS ``CGKeyCode`` translation table.
- Pure-``ctypes`` Carbon ``TIS*`` input source switcher (auto-switch to
  ``com.apple.keylayout.ABC`` and guaranteed restore on exit / Ctrl+C).
- Quartz ``CGEvent`` 3D relative camera rotation (fixed window-center cursor +
  chunked ``kCGMouseEventDeltaX`` / ``kCGMouseEventDeltaY`` posted to
  ``kCGHIDEventTap``, scaled by ``MAAPETIT_MAC_YAW_SCALE`` /
  ``MAAPETIT_MAC_PITCH_SCALE``).
- Foreground-exclusive ``MacOSForegroundInput`` subclass of ``ForegroundInput``.
- Clipboard (``pbcopy`` / ``pbpaste``), MacGacha launcher / graceful process exit,
  and ONNX Runtime ``libonnxruntime*.dylib`` discovery for ``ort_ctypes``.
"""
from __future__ import annotations

import atexit
from contextlib import contextmanager
import ctypes
from dataclasses import dataclass
import importlib.util
import logging
import math
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import threading
import time as wall_time
from typing import Any, Callable, Sequence

import numpy as np

from game_keys import Binding, GameKeys, parse_key
from navigation.controller import (
    ForegroundInput,
    MAX_CAMERA_PIXELS,
    scroll_controller,
    swipe_controller,
)
from navigation.models import GameWindowClosed, NavigationError
from task_control import TaskStopped, active_session, task_time as time


_LOGGER = logging.getLogger(__name__)

# Verified MacGacha / 《星布谷地》 macOS window identifiers.
GAME_BUNDLE_IDS: tuple[str, ...] = (
    "com.lo7ted.macgacha.game.petit-planet-cn",
)
GAME_BUNDLE_PREFIX = "com.lo7ted.macgacha.game.petit-planet"
GAME_TITLE_PATTERN = re.compile(r"\s*(Petit\s*Planet|星布谷地)\s*")
DEFAULT_MACGACHA_APP = Path("/Applications/MacGacha.app")

ABC_INPUT_SOURCE_ID = "com.apple.keylayout.ABC"
FALLBACK_ASCII_INPUT_SOURCE_IDS: tuple[str, ...] = (
    ABC_INPUT_SOURCE_ID,
    "com.apple.keylayout.US",
)

ENV_YAW_SCALE = "MAAPETIT_MAC_YAW_SCALE"
ENV_PITCH_SCALE = "MAAPETIT_MAC_PITCH_SCALE"
ENV_TITLEBAR_H = "MAAPETIT_MAC_TITLEBAR_H"

_K_CF_STRING_ENCODING_UTF8 = 0x08000100


# =============================================================================
# 1. Complete Win32 VK -> macOS CGKeyCode (Carbon HIToolbox Events.h) Mapping
# =============================================================================

VK_TO_CGKEYCODE: dict[int, int] = {
    # Letters A-Z (ASCII / Win32 VK 0x41..0x5A)
    0x41: 0,   # A -> kVK_ANSI_A
    0x42: 11,  # B -> kVK_ANSI_B
    0x43: 8,   # C -> kVK_ANSI_C
    0x44: 2,   # D -> kVK_ANSI_D
    0x45: 14,  # E -> kVK_ANSI_E
    0x46: 3,   # F -> kVK_ANSI_F
    0x47: 5,   # G -> kVK_ANSI_G
    0x48: 4,   # H -> kVK_ANSI_H
    0x49: 34,  # I -> kVK_ANSI_I
    0x4A: 38,  # J -> kVK_ANSI_J
    0x4B: 40,  # K -> kVK_ANSI_K
    0x4C: 37,  # L -> kVK_ANSI_L
    0x4D: 46,  # M -> kVK_ANSI_M
    0x4E: 45,  # N -> kVK_ANSI_N
    0x4F: 31,  # O -> kVK_ANSI_O
    0x50: 35,  # P -> kVK_ANSI_P
    0x51: 12,  # Q -> kVK_ANSI_Q
    0x52: 15,  # R -> kVK_ANSI_R
    0x53: 1,   # S -> kVK_ANSI_S
    0x54: 17,  # T -> kVK_ANSI_T
    0x55: 32,  # U -> kVK_ANSI_U
    0x56: 9,   # V -> kVK_ANSI_V
    0x57: 13,  # W -> kVK_ANSI_W
    0x58: 7,   # X -> kVK_ANSI_X
    0x59: 16,  # Y -> kVK_ANSI_Y
    0x5A: 6,   # Z -> kVK_ANSI_Z
    # Digits 0-9 (ASCII / Win32 VK 0x30..0x39)
    0x30: 29,  # 0 -> kVK_ANSI_0
    0x31: 18,  # 1 -> kVK_ANSI_1
    0x32: 19,  # 2 -> kVK_ANSI_2
    0x33: 20,  # 3 -> kVK_ANSI_3
    0x34: 21,  # 4 -> kVK_ANSI_4
    0x35: 23,  # 5 -> kVK_ANSI_5
    0x36: 22,  # 6 -> kVK_ANSI_6
    0x37: 26,  # 7 -> kVK_ANSI_7
    0x38: 28,  # 8 -> kVK_ANSI_8
    0x39: 25,  # 9 -> kVK_ANSI_9
    # Core control / editing / whitespace keys
    0x08: 51,   # VK_BACK (Backspace) -> kVK_Delete
    0x09: 48,   # VK_TAB -> kVK_Tab
    0x0D: 36,   # VK_RETURN (Enter) -> kVK_Return
    0x10: 56,   # VK_SHIFT -> kVK_Shift
    0x11: 59,   # VK_CONTROL -> kVK_Control
    0x12: 58,   # VK_MENU (Alt/Option) -> kVK_Option
    0x14: 57,   # VK_CAPITAL (CapsLock) -> kVK_CapsLock
    0x1B: 53,   # VK_ESCAPE -> kVK_Escape
    0x20: 49,   # VK_SPACE -> kVK_Space
    # Left/right modifiers
    0x5B: 55,   # VK_LWIN -> kVK_Command
    0x5C: 54,   # VK_RWIN -> kVK_RightCommand
    0xA0: 56,   # VK_LSHIFT -> kVK_Shift
    0xA1: 60,   # VK_RSHIFT -> kVK_RightShift
    0xA2: 59,   # VK_LCONTROL -> kVK_Control
    0xA3: 62,   # VK_RCONTROL -> kVK_RightControl
    0xA4: 58,   # VK_LMENU (LAlt/LOption) -> kVK_Option
    0xA5: 61,   # VK_RMENU (RAlt/ROption) -> kVK_RightOption
    # Navigation & arrow keys
    0x21: 116,  # VK_PRIOR (PageUp) -> kVK_PageUp
    0x22: 121,  # VK_NEXT (PageDown) -> kVK_PageDown
    0x23: 119,  # VK_END -> kVK_End
    0x24: 115,  # VK_HOME -> kVK_Home
    0x25: 123,  # VK_LEFT -> kVK_LeftArrow
    0x26: 126,  # VK_UP -> kVK_UpArrow
    0x27: 124,  # VK_RIGHT -> kVK_RightArrow
    0x28: 125,  # VK_DOWN -> kVK_DownArrow
    0x2D: 114,  # VK_INSERT -> kVK_Help
    0x2E: 117,  # VK_DELETE -> kVK_ForwardDelete
    # Function keys F1-F20 (Win32 VK 0x70..0x83)
    0x70: 122,  # F1 -> kVK_F1
    0x71: 120,  # F2 -> kVK_F2
    0x72: 99,   # F3 -> kVK_F3
    0x73: 118,  # F4 -> kVK_F4
    0x74: 96,   # F5 -> kVK_F5
    0x75: 97,   # F6 -> kVK_F6
    0x76: 98,   # F7 -> kVK_F7
    0x77: 100,  # F8 -> kVK_F8
    0x78: 101,  # F9 -> kVK_F9
    0x79: 109,  # F10 -> kVK_F10
    0x7A: 103,  # F11 -> kVK_F11
    0x7B: 111,  # F12 -> kVK_F12
    0x7C: 105,  # F13 -> kVK_F13
    0x7D: 107,  # F14 -> kVK_F14
    0x7E: 113,  # F15 -> kVK_F15
    0x7F: 106,  # F16 -> kVK_F16
    0x80: 64,   # F17 -> kVK_F17
    0x81: 79,   # F18 -> kVK_F18
    0x82: 80,   # F19 -> kVK_F19
    0x83: 90,   # F20 -> kVK_F20
    # Numpad (Win32 VK 0x60..0x6F)
    0x60: 82,   # NUMPAD0 -> kVK_ANSI_Keypad0
    0x61: 83,   # NUMPAD1 -> kVK_ANSI_Keypad1
    0x62: 84,   # NUMPAD2 -> kVK_ANSI_Keypad2
    0x63: 85,   # NUMPAD3 -> kVK_ANSI_Keypad3
    0x64: 86,   # NUMPAD4 -> kVK_ANSI_Keypad4
    0x65: 87,   # NUMPAD5 -> kVK_ANSI_Keypad5
    0x66: 88,   # NUMPAD6 -> kVK_ANSI_Keypad6
    0x67: 89,   # NUMPAD7 -> kVK_ANSI_Keypad7
    0x68: 91,   # NUMPAD8 -> kVK_ANSI_Keypad8
    0x69: 92,   # NUMPAD9 -> kVK_ANSI_Keypad9
    0x6A: 67,   # MULTIPLY -> kVK_ANSI_KeypadMultiply
    0x6B: 69,   # ADD -> kVK_ANSI_KeypadPlus
    0x6D: 78,   # SUBTRACT -> kVK_ANSI_KeypadMinus
    0x6E: 65,   # DECIMAL -> kVK_ANSI_KeypadDecimal
    0x6F: 75,   # DIVIDE -> kVK_ANSI_KeypadDivide
    # OEM punctuation (US ANSI layout)
    0xBA: 41,   # VK_OEM_1 (;) -> kVK_ANSI_Semicolon
    0xBB: 24,   # VK_OEM_PLUS (=) -> kVK_ANSI_Equal
    0xBC: 43,   # VK_OEM_COMMA (,) -> kVK_ANSI_Comma
    0xBD: 27,   # VK_OEM_MINUS (-) -> kVK_ANSI_Minus
    0xBE: 47,   # VK_OEM_PERIOD (.) -> kVK_ANSI_Period
    0xBF: 44,   # VK_OEM_2 (/) -> kVK_ANSI_Slash
    0xC0: 50,   # VK_OEM_3 (`) -> kVK_ANSI_Grave
    0xDB: 33,   # VK_OEM_4 ([) -> kVK_ANSI_LeftBracket
    0xDC: 42,   # VK_OEM_5 (\) -> kVK_ANSI_Backslash
    0xDD: 30,   # VK_OEM_6 (]) -> kVK_ANSI_RightBracket
    0xDE: 39,   # VK_OEM_7 (') -> kVK_ANSI_Quote
}

_MAC_KEY_NAME_ALIASES: dict[str, int] = {
    "OPTION": 58,
    "LOPTION": 58,
    "ROPTION": 61,
    "CMD": 55,
    "COMMAND": 55,
    "LCOMMAND": 55,
    "RCOMMAND": 54,
}


def vk_to_cgkeycode(vk: int, *, default: int | None = None) -> int:
    """Translate a Win32 Virtual-Key code into a macOS ``CGKeyCode``."""
    if isinstance(vk, bool) or not isinstance(vk, int):
        raise ValueError(f"无效的虚拟键码：{vk!r}")
    code = VK_TO_CGKEYCODE.get(vk)
    if code is not None:
        return code
    if default is not None:
        return int(default)
    raise ValueError(f"不支持的 Win32 虚拟键码映射至 macOS CGKeyCode：{vk}")


def key_name_to_cgkeycode(name: str) -> int:
    """Translate a MaaPetit key name (e.g. ``'Esc'``, ``'W'``, ``'Option'``) to macOS ``CGKeyCode``."""
    if not isinstance(name, str) or not name.strip():
        raise ValueError("按键名称不能为空。")
    upper = name.strip().upper()
    if upper in _MAC_KEY_NAME_ALIASES:
        return _MAC_KEY_NAME_ALIASES[upper]
    binding = parse_key(name)
    if binding.kind != "key":
        raise ValueError(f"“{name}”是鼠标按键，没有对应的 macOS 键盘键码。")
    return vk_to_cgkeycode(binding.code)


# =============================================================================
# 2. Titlebar Height & Coordinate Conversion (Pure Math)
# =============================================================================

def compute_titlebar_height(win_w: int, win_h: int) -> int:
    """Compute macOS top titlebar height in pixels for a 16:9 game window.

    Verified on MacGacha windowed ``1920x1112``: ``1112 - round(1920 * 9 / 16) = 32``.
    Optional ``MAAPETIT_MAC_TITLEBAR_H`` env var overrides auto-detection when set.
    """
    override = os.environ.get(ENV_TITLEBAR_H, "").strip()
    if override:
        try:
            val = int(override)
            if 0 <= val < max(1, int(win_h)):
                return val
        except ValueError:
            pass
    w = int(win_w)
    h = int(win_h)
    if w <= 0 or h <= 0:
        return 0
    expected_h = round(w * 9 / 16)
    tb = max(0, h - expected_h)
    return tb if tb < h else 0


def crop_titlebar(frame: np.ndarray, titlebar_h: int | None = None) -> tuple[np.ndarray, int]:
    """Crop the top ``titlebar_h`` rows off a raw window capture, returning ``(cropped, titlebar_h)``."""
    if frame is None or frame.ndim < 2 or frame.size == 0:
        return frame, 0
    win_h, win_w = int(frame.shape[0]), int(frame.shape[1])
    tb = compute_titlebar_height(win_w, win_h) if titlebar_h is None else max(0, int(titlebar_h))
    view = frame[tb:, :, :] if 0 < tb < win_h else frame
    if view.ndim == 3 and view.shape[2] > 3:
        view = view[:, :, :3]
    return np.ascontiguousarray(view), (tb if 0 < tb < win_h else 0)


def content_to_window_point(x: int, y: int, titlebar_h: int) -> tuple[int, int]:
    """Map cropped 16:9 game-content pixel ``(x, y)`` to full window logical pixel ``(x, y + titlebar_h)``."""
    return (int(x), int(y) + max(0, int(titlebar_h)))


def window_to_content_rect(
    x: float,
    y: float,
    w: float,
    h: float,
    titlebar_h: int | None = None,
) -> tuple[float, float, float, float, int]:
    """Convert outer macOS window bounds into inner 16:9 game-content screen bounds."""
    tb = compute_titlebar_height(round(w), round(h)) if titlebar_h is None else max(0, int(titlebar_h))
    return (float(x), float(y) + tb, float(w), max(1.0, float(h) - tb), tb)


# =============================================================================
# 3. Pure-ctypes Carbon Input Source Switcher (ABC Auto-Switch & Restore)
# =============================================================================

class _CarbonTIS:
    """Lazy ctypes bindings for Carbon Text Input Source (TIS) + CoreFoundation APIs."""

    def __init__(self, *, carbon=None, cf=None) -> None:
        if carbon is None:
            carbon = ctypes.CDLL("/System/Library/Frameworks/Carbon.framework/Carbon")
        if cf is None:
            cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        self.carbon = carbon
        self.cf = cf

        self.carbon.TISCopyCurrentKeyboardInputSource.argtypes = []
        self.carbon.TISCopyCurrentKeyboardInputSource.restype = ctypes.c_void_p

        self.carbon.TISCreateInputSourceList.argtypes = [ctypes.c_void_p, ctypes.c_bool]
        self.carbon.TISCreateInputSourceList.restype = ctypes.c_void_p

        self.carbon.TISGetInputSourceProperty.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        self.carbon.TISGetInputSourceProperty.restype = ctypes.c_void_p

        self.carbon.TISSelectInputSource.argtypes = [ctypes.c_void_p]
        self.carbon.TISSelectInputSource.restype = ctypes.c_int32

        if hasattr(self.carbon, "TISEnableInputSource"):
            self.carbon.TISEnableInputSource.argtypes = [ctypes.c_void_p]
            self.carbon.TISEnableInputSource.restype = ctypes.c_int32

        self.cf.CFRelease.argtypes = [ctypes.c_void_p]
        self.cf.CFRelease.restype = None

        self.cf.CFArrayGetCount.argtypes = [ctypes.c_void_p]
        self.cf.CFArrayGetCount.restype = ctypes.c_long

        self.cf.CFArrayGetValueAtIndex.argtypes = [ctypes.c_void_p, ctypes.c_long]
        self.cf.CFArrayGetValueAtIndex.restype = ctypes.c_void_p

        self.cf.CFStringGetCString.argtypes = [
            ctypes.c_void_p,
            ctypes.c_char_p,
            ctypes.c_long,
            ctypes.c_uint32,
        ]
        self.cf.CFStringGetCString.restype = ctypes.c_bool

        self._prop_id = self._load_tis_property_id()

    def _load_tis_property_id(self) -> ctypes.c_void_p:
        # kTISPropertyInputSourceID is an exported CFStringRef global pointer.
        sym = getattr(self.carbon, "kTISPropertyInputSourceID", None)
        if isinstance(sym, ctypes.c_void_p):
            return sym
        if isinstance(sym, int):
            return ctypes.c_void_p(sym)
        return ctypes.c_void_p(ctypes.c_void_p.in_dll(self.carbon, "kTISPropertyInputSourceID").value)

    def _read_source_id(self, source_ref: int | ctypes.c_void_p | None) -> str | None:
        if not source_ref:
            return None
        cf_str = self.carbon.TISGetInputSourceProperty(source_ref, self._prop_id)
        if not cf_str:
            return None
        buf = ctypes.create_string_buffer(512)
        if not self.cf.CFStringGetCString(cf_str, buf, len(buf), _K_CF_STRING_ENCODING_UTF8):
            return None
        return buf.value.decode("utf-8", errors="replace")

    def get_current_id(self) -> str | None:
        src = self.carbon.TISCopyCurrentKeyboardInputSource()
        if not src:
            return None
        try:
            return self._read_source_id(src)
        finally:
            self.cf.CFRelease(src)

    def select_by_id(self, target_id: str) -> bool:
        if not target_id:
            return False
        for include_all in (False, True):
            arr = self.carbon.TISCreateInputSourceList(None, include_all)
            if not arr:
                continue
            try:
                count = int(self.cf.CFArrayGetCount(arr))
                for idx in range(count):
                    src = self.cf.CFArrayGetValueAtIndex(arr, idx)
                    if not src:
                        continue
                    sid = self._read_source_id(src)
                    if sid == target_id:
                        if include_all and hasattr(self.carbon, "TISEnableInputSource"):
                            try:
                                self.carbon.TISEnableInputSource(src)
                            except Exception:
                                pass
                        status = int(self.carbon.TISSelectInputSource(src))
                        return status == 0
            finally:
                self.cf.CFRelease(arr)
        return False


_TIS_SINGLETON: _CarbonTIS | None = None
_TIS_LOCK = threading.Lock()


def _get_tis() -> _CarbonTIS | None:
    global _TIS_SINGLETON
    if sys.platform != "darwin":
        return None
    with _TIS_LOCK:
        if _TIS_SINGLETON is None:
            try:
                _TIS_SINGLETON = _CarbonTIS()
            except Exception as exc:
                _LOGGER.warning("无法初始化 macOS Carbon TIS 输入法接口：%s", exc)
                return None
        return _TIS_SINGLETON


def get_current_input_source_id(*, tis: _CarbonTIS | None = None) -> str | None:
    """Return the active macOS keyboard input source ID (e.g. ``com.apple.keylayout.ABC``)."""
    api = tis if tis is not None else _get_tis()
    if api is None:
        return None
    try:
        return api.get_current_id()
    except Exception as exc:
        _LOGGER.debug("读取当前输入法失败：%s", exc)
        return None


def select_input_source(source_id: str, *, tis: _CarbonTIS | None = None) -> bool:
    """Switch the active macOS keyboard input source to ``source_id``."""
    api = tis if tis is not None else _get_tis()
    if api is None:
        return False
    try:
        return bool(api.select_by_id(source_id))
    except Exception as exc:
        _LOGGER.warning("切换 macOS 输入法至 %s 失败：%s", source_id, exc)
        return False


_ABC_GUARD_STATE_LOCK = threading.Lock()
_ABC_GUARD_DEPTH = 0


def is_abc_guard_active() -> bool:
    """Return True if an ``AbcInputSourceGuard`` is currently active in this process."""
    with _ABC_GUARD_STATE_LOCK:
        return _ABC_GUARD_DEPTH > 0


class AbcInputSourceGuard:
    """Context manager that switches macOS IME to ABC and always restores the previous IME.

    Third-party Chinese IMEs (such as WeType / WeChat Pinyin) cause Wine to drop
    synthetic keyboard events. Entering this guard switches to
    ``com.apple.keylayout.ABC`` (falling back to ``com.apple.keylayout.US``), and
    exiting—whether normally, via exception, or via ``atexit``—restores the user's
    original input source idempotently.
    """

    def __init__(
        self,
        target_ids: Sequence[str] = FALLBACK_ASCII_INPUT_SOURCE_IDS,
        *,
        tis: _CarbonTIS | None = None,
        register_atexit: bool = True,
    ) -> None:
        self._target_ids = tuple(target_ids) or FALLBACK_ASCII_INPUT_SOURCE_IDS
        self._tis = tis
        self._register_atexit = bool(register_atexit)
        self._lock = threading.Lock()
        self.previous_id: str | None = None
        self.active_id: str | None = None
        self.switched: bool = False
        self._restored: bool = False
        self._entered_depth: bool = False

    def __enter__(self) -> "AbcInputSourceGuard":
        global _ABC_GUARD_DEPTH
        # Real macOS HIToolbox TIS APIs assert main-queue execution on modern macOS;
        # skip silently when invoked on a background worker thread without an injected mock.
        if self._tis is None and threading.current_thread() is not threading.main_thread():
            _LOGGER.debug("跳过非主线程上的 Carbon TIS 输入法切换（由主线程守护接管）。")
            return self

        self.previous_id = get_current_input_source_id(tis=self._tis)
        self.active_id = self.previous_id
        self.switched = False
        self._restored = False

        with _ABC_GUARD_STATE_LOCK:
            _ABC_GUARD_DEPTH += 1
            self._entered_depth = True

        if self.previous_id in self._target_ids:
            return self

        for candidate in self._target_ids:
            if select_input_source(candidate, tis=self._tis):
                self.active_id = candidate
                self.switched = True
                break

        if self.switched and self._register_atexit:
            atexit.register(self.restore)
        return self

    def restore(self) -> bool:
        """Idempotently restore the user's original macOS input source."""
        global _ABC_GUARD_DEPTH
        with self._lock:
            if self._restored:
                return True
            self._restored = True
            prev = self.previous_id
            did_switch = self.switched
            entered = self._entered_depth
            self._entered_depth = False
        if entered:
            with _ABC_GUARD_STATE_LOCK:
                _ABC_GUARD_DEPTH = max(0, _ABC_GUARD_DEPTH - 1)
        if not did_switch or not prev or prev == self.active_id:
            return True
        if self._tis is None and threading.current_thread() is not threading.main_thread():
            return False
        ok = select_input_source(prev, tis=self._tis)
        if ok:
            self.active_id = prev
        return ok

    def __exit__(self, exc_type, exc, tb) -> None:
        try:
            self.restore()
        except Exception:
            pass


@contextmanager
def agent_server_abc_guard(
    *,
    on_signal: Callable[[], Any] | None = None,
    tis: _CarbonTIS | None = None,
):
    """Main-thread IME guard for ``agent/main.py`` when launched by ``MaaPetit.app``.

    Switches to ``com.apple.keylayout.ABC`` before ``AgentServer.start_up()`` and
    guarantees restoration on normal completion, exception, ``SIGINT``, or ``SIGTERM``.
    Skips resident exploration assist (``maapetit-exploration``) so manual Chinese
    typing is unaffected while resident assist idles in the background.
    """
    if sys.platform != "darwin" and tis is None:
        yield None
        return
    if os.environ.get("MAAPETIT_DISABLE_ABC_GUARD", "").strip().lower() in ("1", "true", "yes"):
        yield None
        return
    if os.environ.get("MAAPETIT_AGENT_INSTANCE_ID", "").strip() == "maapetit-exploration":
        yield None
        return

    guard = AbcInputSourceGuard(tis=tis)
    installed_signals: list[tuple[int, Any]] = []

    with guard:
        if threading.current_thread() is threading.main_thread():
            def _handle_term(signum, frame):  # noqa: ARG001
                try:
                    guard.restore()
                except Exception:
                    pass
                if on_signal is not None:
                    try:
                        on_signal()
                    except Exception:
                        pass
                raise SystemExit(128 + int(signum))

            for sig_name in ("SIGTERM", "SIGINT"):
                sig = getattr(signal, sig_name, None)
                if sig is None:
                    continue
                try:
                    prev = signal.getsignal(sig)
                    signal.signal(sig, _handle_term)
                    installed_signals.append((sig, prev))
                except (OSError, ValueError):
                    pass
        try:
            yield guard
        finally:
            for sig, prev in installed_signals:
                try:
                    signal.signal(sig, prev)
                except (OSError, ValueError):
                    pass
            guard.restore()


# =============================================================================
# 4. Quartz / AppKit Window Discovery, Geometry, Focus, and Input Primitives
# =============================================================================

@dataclass(frozen=True)
class MacWindowInfo:
    window_id: int
    class_name: str
    window_name: str
    owner_pid: int = 0
    x: float = 0.0
    y: float = 0.0
    width: float = 0.0
    height: float = 0.0
    is_onscreen: bool = True

    @property
    def titlebar_h(self) -> int:
        return compute_titlebar_height(round(self.width), round(self.height))

    @property
    def content_center(self) -> tuple[float, float]:
        cx, cy, cw, ch, _ = window_to_content_rect(self.x, self.y, self.width, self.height)
        return (cx + cw / 2.0, cy + ch / 2.0)


def _import_quartz():
    try:
        import Quartz  # type: ignore
        return Quartz
    except Exception:
        return None


def _import_appkit():
    try:
        import AppKit  # type: ignore
        return AppKit
    except Exception:
        return None


def _coerce_window_id(raw: Any) -> int:
    if isinstance(raw, ctypes.c_void_p):
        return int(raw.value or 0)
    if isinstance(raw, bool):
        return 0
    try:
        return int(raw or 0)
    except (TypeError, ValueError):
        return 0


def is_game_window_match(class_name: str, window_name: str) -> bool:
    """Return True if ``(class_name, window_name)`` identifies 《星布谷地》 on macOS."""
    cls = str(class_name or "").strip()
    title = str(window_name or "")
    title_ok = bool(GAME_TITLE_PATTERN.fullmatch(title))
    if cls in GAME_BUNDLE_IDS or cls.startswith(GAME_BUNDLE_PREFIX):
        return title_ok or not title.strip()
    return title_ok


def is_macos_controller_info(info: object) -> bool:
    """Return True if ``controller.info`` represents a valid macOS game window controller."""
    if not isinstance(info, dict):
        return False
    wid = info.get("window_id")
    if wid is None:
        wid = info.get("hwnd")
    if type(wid) is not int or wid <= 0:
        return False
    ctrl_type = info.get("type")
    if ctrl_type == "macos":
        return True
    return ctrl_type == "custom" and info.get("platform") == "darwin"


def extract_controller_window_id(controller: Any) -> int | None:
    """Extract the macOS ``CGWindowID`` from a Maa controller or custom proxy."""
    if controller is None:
        return None
    try:
        info = controller.info
    except Exception:
        info = None
    if isinstance(info, dict):
        for key in ("window_id", "hwnd"):
            val = info.get(key)
            if type(val) is int and val > 0:
                return val
    wid = getattr(controller, "window_id", None)
    if type(wid) is int and wid > 0:
        return wid
    return None


def get_window_info(window_id: int, *, quartz=None) -> MacWindowInfo | None:
    """Query live Quartz metadata (PID, bounds, on-screen flag) for a ``CGWindowID``."""
    wid = _coerce_window_id(window_id)
    if wid <= 0:
        return None
    q = quartz if quartz is not None else _import_quartz()
    if q is None:
        return None
    try:
        entries = q.CGWindowListCopyWindowInfo(q.kCGWindowListOptionIncludingWindow, wid)
    except Exception:
        return None
    if not entries:
        return None
    item = entries[0]
    bounds = item.get("kCGWindowBounds") or {}
    w = float(bounds.get("Width", 0.0) or 0.0)
    h = float(bounds.get("Height", 0.0) or 0.0)
    if w <= 0.0 or h <= 0.0:
        return None
    return MacWindowInfo(
        window_id=wid,
        class_name=str(item.get("kCGWindowOwnerName") or ""),
        window_name=str(item.get("kCGWindowName") or ""),
        owner_pid=int(item.get("kCGWindowOwnerPID") or 0),
        x=float(bounds.get("X", 0.0) or 0.0),
        y=float(bounds.get("Y", 0.0) or 0.0),
        width=w,
        height=h,
        is_onscreen=bool(item.get("kCGWindowIsOnscreen", True)),
    )


def find_game_window(*, toolkit_cls=None, quartz=None) -> MacWindowInfo | None:
    """Locate the 《星布谷地》 macOS window via ``Toolkit.find_desktop_windows`` with Quartz fallback."""
    candidates: list[tuple[int, MacWindowInfo]] = []
    q = quartz if quartz is not None else _import_quartz()

    if toolkit_cls is None:
        try:
            from maa.toolkit import Toolkit as toolkit_cls  # type: ignore
        except Exception:
            toolkit_cls = None

    if toolkit_cls is not None:
        try:
            for win in toolkit_cls.find_desktop_windows():
                cls_name = str(getattr(win, "class_name", "") or "")
                win_name = str(getattr(win, "window_name", "") or "")
                if not is_game_window_match(cls_name, win_name):
                    continue
                wid = _coerce_window_id(getattr(win, "hwnd", 0))
                if wid <= 0:
                    continue
                live = get_window_info(wid, quartz=q)
                if live is not None:
                    info = MacWindowInfo(
                        window_id=wid,
                        class_name=cls_name or live.class_name,
                        window_name=win_name or live.window_name,
                        owner_pid=live.owner_pid,
                        x=live.x,
                        y=live.y,
                        width=live.width,
                        height=live.height,
                        is_onscreen=live.is_onscreen,
                    )
                else:
                    info = MacWindowInfo(window_id=wid, class_name=cls_name, window_name=win_name)
                # Ignore invisible/dummy Wine helper windows (e.g. 0x0 or 500x500 untitled) during startup.
                if q is not None and (info.width < 640 or info.height < 360):
                    if not GAME_TITLE_PATTERN.fullmatch(info.window_name):
                        continue
                # Prefer exact bundle ID + game title match, then larger window area.
                priority = 0
                if cls_name in GAME_BUNDLE_IDS:
                    priority += 100
                elif cls_name.startswith(GAME_BUNDLE_PREFIX):
                    priority += 50
                if GAME_TITLE_PATTERN.fullmatch(win_name):
                    priority += 20
                if info.width >= 640 and info.height >= 360:
                    priority += 10
                candidates.append((priority, info))
        except Exception as exc:
            _LOGGER.debug("Toolkit.find_desktop_windows 调用失败：%s", exc)

    if candidates:
        candidates.sort(key=lambda item: (item[0], item[1].width * item[1].height), reverse=True)
        return candidates[0][1]

    # Quartz fallback when Toolkit is unavailable or returns no desktop windows.
    if q is not None:
        try:
            opts = int(q.kCGWindowListOptionAll) | int(q.kCGWindowListExcludeDesktopElements)
            raw_list = q.CGWindowListCopyWindowInfo(opts, q.kCGNullWindowID) or []
            for item in raw_list:
                if int(item.get("kCGWindowLayer", 0) or 0) != 0:
                    continue
                title = str(item.get("kCGWindowName") or "")
                owner = str(item.get("kCGWindowOwnerName") or "")
                if not GAME_TITLE_PATTERN.fullmatch(title):
                    continue
                bounds = item.get("kCGWindowBounds") or {}
                w = float(bounds.get("Width", 0.0) or 0.0)
                h = float(bounds.get("Height", 0.0) or 0.0)
                if w < 640 or h < 360:
                    continue
                wid = _coerce_window_id(item.get("kCGWindowNumber", 0))
                if wid > 0:
                    return MacWindowInfo(
                        window_id=wid,
                        class_name=owner,
                        window_name=title,
                        owner_pid=int(item.get("kCGWindowOwnerPID") or 0),
                        x=float(bounds.get("X", 0.0) or 0.0),
                        y=float(bounds.get("Y", 0.0) or 0.0),
                        width=w,
                        height=h,
                        is_onscreen=bool(item.get("kCGWindowIsOnscreen", True)),
                    )
        except Exception as exc:
            _LOGGER.debug("Quartz 窗口枚举失败：%s", exc)

    return None


def find_game_window_tuple() -> tuple[int, str] | None:
    """Match ``agent/start_game.py:game_window()`` return contract: ``(window_id, class_name) | None``."""
    win = find_game_window()
    if win is None:
        return None
    return (win.window_id, win.class_name)


def is_window_alive(window_id: int, *, quartz=None) -> bool:
    return get_window_info(window_id, quartz=quartz) is not None


def is_window_minimized(window_id: int, *, quartz=None) -> bool:
    info = get_window_info(window_id, quartz=quartz)
    if info is None:
        return False
    return not info.is_onscreen


def _pump_runloop_briefly() -> None:
    try:
        from Foundation import NSDate, NSRunLoop  # type: ignore

        NSRunLoop.currentRunLoop().runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(0.005))
    except Exception:
        pass


def get_frontmost_pid(*, appkit=None) -> int | None:
    ak = appkit if appkit is not None else _import_appkit()
    if ak is not None:
        try:
            _pump_runloop_briefly()
            ws = ak.NSWorkspace.sharedWorkspace()
            app = ws.frontmostApplication()
            if app is not None:
                pid = int(app.processIdentifier())
                if pid > 0:
                    return pid
        except Exception:
            pass
    try:
        res = subprocess.run(
            [
                "osascript",
                "-e",
                'tell application "System Events" to get unix id of first application process whose frontmost is true',
            ],
            capture_output=True,
            text=True,
            timeout=1.5,
        )
        if res.returncode == 0:
            pid = int(res.stdout.strip())
            return pid if pid > 0 else None
    except Exception:
        pass
    return None


def is_window_foreground(window_id: int, *, quartz=None, appkit=None) -> bool:
    info = get_window_info(window_id, quartz=quartz)
    if info is None or info.owner_pid <= 0 or not info.is_onscreen:
        return False
    front_pid = get_frontmost_pid(appkit=appkit)
    if front_pid is not None and front_pid == info.owner_pid:
        return True
    # Wine/MacGacha may spawn multiple sibling processes sharing the same game bundle/name.
    ak = appkit if appkit is not None else _import_appkit()
    if ak is not None:
        try:
            front_app = ak.NSWorkspace.sharedWorkspace().frontmostApplication()
            if front_app is not None:
                bid = str(front_app.bundleIdentifier() or "")
                lname = str(front_app.localizedName() or "")
                if bid and (bid in GAME_BUNDLE_IDS or bid.startswith(GAME_BUNDLE_PREFIX)):
                    return True
                if GAME_TITLE_PATTERN.fullmatch(lname) and GAME_TITLE_PATTERN.fullmatch(info.window_name):
                    return True
        except Exception:
            pass
    return False


def _ax_set_frontmost(pid: int) -> bool:
    """Bring a process to the front via Accessibility API (AXFrontmost).

    On macOS 14+ / 27+, ``NSRunningApplication.activateWithOptions_`` called from
    a background child process (agent python) may return True while being silently
    ignored by cooperative activation. ``AXFrontmost`` reliably activates the game
    window using the already-granted Accessibility permission.
    """
    if pid <= 0:
        return False
    try:
        as_lib = ctypes.CDLL(
            "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices"
        )
        cf = ctypes.CDLL(
            "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation"
        )
        as_lib.AXUIElementCreateApplication.argtypes = [ctypes.c_int32]
        as_lib.AXUIElementCreateApplication.restype = ctypes.c_void_p
        as_lib.AXUIElementSetAttributeValue.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_void_p,
        ]
        as_lib.AXUIElementSetAttributeValue.restype = ctypes.c_int32
        cf.CFStringCreateWithCString.argtypes = [
            ctypes.c_void_p,
            ctypes.c_char_p,
            ctypes.c_uint32,
        ]
        cf.CFStringCreateWithCString.restype = ctypes.c_void_p
        cf.CFRelease.argtypes = [ctypes.c_void_p]
        k_true = ctypes.c_void_p.in_dll(cf, "kCFBooleanTrue")
        ax_app = as_lib.AXUIElementCreateApplication(int(pid))
        if not ax_app:
            return False
        attr = cf.CFStringCreateWithCString(None, b"AXFrontmost", _K_CF_STRING_ENCODING_UTF8)
        try:
            err = int(as_lib.AXUIElementSetAttributeValue(ax_app, attr, k_true))
            return err == 0
        finally:
            if attr:
                cf.CFRelease(attr)
            cf.CFRelease(ax_app)
    except Exception as exc:
        _LOGGER.debug("AXFrontmost 置前失败：%s", exc)
        return False


def focus_window(
    window_id: int,
    *,
    timeout: float = 2.0,
    quartz=None,
    appkit=None,
) -> bool:
    """Bring the macOS game window to the foreground via NSRunningApplication, AXFrontmost, and osascript."""
    info = get_window_info(window_id, quartz=quartz)
    if info is None or info.owner_pid <= 0:
        return False
    if is_window_foreground(window_id, quartz=quartz, appkit=appkit):
        return True

    activated = False
    ak = appkit if appkit is not None else _import_appkit()
    if ak is not None:
        try:
            app = ak.NSRunningApplication.runningApplicationWithProcessIdentifier_(info.owner_pid)
            if app is not None:
                try:
                    app.unhide()
                except Exception:
                    pass
                # NSApplicationActivateIgnoringOtherApps = 1 << 1
                ignore_others = getattr(ak, "NSApplicationActivateIgnoringOtherApps", 1 << 1)
                activated = bool(app.activateWithOptions_(ignore_others))
                if not activated and hasattr(app, "activate"):
                    activated = bool(app.activate())
        except Exception as exc:
            _LOGGER.debug("NSRunningApplication 置前失败：%s", exc)

    if activated:
        check_until = wall_time.monotonic() + 0.20
        while wall_time.monotonic() < check_until:
            if is_window_foreground(window_id, quartz=quartz, appkit=appkit):
                return True
            wall_time.sleep(0.04)

    if not is_window_foreground(window_id, quartz=quartz, appkit=appkit):
        if _ax_set_frontmost(info.owner_pid):
            check_until = wall_time.monotonic() + 0.35
            while wall_time.monotonic() < check_until:
                if is_window_foreground(window_id, quartz=quartz, appkit=appkit):
                    return True
                wall_time.sleep(0.04)

    if not is_window_foreground(window_id, quartz=quartz, appkit=appkit):
        try:
            res = subprocess.run(
                [
                    "osascript",
                    "-e",
                    f'tell application "System Events" to set frontmost of first process whose unix id is {info.owner_pid} to true',
                ],
                capture_output=True,
                text=True,
                timeout=2.0,
            )
            activated = res.returncode == 0
        except Exception as exc:
            _LOGGER.debug("osascript 置前失败：%s", exc)

    deadline = wall_time.monotonic() + max(0.2, float(timeout))
    while wall_time.monotonic() < deadline:
        if is_window_foreground(window_id, quartz=quartz, appkit=appkit):
            return True
        wall_time.sleep(0.05)
    return is_window_foreground(window_id, quartz=quartz, appkit=appkit)


def is_controller_window_alive(controller: Any) -> bool:
    wid = extract_controller_window_id(controller)
    if wid is None:
        return find_game_window() is not None
    return is_window_alive(wid)


# =============================================================================
# 5. Quartz 3D Relative Camera Rotation & Direct Mouse/Key/Scroll Primitives
# =============================================================================

def _read_scale_env(name: str, default: float = 1.0) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        val = float(raw)
        if not math.isfinite(val) or val <= 0.0:
            return default
        return max(0.05, min(10.0, val))
    except ValueError:
        return default


def get_camera_scales() -> tuple[float, float]:
    """Read ``(yaw_scale, pitch_scale)`` from ``MAAPETIT_MAC_YAW_SCALE`` / ``MAAPETIT_MAC_PITCH_SCALE``."""
    return (
        _read_scale_env(ENV_YAW_SCALE, 1.0),
        _read_scale_env(ENV_PITCH_SCALE, 1.0),
    )


def split_camera_deltas(
    dx: int,
    dy: int,
    *,
    yaw_scale: float = 1.0,
    pitch_scale: float = 1.0,
    max_step: int = 40,
) -> list[tuple[int, int]]:
    """Scale and split ``(dx, dy)`` into exact-sum chunked integer steps for Wine 3D camera rotation."""
    total_dx = int(round(float(dx) * float(yaw_scale)))
    total_dy = int(round(float(dy) * float(pitch_scale)))
    if total_dx == 0 and total_dy == 0:
        return []
    step_cap = max(1, int(max_step))
    n_steps = max(1, math.ceil(max(abs(total_dx), abs(total_dy)) / step_cap))
    steps: list[tuple[int, int]] = []
    acc_x = 0
    acc_y = 0
    for idx in range(1, n_steps + 1):
        target_x = int(round(total_dx * idx / n_steps))
        target_y = int(round(total_dy * idx / n_steps))
        sx = target_x - acc_x
        sy = target_y - acc_y
        acc_x = target_x
        acc_y = target_y
        if sx != 0 or sy != 0:
            steps.append((sx, sy))
    return steps


def send_relative_mouse_deltas(
    cx: float,
    cy: float,
    steps: Sequence[tuple[int, int]],
    *,
    step_interval: float = 0.014,
    quartz=None,
    sleep_fn: Callable[[float], Any] = wall_time.sleep,
) -> bool:
    """Post chunked Quartz ``kCGEventMouseMoved`` events anchored at ``(cx, cy)`` with raw HID deltas."""
    if not steps:
        return True
    q = quartz if quartz is not None else _import_quartz()
    if q is None:
        return False
    src = q.CGEventSourceCreate(q.kCGEventSourceStateHIDSystemState)
    pos = (float(cx), float(cy))
    interval = max(0.0, float(step_interval))
    for idx, (sdx, sdy) in enumerate(steps):
        ev = q.CGEventCreateMouseEvent(src, q.kCGEventMouseMoved, pos, q.kCGMouseButtonLeft)
        if not ev:
            return False
        q.CGEventSetIntegerValueField(ev, q.kCGMouseEventDeltaX, int(sdx))
        q.CGEventSetIntegerValueField(ev, q.kCGMouseEventDeltaY, int(sdy))
        q.CGEventPost(q.kCGHIDEventTap, ev)
        if interval > 0.0 and idx + 1 < len(steps):
            sleep_fn(interval)
    return True


def relative_camera_macos(
    controller,
    dx: int,
    dy: int,
    *,
    max_step: int = 40,
    step_interval: float = 0.014,
    quartz=None,
    appkit=None,
    sleep_fn: Callable[[float], Any] = wall_time.sleep,
) -> bool:
    """Rotate the 3D camera on macOS via fixed-center Quartz HID delta mouse events."""
    if (
        type(dx) is not int
        or type(dy) is not int
        or abs(dx) > MAX_CAMERA_PIXELS
        or abs(dy) > 300
    ):
        return False
    if dx == 0 and dy == 0:
        return True

    wid = extract_controller_window_id(controller)
    if wid is None:
        found = find_game_window(quartz=quartz)
        if found is None:
            return False
        wid = found.window_id

    session = active_session()
    if session is not None:
        adapter = MacOSForegroundInput(controller, lambda: False)
        adapter.check()

    if not is_window_foreground(wid, quartz=quartz, appkit=appkit):
        return False

    info = get_window_info(wid, quartz=quartz)
    if info is None:
        return False

    cx, cy = info.content_center
    yaw_scale, pitch_scale = get_camera_scales()
    steps = split_camera_deltas(
        dx,
        dy,
        yaw_scale=yaw_scale,
        pitch_scale=pitch_scale,
        max_step=max_step,
    )
    return send_relative_mouse_deltas(
        cx,
        cy,
        steps,
        step_interval=step_interval,
        quartz=quartz,
        sleep_fn=sleep_fn,
    )


def post_mouse_button_at_current(
    button: int,
    down: bool,
    *,
    fallback_pos: tuple[float, float] | None = None,
    quartz=None,
) -> bool:
    """Press or release a mouse button at the current cursor location without warping the cursor."""
    if button not in (0, 1, 2, 3, 4):
        return False
    q = quartz if quartz is not None else _import_quartz()
    if q is None:
        return False
    try:
        probe = q.CGEventCreate(None)
        loc = q.CGEventGetLocation(probe)
        pos = (float(loc.x), float(loc.y))
    except Exception:
        pos = fallback_pos if fallback_pos is not None else (0.0, 0.0)

    if button == 0:
        ev_type = q.kCGEventLeftMouseDown if down else q.kCGEventLeftMouseUp
        cg_btn = q.kCGMouseButtonLeft
    elif button == 1:
        ev_type = q.kCGEventRightMouseDown if down else q.kCGEventRightMouseUp
        cg_btn = q.kCGMouseButtonRight
    else:
        ev_type = q.kCGEventOtherMouseDown if down else q.kCGEventOtherMouseUp
        cg_btn = button

    src = q.CGEventSourceCreate(q.kCGEventSourceStateHIDSystemState)
    ev = q.CGEventCreateMouseEvent(src, ev_type, pos, cg_btn)
    if not ev:
        return False
    if button >= 2 and hasattr(q, "kCGMouseEventButtonNumber"):
        q.CGEventSetIntegerValueField(ev, q.kCGMouseEventButtonNumber, int(button))
    q.CGEventPost(q.kCGHIDEventTap, ev)
    return True


def post_key_event_cg(cg_keycode: int, down: bool, *, quartz=None) -> bool:
    """Post a raw Quartz keyboard event by macOS ``CGKeyCode`` (used for safe key cleanup)."""
    q = quartz if quartz is not None else _import_quartz()
    if q is None:
        return False
    src = q.CGEventSourceCreate(q.kCGEventSourceStateHIDSystemState)
    ev = q.CGEventCreateKeyboardEvent(src, int(cg_keycode), bool(down))
    if not ev:
        return False
    q.CGEventPost(q.kCGHIDEventTap, ev)
    return True


def scroll_wheel(dx: int, dy: int, *, quartz=None) -> bool:
    """Post a Quartz scroll-wheel event matching Win32 ``WHEEL_DELTA`` (120/notch) polarity."""
    if dx == 0 and dy == 0:
        return True
    q = quartz if quartz is not None else _import_quartz()
    if q is None:
        return False

    def _to_lines(delta: int) -> int:
        if delta == 0:
            return 0
        lines = int(round(float(delta) / 40.0))
        if lines == 0:
            return 1 if delta > 0 else -1
        return max(-15, min(15, lines))

    wheel_v = _to_lines(int(dy))
    wheel_h = _to_lines(int(dx))
    src = q.CGEventSourceCreate(q.kCGEventSourceStateHIDSystemState)
    ev = q.CGEventCreateScrollWheelEvent(
        src,
        q.kCGScrollEventUnitLine,
        2,
        wheel_v,
        wheel_h,
    )
    if not ev:
        return False
    q.CGEventPost(q.kCGHIDEventTap, ev)
    return True


# =============================================================================
# 6. MacOSTitlebarController (CustomController Proxy over MacOSController)
# =============================================================================

def _build_macos_titlebar_controller_class():
    from maa.controller import CustomController, MacOSController
    from maa.define import (
        MaaControllerFeatureEnum,
        MaaMacOSInputMethodEnum,
        MaaMacOSScreencapMethodEnum,
    )

    class MacOSTitlebarController(CustomController):
        """MaaFramework ``CustomController`` wrapping ``MacOSController`` with 32px titlebar alignment.

        - Inner ``MacOSController`` captures full raw window size (e.g. ``1920x1112``)
          with ``set_screenshot_use_raw_size(True)``.
        - ``screencap()`` dynamically computes ``titlebar_h = max(0, win_h - round(win_w * 9 / 16))``
          and crops the top ``titlebar_h`` rows so MaaFramework receives an exact 16:9
          ``1920x1080`` frame and scales it cleanly to ``1280x720``.
        - Mouse actions receive ``1920x1080`` content coordinates from MaaFramework and
          forward ``(x, y + titlebar_h)`` to the inner ``MacOSController`` in logical
          ``1920x1112`` coordinates.
        - Keyboard actions translate Win32 VK codes (used across MaaPetit Python actions
          and JSON pipelines) into macOS ``CGKeyCode`` before forwarding to ``MacOSController``.
        """

        def __init__(
            self,
            window_id: int,
            *,
            class_name: str = "",
            window_name: str = "",
            titlebar_h: int | None = None,
            inner_controller=None,
            screencap_method: int = int(MaaMacOSScreencapMethodEnum.ScreenCaptureKit),
            input_method: int = int(MaaMacOSInputMethodEnum.GlobalEvent),
        ) -> None:
            self._window_id = _coerce_window_id(window_id)
            if self._window_id <= 0:
                raise ValueError(f"无效的 macOS window_id：{window_id!r}")
            self._class_name = str(class_name or "")
            self._window_name = str(window_name or "")
            self._explicit_titlebar_h = int(titlebar_h) if titlebar_h is not None else None
            self._titlebar_h = int(titlebar_h) if titlebar_h is not None else 0
            self._last_raw_size: tuple[int, int] | None = None
            self._is_connected = False

            if inner_controller is not None:
                self._inner = inner_controller
            else:
                self._inner = MacOSController(
                    self._window_id,
                    screencap_method,
                    input_method,
                )
            if hasattr(self._inner, "set_screenshot_use_raw_size"):
                self._inner.set_screenshot_use_raw_size(True)

            super().__init__()
            self.set_screenshot_target_short_side(720)

        @property
        def window_id(self) -> int:
            return self._window_id

        @property
        def titlebar_h(self) -> int:
            return self._titlebar_h

        @property
        def last_raw_size(self) -> tuple[int, int] | None:
            return self._last_raw_size

        @property
        def inner_controller(self):
            return self._inner

        def get_features(self) -> int:
            # Delegate click/swipe/click_key directly to inner MacOSController while
            # still supporting touch_down/touch_move/touch_up/key_down/key_up.
            return int(MaaControllerFeatureEnum.Null)

        def connect(self) -> bool:
            ok = bool(self._inner.post_connection().wait().succeeded)
            self._is_connected = ok
            if ok:
                # Warm up inner raw geometry and auto-detect titlebar_h immediately.
                try:
                    cap = self._inner.post_screencap().wait()
                    raw = getattr(self._inner, "cached_image", None) if cap.succeeded else None
                    if raw is not None and getattr(raw, "size", 0) > 0:
                        win_h, win_w = int(raw.shape[0]), int(raw.shape[1])
                        self._last_raw_size = (win_w, win_h)
                        _, self._titlebar_h = crop_titlebar(raw, self._explicit_titlebar_h)
                except Exception as exc:
                    _LOGGER.debug("初始化 macOS 截图探测失败（将在后续截图重试）：%s", exc)
            return ok

        def connected(self) -> bool:  # type: ignore[override]
            inner_conn = getattr(self._inner, "connected", True)
            if callable(inner_conn):
                inner_conn = inner_conn()
            return bool(self._is_connected and inner_conn)

        def request_uuid(self) -> str:
            return f"macos-window-{self._window_id}"

        def get_custom_info(self) -> dict[str, Any]:
            return {
                "platform": "darwin",
                "window_id": self._window_id,
                "class_name": self._class_name,
                "window_name": self._window_name,
                "titlebar_h": self._titlebar_h,
                "vk_translated": True,
                "screencap_method": "ScreenCaptureKit",
                "input_method": "GlobalEvent",
            }

        def start_app(self, intent: str) -> bool:
            try:
                app = resolve_mac_launcher(intent)
                subprocess.Popen(["open", "-a", str(app)])
                return True
            except Exception:
                return False

        def stop_app(self, intent: str) -> bool:
            del intent
            return True

        def screencap(self) -> np.ndarray:
            job = self._inner.post_screencap().wait()
            if not job.succeeded:
                return np.empty((0, 0, 3), dtype=np.uint8)
            raw = getattr(self._inner, "cached_image", None)
            if raw is None or getattr(raw, "size", 0) == 0:
                return np.empty((0, 0, 3), dtype=np.uint8)
            win_h, win_w = int(raw.shape[0]), int(raw.shape[1])
            self._last_raw_size = (win_w, win_h)
            cropped, tb = crop_titlebar(raw, self._explicit_titlebar_h)
            self._titlebar_h = tb
            return cropped

        def click(self, x: int, y: int) -> bool:
            wx, wy = content_to_window_point(x, y, self._titlebar_h)
            return bool(self._inner.post_click(wx, wy).wait().succeeded)

        def swipe(self, x1: int, y1: int, x2: int, y2: int, duration: int) -> bool:
            wx1, wy1 = content_to_window_point(x1, y1, self._titlebar_h)
            wx2, wy2 = content_to_window_point(x2, y2, self._titlebar_h)
            return bool(self._inner.post_swipe(wx1, wy1, wx2, wy2, int(duration)).wait().succeeded)

        def touch_down(self, contact: int, x: int, y: int, pressure: int) -> bool:
            wx, wy = content_to_window_point(x, y, self._titlebar_h)
            return bool(self._inner.post_touch_down(wx, wy, int(contact), int(pressure)).wait().succeeded)

        def touch_move(self, contact: int, x: int, y: int, pressure: int) -> bool:
            wx, wy = content_to_window_point(x, y, self._titlebar_h)
            return bool(self._inner.post_touch_move(wx, wy, int(contact), int(pressure)).wait().succeeded)

        def touch_up(self, contact: int) -> bool:
            return bool(self._inner.post_touch_up(int(contact)).wait().succeeded)

        def click_key(self, keycode: int) -> bool:
            cg = vk_to_cgkeycode(int(keycode))
            return bool(self._inner.post_click_key(cg).wait().succeeded)

        def key_down(self, keycode: int) -> bool:
            cg = vk_to_cgkeycode(int(keycode))
            return bool(self._inner.post_key_down(cg).wait().succeeded)

        def key_up(self, keycode: int) -> bool:
            cg = vk_to_cgkeycode(int(keycode))
            return bool(self._inner.post_key_up(cg).wait().succeeded)

        def input_text(self, text: str) -> bool:
            return bool(self._inner.post_input_text(str(text)).wait().succeeded)

        def scroll(self, dx: int, dy: int) -> bool:
            return scroll_wheel(int(dx), int(dy))

        def relative_move(self, dx: int, dy: int) -> bool:
            return relative_camera_macos(self, int(dx), int(dy))

    return MacOSTitlebarController


_MACOS_TITLEBAR_CTRL_CLS = None


def create_macos_controller(
    window_id: int,
    *,
    class_name: str = "",
    window_name: str = "",
    titlebar_h: int | None = None,
    inner_controller=None,
):
    """Instantiate ``MacOSTitlebarController`` wrapping ``MacOSController``."""
    global _MACOS_TITLEBAR_CTRL_CLS
    if _MACOS_TITLEBAR_CTRL_CLS is None:
        _MACOS_TITLEBAR_CTRL_CLS = _build_macos_titlebar_controller_class()
    return _MACOS_TITLEBAR_CTRL_CLS(
        window_id,
        class_name=class_name,
        window_name=window_name,
        titlebar_h=titlebar_h,
        inner_controller=inner_controller,
    )


# =============================================================================
# 7. MacOSForegroundInput (Foreground-Exclusive Adapter for controller.py)
# =============================================================================

class MacOSForegroundInput(ForegroundInput):
    """Foreground-exclusive macOS input adapter matching ``ForegroundInput``'s full interface."""

    def __init__(self, controller, stopped, ready=lambda: True, bindings=None):
        self.controller = controller
        self.stopped = stopped
        self.ready = ready
        self.held: set[int] = set()
        self.buttons: set[int] = set()
        self._bg_left_held = False
        self._bg_left_lparam = 0
        self.bindings = bindings or GameKeys()
        self.user32 = None
        self.kernel32 = None
        self.platform_mode = "macos"
        self.supports_background_window_messages = False

        try:
            info = controller.info
        except (OSError, RuntimeError, ValueError, TypeError, AttributeError) as error:
            raise NavigationError("无法读取当前连接的游戏窗口，请重新连接后再试。") from error

        wid = extract_controller_window_id(controller)
        if wid is None or (isinstance(info, dict) and not is_macos_controller_info(info)):
            raise NavigationError("当前连接没有有效的 macOS 游戏窗口，导航已停止。")

        self.hwnd = wid
        self.window_id = wid
        self.titlebar_h = int(info.get("titlebar_h", 0)) if isinstance(info, dict) else 0
        self._vk_translated = bool(info.get("vk_translated", False)) if isinstance(info, dict) else False
        # Wine on macOS only accepts keyboard input when foreground; keep foreground-exclusive
        # mode across task_control / exploration / fishing / rhythm modules.
        self.capture_requires_foreground = True

        if not self.window_alive():
            raise GameWindowClosed("连接的游戏窗口已经关闭，请重新连接。")

        session = active_session()
        if session is not None:
            session.register(self)

    def _key_for_controller(self, vk: int) -> int:
        if self._vk_translated:
            return int(vk)
        return vk_to_cgkeycode(int(vk))

    def window_alive(self) -> bool:
        return is_window_alive(self.hwnd)

    def minimized(self) -> bool:
        return is_window_minimized(self.hwnd)

    def foreground(self) -> bool:
        return is_window_foreground(self.hwnd)

    def capturable(self) -> bool:
        return bool(self.window_alive() and not self.minimized())

    def _activate_window(self, target_hwnd: int) -> bool:
        return focus_window(target_hwnd)

    def check(self) -> None:
        if self.stopped():
            raise NavigationError("已停止导航。")
        session = active_session()
        if session is not None:
            session.wait(self, require_foreground=True)
        elif not self.foreground():
            self.release()
            while not self.foreground():
                if self.stopped():
                    raise NavigationError("任务已停止。")
                if not self.window_alive():
                    raise GameWindowClosed("连接的游戏窗口已经关闭，请重新连接。")
                time.sleep(0.05)

    def pulse_key_brief_focus(self, key: int) -> bool:
        if type(key) is not int or not 0 < key < 256:
            raise NavigationError("按键参数无效。")
        if self.stopped() or not self.capturable():
            return False
        if not self.foreground():
            if not self._activate_window(self.hwnd):
                return False
            wall_time.sleep(0.12)
        if not self.foreground() or self.stopped():
            return False
        return bool(self.controller.post_click_key(self._key_for_controller(key)).wait().succeeded)

    def click_window_key(self, key, pause=None, seconds: float = 0.05) -> bool:
        if type(key) is not int or not 0 < key < 256 or not 0.01 <= seconds <= 1:
            raise NavigationError("按键参数无效。")
        if self.stopped() or not self.capturable():
            return False
        if not self.foreground():
            if not self._activate_window(self.hwnd):
                return False
            wall_time.sleep(0.08)
        code = self._key_for_controller(key)
        if not self.controller.post_key_down(code).wait().succeeded:
            return False
        try:
            if pause is not None:
                return bool(pause(seconds))
            wall_time.sleep(seconds)
            return not self.stopped()
        finally:
            try:
                self.controller.post_key_up(code).wait()
            except Exception:
                self.force_key_up(key)

    def click_window_pos(
        self,
        x,
        y,
        pause=None,
        seconds: float = 0.06,
        *,
        with_cursor_pos: bool = True,
        hold_alt: bool = False,
        ref_size: tuple[int, int] = (1280, 720),
    ) -> bool:
        del pause, seconds, with_cursor_pos
        if self.stopped() or not self.capturable():
            return False
        if not self.foreground():
            if not self._activate_window(self.hwnd):
                return False
            wall_time.sleep(0.06)
        ref_w, ref_h = ref_size
        cx = max(0, min(1279, int(round(float(x) * 1280.0 / max(1, ref_w)))))
        cy = max(0, min(719, int(round(float(y) * 720.0 / max(1, ref_h)))))
        alt_code = self._key_for_controller(18) if hold_alt else None
        if alt_code is not None:
            self.controller.post_key_down(alt_code).wait()
            wall_time.sleep(0.06)
        try:
            return bool(self.controller.post_click(cx, cy).wait().succeeded)
        finally:
            if alt_code is not None:
                try:
                    self.controller.post_key_up(alt_code).wait()
                except Exception:
                    self.force_key_up(18)

    def swipe_window_pos(
        self,
        begin: tuple[int, int],
        end: tuple[int, int],
        duration_ms: int = 160,
        *,
        end_hold_ms: int = 0,
        ref_size: tuple[int, int] = (1280, 720),
    ) -> bool:
        if self.stopped() or not self.capturable():
            return False
        if not self.foreground():
            if not self._activate_window(self.hwnd):
                return False
            wall_time.sleep(0.06)
        ref_w, ref_h = ref_size
        b = (
            max(0, min(1279, int(round(begin[0] * 1280.0 / max(1, ref_w))))),
            max(0, min(719, int(round(begin[1] * 720.0 / max(1, ref_h))))),
        )
        e = (
            max(0, min(1279, int(round(end[0] * 1280.0 / max(1, ref_w))))),
            max(0, min(719, int(round(end[1] * 720.0 / max(1, ref_h))))),
        )
        return swipe_controller(
            self.controller,
            b,
            e,
            duration_ms=duration_ms,
            end_hold_ms=end_hold_ms,
            stopped=self.stopped,
            ready=self.foreground,
            release_fallback=lambda: self.force_release_mouse(0),
        )

    def scroll_window_pos(
        self,
        x: int,
        y: int,
        dx: int,
        dy: int,
        *,
        steps: int = 1,
        step_interval: float = 0.025,
        ref_size: tuple[int, int] = (1280, 720),
    ) -> bool:
        if self.stopped() or not self.capturable():
            return False
        if not self.foreground():
            if not self._activate_window(self.hwnd):
                return False
            wall_time.sleep(0.06)
        ref_w, ref_h = ref_size
        sx = max(0, min(1279, int(round(x * 1280.0 / max(1, ref_w)))))
        sy = max(0, min(719, int(round(y * 720.0 / max(1, ref_h)))))
        return scroll_controller(
            self.controller,
            sx,
            sy,
            dx,
            dy,
            steps=steps,
            step_interval=step_interval,
            stopped=self.stopped,
            ready=self.foreground,
        )

    def bg_left_down(self) -> bool:
        if self.stopped() or not self.foreground():
            return False
        if self._bg_left_held:
            return True
        self.mouse_down(0)
        self._bg_left_held = True
        return True

    def bg_left_up(self) -> bool:
        if not self._bg_left_held:
            return True
        self._bg_left_held = False
        self.release_mouse(0)
        return True

    def _down(self, binding: Binding) -> None:
        self.check()
        if binding.kind == "key" and binding.code in self.held:
            return
        if binding.kind == "mouse":
            if binding.code in self.buttons:
                return
            self.mouse_down(binding.code)
            return
        self.held.add(binding.code)
        code = self._key_for_controller(binding.code)
        if not self.controller.post_key_down(code).wait().succeeded:
            raise NavigationError("宏按键输入失败。")

    def _up(self, binding: Binding) -> None:
        self.check()
        if binding.kind == "mouse":
            if binding.code in self.buttons:
                self.mouse_up(binding.code)
        elif binding.code in self.held:
            code = self._key_for_controller(binding.code)
            if not self.controller.post_key_up(code).wait().succeeded:
                raise NavigationError("按键释放失败。")
            self.held.discard(binding.code)

    def key_up(self, key) -> None:
        from game_keys import MACRO_KEYS
        if key not in MACRO_KEYS:
            raise NavigationError("宏按键未登记。")
        self.check()
        binding = self.bindings.get(key)
        if binding.kind == "mouse":
            if binding.code in self.buttons:
                self.mouse_up(binding.code)
            return
        if binding.code not in self.held:
            return
        code = self._key_for_controller(binding.code)
        if not self.controller.post_key_up(code).wait().succeeded:
            raise NavigationError("宏按键释放失败。")
        self.held.discard(binding.code)

    def release_key(self, key: int) -> None:
        if key not in self.held:
            return
        try:
            if self.foreground():
                try:
                    code = self._key_for_controller(key)
                    released = bool(self.controller.post_key_up(code).wait().succeeded)
                except (OSError, RuntimeError, ValueError):
                    released = False
                if not released:
                    self.force_key_up(key)
            else:
                self.force_key_up(key)
        finally:
            self.held.discard(key)

    def mouse_down(self, button: int = 0) -> None:
        if button not in (0, 1, 2, 3, 4):
            raise NavigationError("鼠标按键未登记。")
        self.check()
        self.buttons.add(button)
        info = get_window_info(self.hwnd)
        fallback = info.content_center if info is not None else None
        if not post_mouse_button_at_current(button, True, fallback_pos=fallback):
            self.buttons.discard(button)
            raise NavigationError("鼠标动作输入失败。")

    def mouse_up(self, button: int = 0) -> None:
        if button not in self.buttons:
            raise NavigationError("鼠标按键尚未按下。")
        self.check()
        info = get_window_info(self.hwnd)
        fallback = info.content_center if info is not None else None
        ok = post_mouse_button_at_current(button, False, fallback_pos=fallback)
        if not ok:
            ok = bool(self.controller.post_touch_up(button).wait().succeeded)
        if not ok:
            raise NavigationError("鼠标动作释放失败。")
        self.buttons.discard(button)

    def release_mouse(self, button: int) -> None:
        if button not in self.buttons:
            return
        try:
            self.force_release_mouse(button)
        finally:
            self.buttons.discard(button)

    def force_key_up(self, key: int) -> None:
        try:
            cg = vk_to_cgkeycode(int(key))
        except ValueError:
            return
        post_key_event_cg(cg, False)

    def force_mouse_up(self, button: int) -> None:
        info = get_window_info(self.hwnd)
        fallback = info.content_center if info is not None else None
        post_mouse_button_at_current(button, False, fallback_pos=fallback)

    def force_release_mouse(self, button: int = 0) -> None:
        self.force_mouse_up(button)


# =============================================================================
# 8. Clipboard (pbcopy / pbpaste)
# =============================================================================

def get_clipboard_text() -> str | None:
    """Read UTF-8 text from the macOS pasteboard via ``pbpaste``."""
    try:
        env = dict(os.environ)
        env.setdefault("LANG", "en_US.UTF-8")
        res = subprocess.run(
            ["pbpaste"],
            capture_output=True,
            timeout=3.0,
            env=env,
        )
        if res.returncode != 0:
            return None
        return res.stdout.decode("utf-8", errors="replace")
    except Exception:
        return None


def set_clipboard_text(text: str) -> bool:
    """Write UTF-8 text to the macOS pasteboard via ``pbcopy``."""
    try:
        env = dict(os.environ)
        env.setdefault("LANG", "en_US.UTF-8")
        res = subprocess.run(
            ["pbcopy"],
            input=str(text).encode("utf-8"),
            capture_output=True,
            timeout=3.0,
            env=env,
        )
        return res.returncode == 0
    except Exception:
        return False


# =============================================================================
# 9. MacGacha Launch, Game Prepare, & Graceful Close
# =============================================================================

def resolve_mac_launcher(value: str = "") -> Path:
    """Locate ``/Applications/MacGacha.app`` or a user-specified macOS launcher bundle."""
    if value:
        raw = os.path.expandvars(str(value).strip().strip('"'))
        path = Path(raw).expanduser()
        if path.exists():
            return path.resolve()
        raise ValueError(f"未找到指定的 macOS 启动器路径：{path}")

    for candidate in (
        DEFAULT_MACGACHA_APP,
        Path.home() / "Applications" / "MacGacha.app",
    ):
        if candidate.exists():
            return candidate.resolve()
    raise ValueError("未找到 /Applications/MacGacha.app，请确认已安装 MacGacha 或手动指定启动器路径。")


def launch_game_macos(
    program: Path,
    timeout: float,
    record: dict[str, Any],
    *,
    save_record: Callable[[dict[str, Any]], Any] | None = None,
) -> None:
    """Launch MacGacha on macOS and wait until the 《星布谷地》 window appears."""
    found = find_game_window()
    if found is None:
        if "macgacha" in program.name.lower():
            game_id = os.environ.get("MAAPETIT_MACGACHA_GAME_ID", "petit-planet-cn").strip() or "petit-planet-cn"
            subprocess.Popen(
                ["/usr/bin/open", "-a", str(program), f"macgacha://play/{game_id}", "--args", "--macgacha-shortcut"]
            )
        else:
            subprocess.Popen(["open", "-a", str(program)])
    record["stage"] = "wait_game"
    if save_record is not None:
        save_record(record)

    deadline = wall_time.monotonic() + float(timeout)
    while wall_time.monotonic() < deadline:
        found = find_game_window()
        if found is not None:
            record.update(
                success=True,
                stage="game_window",
                game_hwnd=found.window_id,
                game_class=found.class_name,
                remaining_seconds=max(0.0, deadline - wall_time.monotonic()),
            )
            if save_record is not None:
                save_record(record)
            return
        wall_time.sleep(0.5)
    raise RuntimeError("等待 MacGacha 启动《星布谷地》窗口超时，请检查 MacGacha 界面提示。")


def ensure_local_framework_mode() -> str:
    """Lock ``maa.library.Library`` in direct framework mode before importing ``registration``.

    ``maa.agent.__init__`` calls ``Library.open(..., agent_server=True)``, which flips
    ``Library._is_agent_server`` if ``Library._api_properties_initialized`` is still False.
    Calling ``Library.version()`` once locks direct framework mode for in-process ``Tasker``.
    """
    from maa.library import Library

    return str(Library.version())


def prepare_game_macos(
    root: Path,
    timeout: float,
    record: dict[str, Any],
    *,
    save_record: Callable[[dict[str, Any]], Any] | None = None,
) -> None:
    """Connect to the macOS game window and run ``MaaPetit_StartGame`` until in-game ready."""
    ensure_local_framework_mode()
    from maa.resource import Resource
    from maa.tasker import Tasker

    from client_config import mxu_config
    from file_io import data_root
    from game_view import DISPLAY_PROFILE_NODE, DisplayProfile
    from network_recovery import NETWORK_RECONNECT_NODE, network_reconnect_override_from_mxu_config
    from registration import local_registration

    data_dir = data_root(root)
    config = mxu_config(data_dir) or mxu_config(root) or {}
    option = (config.get("globalOptionValues") or {}).get("GameDisplayProfile") or {}
    profile = (
        DisplayProfile.FULLSCREEN
        if option.get("caseName") == DisplayProfile.FULLSCREEN
        else DisplayProfile.WINDOWED
    )
    reconnect_param = network_reconnect_override_from_mxu_config(config)

    startup_log_dir = data_dir / "logs" / "startup" / "framework"
    startup_log_dir.mkdir(parents=True, exist_ok=True)
    Tasker.set_log_dir(str(startup_log_dir))
    Tasker.set_save_on_error(False)

    remaining = float(record.get("remaining_seconds", timeout))
    restarts = 0
    record.update(success=False, stage="enter_game")
    if save_record is not None:
        save_record(record)

    win = find_game_window()
    with AbcInputSourceGuard():
        while win is not None and remaining >= 30.0:
            preparing_at = wall_time.monotonic()
            if not focus_window(win.window_id):
                raise RuntimeError("未能自动将《星布谷地》窗口置前，请检查辅助功能权限后重试。")

            resource = Resource()
            resource.use_cpu()
            if not resource.post_bundle(root / "resource").wait().succeeded:
                raise RuntimeError("无法加载进入游戏所需的项目资源。")

            with local_registration(resource) as handlers:
                from action import daily_config as _daily_config  # noqa: F401
                from action import game_key as _game_key  # noqa: F401
                from action import start_game as _start_game  # noqa: F401
                from recognition import ui_template as _ui_template  # noqa: F401

            controller = create_macos_controller(
                win.window_id,
                class_name=win.class_name,
                window_name=win.window_name,
            )
            if not controller.post_connection().wait().succeeded:
                raise RuntimeError("无法连接 macOS 游戏窗口。")

            tasker = Tasker()
            if not tasker.bind(resource, controller):
                raise RuntimeError("无法建立 macOS 启动会话。")

            record.update(
                game_hwnd=win.window_id,
                game_class=win.class_name,
                screencap="ScreenCaptureKit",
                titlebar_h=controller.titlebar_h,
            )
            remaining -= wall_time.monotonic() - preparing_at
            if remaining < 30.0:
                break

            action = handlers["maapetit.start_game"]
            record["stage"] = "enter_game"
            if save_record is not None:
                save_record(record)
            try:
                result = tasker.post_task(
                    "MaaPetit_StartGame",
                    {
                        DISPLAY_PROFILE_NODE: {"custom_action_param": {"profile": profile}},
                        NETWORK_RECONNECT_NODE: {"custom_action_param": reconnect_param},
                        "MaaPetit_StartGame": {
                            "custom_action_param": {
                                "timeout": min(900, int(remaining)),
                                "bootstrap": True,
                                "allow_restart": restarts < 3,
                            }
                        },
                    },
                ).wait().get()
            finally:
                action.callback_finished.wait()
                tasker.post_stop().wait()

            remaining -= getattr(action, "elapsed_seconds", 0.0)
            if not getattr(action, "restart_requested", False):
                if result and result.status.succeeded:
                    record.update(
                        success=True,
                        stage="ready",
                        restarts=restarts,
                        game_hwnd=win.window_id,
                        game_class=win.class_name,
                    )
                    return
                raise RuntimeError("尚未完成进入游戏，请检查 logs/startup 中的记录和截图。")

            restarts += 1
            previous_wid = win.window_id
            record.update(stage="wait_restart", restarts=restarts, previous_game_hwnd=previous_wid)
            if save_record is not None:
                save_record(record)
            del result, tasker, controller, resource, handlers, action

            waiting_at = wall_time.monotonic()
            deadline = waiting_at + remaining
            disappeared = False
            while wall_time.monotonic() < deadline:
                disappeared = disappeared or (not is_window_alive(previous_wid))
                candidate = find_game_window()
                if candidate is not None and (candidate.window_id != previous_wid or disappeared):
                    win = candidate
                    remaining -= wall_time.monotonic() - waiting_at
                    record.update(stage="enter_game", game_hwnd=win.window_id, game_class=win.class_name)
                    break
                if not disappeared and wall_time.monotonic() - waiting_at >= 15.0:
                    raise RuntimeError("重启确认后原游戏窗口仍未关闭，请检查游戏提示。")
                wall_time.sleep(0.25)
            else:
                raise RuntimeError("等待更新后的游戏窗口超时，请检查游戏是否已自动重启。")
    raise RuntimeError("启动等待时间已用完，请检查游戏更新或登录提示。")


def _is_pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def close_game_macos(
    runtime,
    *,
    force_kill: bool = True,
    graceful_wait: float = 6.0,
    sleep_fn: Callable[[Any, float], None] | None = None,
    quartz=None,
    appkit=None,
) -> bool:
    """Gracefully terminate 《星布谷地》 on macOS with optional SIGKILL fallback."""
    ctrl = getattr(runtime, "controller", None)
    ctrl_info: dict[str, Any] = {}
    if ctrl is not None:
        try:
            raw_info = ctrl.info
            if isinstance(raw_info, dict):
                ctrl_info = raw_info
        except Exception:
            ctrl_info = {}

    wid = extract_controller_window_id(ctrl)
    info = get_window_info(wid, quartz=quartz) if wid is not None else None
    if info is None:
        found = find_game_window(quartz=quartz)
        if found is None:
            runtime.log("《星布谷地》窗口已关闭。")
            return True
        info = found
        wid = found.window_id

    effective_cls = info.class_name or str(ctrl_info.get("class_name") or "")
    effective_title = info.window_name or str(ctrl_info.get("window_name") or "")
    if not is_game_window_match(effective_cls, effective_title) and not is_game_window_match(
        str(ctrl_info.get("class_name") or ""),
        str(ctrl_info.get("window_name") or ""),
    ):
        runtime.log("当前连接窗口不是《星布谷地》，为安全起见未执行关闭。")
        return False

    pid = int(info.owner_pid)
    if runtime.stopped:
        raise TaskStopped("任务已停止。")

    runtime.log("正在关闭《星布谷地》游戏窗口……")
    terminated_req = False
    ak = appkit if appkit is not None else _import_appkit()
    if ak is not None and pid > 0:
        try:
            app = ak.NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
            if app is not None:
                terminated_req = bool(app.terminate())
        except Exception:
            terminated_req = False

    if not terminated_req and pid > 0:
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            runtime.log("已正常关闭《星布谷地》。")
            return True
        except OSError as exc:
            _LOGGER.debug("SIGTERM 发送失败：%s", exc)

    deadline = wall_time.monotonic() + max(1.0, float(graceful_wait))
    while wall_time.monotonic() < deadline:
        win_gone = wid is None or not is_window_alive(wid, quartz=quartz)
        pid_gone = pid <= 0 or not _is_pid_alive(pid)
        if win_gone and pid_gone:
            runtime.log("已正常关闭《星布谷地》。")
            return True
        if sleep_fn is not None:
            sleep_fn(runtime, 0.25)
        else:
            wall_time.sleep(0.25)

    if force_kill and pid > 0 and _is_pid_alive(pid):
        runtime.log("窗口未在预期时间内退出，正在强制结束《星布谷地》进程……", detail=True)
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            runtime.log("已关闭《星布谷地》。")
            return True
        except OSError:
            runtime.log("未能结束《星布谷地》进程，请检查权限后手动关闭。")
            return False
        kill_deadline = wall_time.monotonic() + 3.0
        while wall_time.monotonic() < kill_deadline and _is_pid_alive(pid):
            wall_time.sleep(0.1)
        if not _is_pid_alive(pid):
            runtime.log("已关闭《星布谷地》。")
            return True
        runtime.log("未能结束《星布谷地》进程，请检查权限后手动关闭。")
        return False

    if wid is not None and not is_window_alive(wid, quartz=quartz):
        runtime.log("已关闭《星布谷地》窗口。")
        return True

    runtime.log("已发送关闭请求，但游戏尚未退出（可在选项中开启超时强制结束）。")
    return True


# =============================================================================
# 10. ONNX Runtime .dylib Discovery (for ort_ctypes on macOS)
# =============================================================================

def find_onnxruntime_dylib(explicit_path: str | Path | None = None) -> Path | None:
    """Locate MaaFramework's bundled ``libonnxruntime*.dylib`` on macOS, or return ``None`` for cv2.dnn fallback."""
    if os.environ.get("MAAPETIT_DISABLE_ORT_CTYPES", "").strip().lower() in ("1", "true", "yes"):
        return None
    if explicit_path is not None:
        p = Path(explicit_path)
        return p if p.is_file() else None

    search_dirs: list[Path] = []
    env_dir = os.environ.get("MAAFW_BINARY_PATH")
    if env_dir:
        search_dirs.append(Path(env_dir))
    repo_root = Path(__file__).resolve().parents[1]
    search_dirs.append(repo_root / "maafw")
    search_dirs.append(Path.cwd() / "maafw")
    try:
        spec = importlib.util.find_spec("maa")
    except (ImportError, ValueError):
        spec = None
    if spec is not None:
        maa_root = None
        if spec.origin:
            maa_root = Path(spec.origin).resolve().parent
        elif spec.submodule_search_locations:
            maa_root = Path(next(iter(spec.submodule_search_locations))).resolve()
        if maa_root is not None:
            search_dirs.append(maa_root / "bin")
            search_dirs.append(maa_root / "lib")

    seen: set[str] = set()
    for directory in search_dirs:
        if not directory.is_dir():
            continue
        for name in ("libonnxruntime_maa.dylib", "libonnxruntime.dylib"):
            cand = directory / name
            key = str(cand)
            if key not in seen and cand.is_file():
                return cand
            seen.add(key)
        for cand in sorted(directory.glob("libonnxruntime*.dylib")):
            key = str(cand)
            if key not in seen and cand.is_file():
                return cand
            seen.add(key)
    return None


@contextmanager
def macos_foreground_guard(window_id: int | None = None):
    """Convenience context manager combining ABC IME switch + window activation."""
    with AbcInputSourceGuard() as ime_guard:
        if window_id is not None and window_id > 0:
            focus_window(window_id)
        yield ime_guard
