"""Unit tests for Stage 2A macOS core engine port and local runner (mocked on Linux/CI)."""
from __future__ import annotations

import ctypes
import importlib
import io
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

import numpy as np

try:
    from tests._support import ROOT, ensure_paths, ensure_runtime_stubs
except ImportError:
    from _support import ROOT, ensure_paths, ensure_runtime_stubs

ensure_paths()
ensure_runtime_stubs()

import platform_macos as pm  # noqa: E402


class _FakeJob:
    def __init__(self, succeeded: bool = True, value=None):
        self.succeeded = succeeded
        self._value = value

    def wait(self):
        return self

    def get(self):
        return self._value


class _FakeInnerMacOSController:
    """Mock inner MacOSController returning a 1920x1112 frame with a 32px white titlebar."""

    def __init__(self, win_w: int = 1920, win_h: int = 1112, titlebar_h: int = 32):
        self.win_w = win_w
        self.win_h = win_h
        self.titlebar_h = titlebar_h
        self.raw_size_enabled = False
        self.connected = True
        self.events: list[tuple] = []
        self.cached_image: np.ndarray | None = None

    def set_screenshot_use_raw_size(self, enable: bool) -> None:
        self.raw_size_enabled = bool(enable)

    def post_connection(self):
        self.events.append(("connect",))
        return _FakeJob(True)

    def post_screencap(self):
        img = np.zeros((self.win_h, self.win_w, 3), dtype=np.uint8)
        if self.titlebar_h > 0:
            img[: self.titlebar_h, :, :] = 255  # white macOS titlebar
        img[self.titlebar_h :, :, :] = (200, 100, 50)  # game content canvas
        self.cached_image = img
        self.events.append(("screencap",))
        return _FakeJob(True, img)

    def post_click(self, x: int, y: int, contact: int = 0, pressure: int = 1):
        self.events.append(("click", x, y, contact, pressure))
        return _FakeJob(True)

    def post_swipe(self, x1: int, y1: int, x2: int, y2: int, duration: int, contact: int = 0, pressure: int = 1):
        self.events.append(("swipe", x1, y1, x2, y2, duration))
        return _FakeJob(True)

    def post_touch_down(self, x: int, y: int, contact: int = 0, pressure: int = 1):
        self.events.append(("touch_down", x, y, contact, pressure))
        return _FakeJob(True)

    def post_touch_move(self, x: int, y: int, contact: int = 0, pressure: int = 1):
        self.events.append(("touch_move", x, y, contact, pressure))
        return _FakeJob(True)

    def post_touch_up(self, contact: int = 0):
        self.events.append(("touch_up", contact))
        return _FakeJob(True)

    def post_click_key(self, key: int):
        self.events.append(("click_key", key))
        return _FakeJob(True)

    def post_key_down(self, key: int):
        self.events.append(("key_down", key))
        return _FakeJob(True)

    def post_key_up(self, key: int):
        self.events.append(("key_up", key))
        return _FakeJob(True)

    def post_input_text(self, text: str):
        self.events.append(("input_text", text))
        return _FakeJob(True)


class _FakeQuartz:
    kCGWindowListOptionIncludingWindow = 1 << 3
    kCGWindowListOptionAll = 0
    kCGWindowListExcludeDesktopElements = 1 << 4
    kCGNullWindowID = 0
    kCGEventSourceStateHIDSystemState = 1
    kCGEventMouseMoved = 5
    kCGEventLeftMouseDown = 1
    kCGEventLeftMouseUp = 2
    kCGEventRightMouseDown = 3
    kCGEventRightMouseUp = 4
    kCGEventOtherMouseDown = 25
    kCGEventOtherMouseUp = 26
    kCGMouseButtonLeft = 0
    kCGMouseButtonRight = 1
    kCGMouseEventDeltaX = 4
    kCGMouseEventDeltaY = 5
    kCGMouseEventButtonNumber = 3
    kCGHIDEventTap = 0
    kCGScrollEventUnitLine = 1

    def __init__(self, windows: dict[int, dict] | None = None):
        self.windows = windows or {}
        self.posted: list[dict] = []

    def CGWindowListCopyWindowInfo(self, _opts: int, wid: int):
        if wid:
            item = self.windows.get(int(wid))
            return [item] if item is not None else []
        return list(self.windows.values())

    def CGEventSourceCreate(self, state: int):
        return ("src", state)

    def CGEventCreate(self, _src):
        return {"kind": "probe"}

    def CGEventGetLocation(self, _ev):
        return SimpleNamespace(x=500.0, y=400.0)

    def CGEventCreateMouseEvent(self, src, ev_type, pos, button):
        return {"kind": "mouse", "src": src, "type": ev_type, "pos": pos, "button": button, "fields": {}}

    def CGEventCreateKeyboardEvent(self, src, keycode, down):
        return {"kind": "key", "src": src, "keycode": keycode, "down": down, "fields": {}}

    def CGEventCreateScrollWheelEvent(self, src, unit, count, wheel1, wheel2):
        return {"kind": "scroll", "src": src, "unit": unit, "count": count, "wheel1": wheel1, "wheel2": wheel2}

    def CGEventSetIntegerValueField(self, ev, field, value):
        ev["fields"][field] = value

    def CGEventPost(self, tap, ev):
        self.posted.append({"tap": tap, **ev})


class _FakeCarbonTIS:
    def __init__(self, current_id: str, available: Sequence[str] | None = None):
        self.current_id = current_id
        self.available = set(available or [current_id, pm.ABC_INPUT_SOURCE_ID])
        self.history: list[str] = []

    def get_current_id(self) -> str | None:
        return self.current_id

    def select_by_id(self, target_id: str) -> bool:
        if target_id not in self.available:
            return False
        self.current_id = target_id
        self.history.append(target_id)
        return True


class TestDarwinCleanImports(unittest.TestCase):
    def test_all_agent_modules_import_cleanly_on_simulated_darwin(self) -> None:
        import subprocess

        script = r"""
import ctypes, importlib, pathlib, sys, types
sys.platform = "darwin"
sys.modules["_scproxy"] = types.SimpleNamespace(
    _get_proxy_settings=lambda: {}, _get_proxies=lambda: {}
)
def _no_windll(*_a, **_kw):
    raise AssertionError("ctypes.WinDLL must not be called on darwin")
ctypes.WinDLL = _no_windll

root = pathlib.Path(sys.argv[1])
agent_dir = root / "agent"
sys.path.insert(0, str(root))
sys.path.insert(0, str(agent_dir))

# Lock MaaFramework in direct mode before registration imports maa.agent,
# and enable local registration mode (matching tools/macos_runner.py).
import platform_macos as pm
try:
    pm.ensure_local_framework_mode()
except Exception:
    pass
import registration
registration._LOCAL_REGISTRATION.set(True)

imported = 0
failed = []
for path in sorted(agent_dir.rglob("*.py")):
    if path.name == "main.py":
        continue
    rel = path.relative_to(agent_dir).with_suffix("")
    mod_name = ".".join(rel.parts)
    if mod_name.endswith(".__init__"):
        mod_name = mod_name[:-9]
    if not mod_name:
        continue
    try:
        importlib.import_module(mod_name)
        imported += 1
    except Exception as exc:
        failed.append((mod_name, f"{type(exc).__name__}: {exc}"))

assert not failed, f"Failed imports on simulated darwin: {failed}"
assert imported >= 60, f"expected >= 60 modules, got {imported}"
print(f"IMPORTED_OK={imported}")
"""
        res = subprocess.run(
            [sys.executable, "-c", script, str(ROOT)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(res.returncode, 0, f"stdout:\n{res.stdout}\nstderr:\n{res.stderr}")
        self.assertIn("IMPORTED_OK=", res.stdout)


class TestTitlebarAndMacOSController(unittest.TestCase):
    def test_compute_titlebar_height_and_crop_math(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(pm.ENV_TITLEBAR_H, None)
            self.assertEqual(pm.compute_titlebar_height(1920, 1112), 32)
            self.assertEqual(pm.compute_titlebar_height(1920, 1080), 0)
            self.assertEqual(pm.compute_titlebar_height(1280, 752), 32)
            self.assertEqual(pm.compute_titlebar_height(0, 0), 0)

        with mock.patch.dict(os.environ, {pm.ENV_TITLEBAR_H: "28"}):
            self.assertEqual(pm.compute_titlebar_height(1920, 1112), 28)

        raw = np.zeros((1112, 1920, 3), dtype=np.uint8)
        raw[:32, :, :] = 255
        raw[32:, :, :] = 42
        cropped, tb = pm.crop_titlebar(raw)
        self.assertEqual(tb, 32)
        self.assertEqual(cropped.shape, (1080, 1920, 3))
        self.assertTrue(cropped.flags["C_CONTIGUOUS"])
        self.assertEqual(int(cropped[0, 0, 0]), 42)
        self.assertEqual(pm.content_to_window_point(960, 540, tb), (960, 572))

        cx, cy, cw, ch, tb2 = pm.window_to_content_rect(100.0, 50.0, 1920.0, 1112.0)
        self.assertEqual((cx, cy, cw, ch, tb2), (100.0, 82.0, 1920.0, 1080.0, 32))

    def test_macos_titlebar_controller_crops_screencap_offsets_clicks_and_maps_keys(self) -> None:
        import subprocess

        script = r"""
import pathlib, sys
import numpy as np

root = pathlib.Path(sys.argv[1])
sys.path.insert(0, str(root))
sys.path.insert(0, str(root / "agent"))

import platform_macos as pm
pm.ensure_local_framework_mode()

class _Job:
    def __init__(self, ok=True, val=None):
        self.succeeded = ok
        self._val = val
    def wait(self): return self
    def get(self): return self._val

class _Inner:
    def __init__(self):
        self.raw_size_enabled = False
        self.connected = True
        self.events = []
        self.cached_image = None
    def set_screenshot_use_raw_size(self, enable):
        self.raw_size_enabled = bool(enable)
    def post_connection(self):
        self.events.append(("connect",))
        return _Job(True)
    def post_screencap(self):
        img = np.zeros((1112, 1920, 3), dtype=np.uint8)
        img[:32, :, :] = 255
        img[32:, :, :] = (200, 100, 50)
        self.cached_image = img
        self.events.append(("screencap",))
        return _Job(True, img)
    def post_click(self, x, y, contact=0, pressure=1):
        self.events.append(("click", x, y, contact, pressure))
        return _Job(True)
    def post_swipe(self, x1, y1, x2, y2, dur, contact=0, pressure=1):
        self.events.append(("swipe", x1, y1, x2, y2, dur))
        return _Job(True)
    def post_touch_down(self, x, y, contact=0, pressure=1):
        self.events.append(("touch_down", x, y, contact, pressure))
        return _Job(True)
    def post_touch_move(self, x, y, contact=0, pressure=1):
        self.events.append(("touch_move", x, y, contact, pressure))
        return _Job(True)
    def post_touch_up(self, contact=0):
        self.events.append(("touch_up", contact))
        return _Job(True)
    def post_click_key(self, key):
        self.events.append(("click_key", key))
        return _Job(True)
    def post_key_down(self, key):
        self.events.append(("key_down", key))
        return _Job(True)
    def post_key_up(self, key):
        self.events.append(("key_up", key))
        return _Job(True)
    def post_input_text(self, text):
        self.events.append(("input_text", text))
        return _Job(True)

inner = _Inner()
ctrl = pm.create_macos_controller(
    4242,
    class_name="com.lo7ted.macgacha.game.petit-planet-cn",
    window_name="星布谷地",
    inner_controller=inner,
)
assert inner.raw_size_enabled
assert ctrl.post_connection().wait().succeeded
assert ctrl.titlebar_h == 32
assert ctrl.last_raw_size == (1920, 1112)

info = ctrl.info
assert info["type"] == "custom"
assert info["platform"] == "darwin"
assert info["window_id"] == 4242
assert info["titlebar_h"] == 32
assert info["vk_translated"] is True

assert ctrl.post_screencap().wait().succeeded
frame = ctrl.cached_image
assert frame.shape == (720, 1280, 3), frame.shape
assert tuple(int(v) for v in frame[0, 0]) == (200, 100, 50)

inner.events.clear()
assert ctrl.post_click(640, 360).wait().succeeded
assert ctrl.post_touch_down(640, 360, 0).wait().succeeded
assert ctrl.post_touch_move(100, 100, 0).wait().succeeded
assert ctrl.post_touch_up(0).wait().succeeded
assert ctrl.post_swipe(100, 200, 300, 400, 200).wait().succeeded
assert ctrl.post_click_key(27).wait().succeeded
assert ctrl.post_key_down(ord("W")).wait().succeeded
assert ctrl.post_key_up(18).wait().succeeded

expected = [
    ("click", 960, 572, 0, 1),
    ("touch_down", 960, 572, 0, 1),
    ("touch_move", 150, 182, 0, 1),
    ("touch_up", 0),
    ("swipe", 150, 332, 450, 632, 200),
    ("click_key", 53),
    ("key_down", 13),
    ("key_up", 58),
]
assert inner.events == expected, f"got {inner.events!r} != {expected!r}"
print("TITLEBAR_CTRL_OK")
"""
        res = subprocess.run(
            [sys.executable, "-c", script, str(ROOT)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(res.returncode, 0, f"stdout:\n{res.stdout}\nstderr:\n{res.stderr}")
        self.assertIn("TITLEBAR_CTRL_OK", res.stdout)


class TestKeyMappingAndCarbonIME(unittest.TestCase):
    def test_vk_and_key_name_to_cgkeycode_mapping(self) -> None:
        expected = {
            27: 53,         # Esc
            ord("W"): 13,
            ord("A"): 0,
            ord("S"): 1,
            ord("D"): 2,
            ord("E"): 14,
            ord("F"): 3,
            ord("R"): 15,
            ord("Q"): 12,
            ord("C"): 8,
            ord("L"): 37,
            ord("K"): 40,
            ord("M"): 46,
            ord("Z"): 6,
            32: 49,         # Space
            9: 48,          # Tab
            13: 36,         # Return
            18: 58,         # Option/Alt
            17: 59,         # Control
            16: 56,         # Shift
            113: 120,       # F2
            116: 96,        # F5
        }
        for vk, cg in expected.items():
            self.assertEqual(pm.vk_to_cgkeycode(vk), cg, f"VK {vk} mismatch")

        self.assertEqual(pm.key_name_to_cgkeycode("Esc"), 53)
        self.assertEqual(pm.key_name_to_cgkeycode("Option"), 58)
        self.assertEqual(pm.key_name_to_cgkeycode("Space"), 49)
        self.assertEqual(pm.key_name_to_cgkeycode("F2"), 120)

        # Every keyboard action in game_keys.DEFAULTS must map cleanly.
        import game_keys

        for action_name, (key_name, _) in game_keys.DEFAULTS.items():
            binding = game_keys.parse_key(key_name)
            if binding.kind == "key":
                cg = pm.vk_to_cgkeycode(binding.code)
                self.assertIsInstance(cg, int, f"{action_name} ({key_name}) failed mapping")

        with self.assertRaises(ValueError):
            pm.vk_to_cgkeycode(9999)
        with self.assertRaises(ValueError):
            pm.vk_to_cgkeycode(True)

    def test_abc_input_source_guard_switches_and_restores_on_normal_and_error_exit(self) -> None:
        wetype = "com.tencent.inputmethod.wetype.pinyin"
        fake_tis = _FakeCarbonTIS(wetype)

        with pm.AbcInputSourceGuard(tis=fake_tis, register_atexit=False) as guard:
            self.assertTrue(guard.switched)
            self.assertEqual(guard.previous_id, wetype)
            self.assertEqual(fake_tis.current_id, pm.ABC_INPUT_SOURCE_ID)
        self.assertEqual(fake_tis.current_id, wetype)
        self.assertEqual(fake_tis.history, [pm.ABC_INPUT_SOURCE_ID, wetype])

        # Idempotent restore after exit must not switch again.
        guard.restore()
        self.assertEqual(fake_tis.history, [pm.ABC_INPUT_SOURCE_ID, wetype])

        # Exception inside context still restores previous IME.
        fake_tis2 = _FakeCarbonTIS(wetype)
        with self.assertRaises(RuntimeError):
            with pm.AbcInputSourceGuard(tis=fake_tis2, register_atexit=False):
                self.assertEqual(fake_tis2.current_id, pm.ABC_INPUT_SOURCE_ID)
                raise RuntimeError("boom")
        self.assertEqual(fake_tis2.current_id, wetype)

        # Already on ABC -> no-op.
        fake_tis3 = _FakeCarbonTIS(pm.ABC_INPUT_SOURCE_ID)
        with pm.AbcInputSourceGuard(tis=fake_tis3, register_atexit=False) as g3:
            self.assertFalse(g3.switched)
        self.assertEqual(fake_tis3.history, [])


class TestQuartzRelativeCameraAndForegroundInput(unittest.TestCase):
    def test_split_camera_deltas_exact_sum_and_env_scaling(self) -> None:
        steps = pm.split_camera_deltas(190, -55, yaw_scale=1.0, pitch_scale=1.0, max_step=40)
        self.assertEqual(sum(sx for sx, _ in steps), 190)
        self.assertEqual(sum(sy for _, sy in steps), -55)
        self.assertTrue(all(abs(sx) <= 40 and abs(sy) <= 40 for sx, sy in steps))

        with mock.patch.dict(
            os.environ,
            {pm.ENV_YAW_SCALE: "1.25", pm.ENV_PITCH_SCALE: "0.8"},
        ):
            ys, ps = pm.get_camera_scales()
            self.assertAlmostEqual(ys, 1.25)
            self.assertAlmostEqual(ps, 0.8)
            scaled = pm.split_camera_deltas(200, 100, yaw_scale=ys, pitch_scale=ps, max_step=40)
            self.assertEqual(sum(sx for sx, _ in scaled), 250)
            self.assertEqual(sum(sy for _, sy in scaled), 80)

        with mock.patch.dict(os.environ, {pm.ENV_YAW_SCALE: "not_a_num", pm.ENV_PITCH_SCALE: "-5"}):
            self.assertEqual(pm.get_camera_scales(), (1.0, 1.0))

    def test_relative_camera_routes_to_quartz_centered_deltas_on_darwin(self) -> None:
        from navigation.controller import relative_camera

        fake_q = _FakeQuartz(
            {
                777: {
                    "kCGWindowOwnerName": "wine64-preloader",
                    "kCGWindowName": "星布谷地",
                    "kCGWindowOwnerPID": 9999,
                    "kCGWindowBounds": {"X": 100, "Y": 40, "Width": 1920, "Height": 1112},
                    "kCGWindowIsOnscreen": True,
                }
            }
        )
        fake_ak = SimpleNamespace(
            NSWorkspace=SimpleNamespace(
                sharedWorkspace=lambda: SimpleNamespace(
                    frontmostApplication=lambda: SimpleNamespace(processIdentifier=lambda: 9999)
                )
            )
        )
        ctrl = SimpleNamespace(info={"type": "custom", "platform": "darwin", "window_id": 777})

        with (
            mock.patch.object(sys, "platform", "darwin"),
            mock.patch.object(pm, "_import_quartz", return_value=fake_q),
            mock.patch.object(pm, "_import_appkit", return_value=fake_ak),
            mock.patch.object(pm.wall_time, "sleep", lambda _s: None),
            mock.patch.dict(os.environ, {pm.ENV_YAW_SCALE: "1.5", pm.ENV_PITCH_SCALE: "1.0"}),
        ):
            ok = relative_camera(ctrl, 80, -20)
            self.assertTrue(ok)

        # Window (100, 40, 1920x1112) -> content (100, 72, 1920x1080) -> center (1060.0, 612.0).
        self.assertGreaterEqual(len(fake_q.posted), 3)
        for ev in fake_q.posted:
            self.assertEqual(ev["tap"], fake_q.kCGHIDEventTap)
            self.assertEqual(ev["type"], fake_q.kCGEventMouseMoved)
            self.assertEqual(ev["pos"], (1060.0, 612.0))
        self.assertEqual(sum(ev["fields"][fake_q.kCGMouseEventDeltaX] for ev in fake_q.posted), 120)
        self.assertEqual(sum(ev["fields"][fake_q.kCGMouseEventDeltaY] for ev in fake_q.posted), -20)

    def test_foreground_input_and_scroll_controller_on_darwin(self) -> None:
        from navigation.controller import ForegroundInput, scroll_controller
        from task_control import ForegroundSession

        fake_q = _FakeQuartz(
            {
                888: {
                    "kCGWindowOwnerName": "wine64-preloader",
                    "kCGWindowName": "星布谷地",
                    "kCGWindowOwnerPID": 4321,
                    "kCGWindowBounds": {"X": 0, "Y": 0, "Width": 1920, "Height": 1112},
                    "kCGWindowIsOnscreen": True,
                }
            }
        )
        fake_ak = SimpleNamespace(
            NSWorkspace=SimpleNamespace(
                sharedWorkspace=lambda: SimpleNamespace(
                    frontmostApplication=lambda: SimpleNamespace(processIdentifier=lambda: 4321)
                )
            )
        )
        key_events: list[tuple] = []
        ctrl = SimpleNamespace(
            info={"type": "custom", "platform": "darwin", "window_id": 888, "titlebar_h": 32, "vk_translated": True},
            post_key_down=lambda k: key_events.append(("down", k)) or _FakeJob(True),
            post_key_up=lambda k: key_events.append(("up", k)) or _FakeJob(True),
            post_touch_move=lambda x, y: _FakeJob(True),
            post_scroll=lambda dx, dy: _FakeJob(False),  # simulate CustomController unsupported scroll
        )

        with (
            mock.patch.object(sys, "platform", "darwin"),
            mock.patch.object(pm, "_import_quartz", return_value=fake_q),
            mock.patch.object(pm, "_import_appkit", return_value=fake_ak),
            mock.patch.object(ctypes, "WinDLL", side_effect=AssertionError("WinDLL called"), create=True),
        ):
            fi = ForegroundInput(ctrl, lambda: False)
            self.assertIsInstance(fi, ForegroundInput)
            self.assertIsInstance(fi, pm.MacOSForegroundInput)
            self.assertTrue(fi.capture_requires_foreground)
            self.assertTrue(fi.window_alive())
            self.assertTrue(fi.foreground())
            self.assertFalse(fi.minimized())
            self.assertFalse(fi.supports_background_window_messages)
            import task_control
            self.assertTrue(task_control._adapter_window_alive(fi))

            fi.key_down("forward")
            fi.key_up("forward")
            self.assertEqual(key_events, [("down", ord("W")), ("up", ord("W"))])

            # Scene mouse_down/up posts Quartz events without warping cursor.
            fi.mouse_down(0)
            fi.mouse_up(0)
            self.assertEqual(fake_q.posted[0]["type"], fake_q.kCGEventLeftMouseDown)
            self.assertEqual(fake_q.posted[1]["type"], fake_q.kCGEventLeftMouseUp)

            # scroll_controller falls back to Quartz scroll_wheel on darwin.
            fake_q.posted.clear()
            self.assertTrue(scroll_controller(ctrl, 640, 360, 0, -120, steps=2, sleep_fn=lambda _s: None))
            self.assertEqual(len(fake_q.posted), 2)
            self.assertEqual(fake_q.posted[0]["kind"], "scroll")
            self.assertLess(fake_q.posted[0]["wheel1"], 0)


class TestMouseGuardClipboardLifecycleAndOrt(unittest.TestCase):
    def test_mouse_guard_noop_on_darwin(self) -> None:
        import mouse_guard as mg

        with (
            mock.patch.object(sys, "platform", "darwin"),
            mock.patch.object(ctypes, "WinDLL", side_effect=AssertionError("WinDLL called"), create=True),
        ):
            self.assertTrue(mg.yield_for_user_mouse())
            self.assertTrue(mg.yield_for_user_idle())
            self.assertFalse(mg.yield_for_user_mouse(stopped=lambda: True))
            with mg.guarded_borrowed_cursor(100, 200) as lease:
                self.assertTrue(bool(lease))
                self.assertFalse(lease.intercepted)
            with mg.guarded_borrowed_cursor(100, 200, clickable_check=lambda _x, _y: False) as lease_bad:
                self.assertFalse(bool(lease_bad))

    def test_claim_tasks_clipboard_uses_pbcopy_and_pbpaste_on_darwin(self) -> None:
        from action import claim_tasks as ct

        calls: list[tuple] = []

        def _fake_run(cmd, **kwargs):
            calls.append((cmd, kwargs.get("input")))
            if cmd == ["pbcopy"]:
                return SimpleNamespace(returncode=0, stdout=b"")
            if cmd == ["pbpaste"]:
                return SimpleNamespace(returncode=0, stdout="星布谷地CODE123".encode("utf-8"))
            raise AssertionError(f"unexpected cmd {cmd}")

        with (
            mock.patch.object(sys, "platform", "darwin"),
            mock.patch.object(pm.subprocess, "run", side_effect=_fake_run),
        ):
            self.assertTrue(ct._set_clipboard_text("CODE123"))
            self.assertEqual(ct._get_clipboard_text(), "星布谷地CODE123")

        self.assertEqual(calls[0], (["pbcopy"], b"CODE123"))
        self.assertEqual(calls[1][0], ["pbpaste"])

    def test_start_game_and_close_game_on_darwin(self) -> None:
        import start_game as sg_boot
        from action import close_game as cg_mod
        from action import start_game as sg_act

        fake_win = pm.MacWindowInfo(
            window_id=5555,
            class_name="com.lo7ted.macgacha.game.petit-planet-cn",
            window_name="星布谷地",
            owner_pid=88888,
            x=0,
            y=0,
            width=1920,
            height=1112,
            is_onscreen=True,
        )
        with (
            mock.patch.object(sys, "platform", "darwin"),
            mock.patch.object(pm, "find_game_window", return_value=fake_win),
            mock.patch.object(pm, "focus_window", return_value=True) as m_focus,
            mock.patch.object(pm, "is_window_alive", return_value=True),
        ):
            self.assertEqual(
                sg_boot.game_window(),
                (5555, "com.lo7ted.macgacha.game.petit-planet-cn"),
            )
            self.assertTrue(sg_boot.focus_window(5555))
            m_focus.assert_called_once_with(5555)

            rt = SimpleNamespace(controller=SimpleNamespace(info={"type": "custom", "platform": "darwin", "window_id": 5555}))
            self.assertTrue(sg_act._is_hwnd_alive(rt))

        with tempfile.TemporaryDirectory() as td:
            app_dir = Path(td) / "MacGacha.app"
            app_dir.mkdir()
            with mock.patch.object(sys, "platform", "darwin"):
                self.assertEqual(sg_boot.resolve_program(str(app_dir)), app_dir.resolve())

        # CloseGameAction on darwin terminates the matching PID cleanly.
        terminated_pids: list[int] = []
        alive_state = {"alive": True}

        def _fake_kill(pid, sig):
            terminated_pids.append((pid, sig))
            alive_state["alive"] = False

        logs: list[str] = []
        rt_close = SimpleNamespace(
            controller=SimpleNamespace(
                info={
                    "type": "custom",
                    "platform": "darwin",
                    "window_id": 5555,
                    "class_name": "com.lo7ted.macgacha.game.petit-planet-cn",
                    "window_name": "星布谷地",
                }
            ),
            stopped=False,
            log=lambda msg, **_kw: logs.append(msg),
        )
        with (
            mock.patch.object(sys, "platform", "darwin"),
            mock.patch.object(cg_mod, "Runtime", return_value=rt_close),
            mock.patch.object(pm, "get_window_info", side_effect=lambda _w, **_k: fake_win if alive_state["alive"] else None),
            mock.patch.object(pm, "_import_appkit", return_value=None),
            mock.patch.object(pm, "_is_pid_alive", side_effect=lambda _p: alive_state["alive"]),
            mock.patch.object(pm.os, "kill", side_effect=_fake_kill),
        ):
            action = cg_mod.CloseGameAction()
            argv = SimpleNamespace(node_name="MaaPetit_CloseGame", custom_action_param="{}")
            self.assertTrue(action.run(SimpleNamespace(), argv))
        self.assertEqual(len(terminated_pids), 1)
        self.assertEqual(terminated_pids[0][0], 88888)
        self.assertTrue(any("已正常关闭" in m for m in logs))

    def test_ort_ctypes_and_coastal_ai_fallback_on_darwin(self) -> None:
        import coastal_ai
        import ort_ctypes

        with tempfile.TemporaryDirectory() as td:
            dylib = Path(td) / "libonnxruntime.1.19.2.dylib"
            dylib.write_bytes(b"")
            with (
                mock.patch.object(sys, "platform", "darwin"),
                mock.patch.dict(os.environ, {"MAAFW_BINARY_PATH": td}, clear=False),
            ):
                os.environ.pop("MAAPETIT_DISABLE_ORT_CTYPES", None)
                self.assertEqual(ort_ctypes.find_onnxruntime_dll(), dylib)

            with (
                mock.patch.object(sys, "platform", "darwin"),
                mock.patch.dict(os.environ, {"MAAPETIT_DISABLE_ORT_CTYPES": "1"}, clear=False),
            ):
                self.assertIsNone(ort_ctypes.find_onnxruntime_dll())

        # With missing dylib on darwin, coastal_ai falls back cleanly to cv2.dnn with zero errors.
        with (
            mock.patch.object(sys, "platform", "darwin"),
            mock.patch.object(pm, "find_onnxruntime_dylib", return_value=None),
            mock.patch.object(ort_ctypes, "_RUNTIME_INIT", False),
            mock.patch.object(ort_ctypes, "_RUNTIME_INSTANCE", None),
        ):
            fish = coastal_ai.FishDetectorAI()
            seg = coastal_ai.CoastalSegmenterAI()
            try:
                self.assertTrue(fish.ready)
                self.assertEqual(fish.backend, "opencv_dnn")
                self.assertTrue(seg.ready)
                self.assertEqual(seg.backend, "opencv_dnn")
            finally:
                fish.close()
                seg.close()


class TestMacOSRunnerCLI(unittest.TestCase):
    def test_discover_tasks_list_and_calibrate_math(self) -> None:
        sys.path.insert(0, str(ROOT / "tools"))
        import macos_runner as runner

        tasks = runner.discover_tasks(ROOT)
        names = {t.name for t in tasks}
        for required in ("start_game", "claim_mail", "claim_events", "fishing_spot", "fishing_coastal", "close_game", "exploration"):
            self.assertIn(required, names)

        self.assertEqual(runner.find_task_spec("claim_mail", tasks).entry, "MaaPetit_ClaimMail")
        self.assertEqual(runner.find_task_spec("MaaPetit_ClaimMail", tasks).name, "claim_mail")
        self.assertIsNone(runner.find_task_spec("nonexistent_task_xyz", tasks))

        buf = io.StringIO()
        with mock.patch.object(sys, "stdout", buf):
            rc = runner.main(["--list-tasks"])
        self.assertEqual(rc, 0)
        self.assertIn("claim_mail", buf.getvalue())

        self.assertAlmostEqual(runner.compute_recommended_scale(180.0, 240.0, 1.0), 0.75)
        self.assertAlmostEqual(runner.compute_recommended_scale(360.0, 180.0, 0.5), 1.0)

    def test_runner_check_end_to_end_with_mock_window_and_real_maafw(self) -> None:
        import subprocess

        script = r"""
import io, pathlib, sys, tempfile
from unittest import mock
import numpy as np

root = pathlib.Path(sys.argv[1])
sys.path.insert(0, str(root))
sys.path.insert(0, str(root / "agent"))
sys.path.insert(0, str(root / "tools"))

import platform_macos as pm
import macos_runner as runner

pm.ensure_local_framework_mode()

class _Job:
    def __init__(self, ok=True, val=None):
        self.succeeded = ok
        self._val = val
    def wait(self): return self
    def get(self): return self._val

class _Inner:
    def __init__(self):
        self.connected = True
        self.cached_image = None
    def set_screenshot_use_raw_size(self, enable): pass
    def post_connection(self): return _Job(True)
    def post_screencap(self):
        img = np.zeros((1112, 1920, 3), dtype=np.uint8)
        img[:32, :, :] = 255
        img[32:, :, :] = (120, 110, 90)
        self.cached_image = img
        return _Job(True, img)

fake_win = pm.MacWindowInfo(
    window_id=9001,
    class_name="com.lo7ted.macgacha.game.petit-planet-cn",
    window_name="星布谷地",
    owner_pid=12345,
    x=0, y=0, width=1920, height=1112,
    is_onscreen=True,
)
real_ctrl = pm.create_macos_controller(
    fake_win.window_id,
    class_name=fake_win.class_name,
    window_name=fake_win.window_name,
    inner_controller=_Inner(),
)
buf = io.StringIO()
with (
    tempfile.TemporaryDirectory() as td,
    mock.patch.object(pm, "find_game_window", return_value=fake_win),
    mock.patch.object(pm, "create_macos_controller", return_value=real_ctrl),
    mock.patch.object(pm, "get_current_input_source_id", return_value=pm.ABC_INPUT_SOURCE_ID),
    mock.patch.object(sys, "stdout", buf),
):
    snap = pathlib.Path(td) / "check.png"
    rc = runner.run_check(save_screenshot=snap, root=root)
    out = buf.getvalue()
    assert rc == 0, f"run_check failed (rc={rc}):\n{out}"
    assert snap.is_file(), "screenshot not saved"
assert "titlebar_h=32px" in out
assert "1280x720" in out
assert "fish_det.onnx" in out
assert "coastal_seg.onnx" in out
assert "21 个自定义动作" in out
print("RUNNER_CHECK_OK")
"""
        res = subprocess.run(
            [sys.executable, "-c", script, str(ROOT)],
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(res.returncode, 0, f"stdout:\n{res.stdout}\nstderr:\n{res.stderr}")
        self.assertIn("RUNNER_CHECK_OK", res.stdout)

    def test_carbon_tis_ctypes_wrapper_and_window_discovery_and_focus(self) -> None:
        # 1. Verify _CarbonTIS ctypes wrapper reads & selects source IDs and releases CF refs.
        released: list[int] = []
        selected: list[int] = []
        source_map = {
            101: b"com.tencent.inputmethod.wetype.pinyin",
            102: b"com.apple.keylayout.ABC",
        }

        class _FakeCF:
            def __init__(self):
                self.CFRelease = mock.Mock(side_effect=lambda p: released.append(int(p)))
                self.CFArrayGetCount = mock.Mock(return_value=2)
                self.CFArrayGetValueAtIndex = mock.Mock(side_effect=lambda _a, i: [101, 102][i])
                self.CFStringGetCString = mock.Mock(side_effect=self._get_cstr)

            def _get_cstr(self, cf_str, buf, _size, _enc):
                val = source_map.get(int(cf_str))
                if val is None:
                    return False
                buf.value = val
                return True

        class _FakeCarbon:
            def __init__(self):
                self.kTISPropertyInputSourceID = ctypes.c_void_p(999)
                self.TISCopyCurrentKeyboardInputSource = mock.Mock(return_value=101)
                self.TISCreateInputSourceList = mock.Mock(return_value=200)
                self.TISGetInputSourceProperty = mock.Mock(side_effect=lambda src, _prop: src)
                self.TISSelectInputSource = mock.Mock(side_effect=lambda src: selected.append(int(src)) or 0)

        tis = pm._CarbonTIS(carbon=_FakeCarbon(), cf=_FakeCF())
        self.assertEqual(tis.get_current_id(), "com.tencent.inputmethod.wetype.pinyin")
        self.assertTrue(tis.select_by_id("com.apple.keylayout.ABC"))
        self.assertEqual(selected, [102])
        # Both current source (101) and source list array (200) were CFReleased.
        self.assertEqual(released, [101, 200])

        # 2. Verify find_game_window prioritizes MacGacha bundle + title and enriches Quartz bounds.
        fake_windows = [
            SimpleNamespace(hwnd=ctypes.c_void_p(111), class_name="com.apple.finder", window_name="Desktop"),
            SimpleNamespace(
                hwnd=ctypes.c_void_p(4242),
                class_name="com.lo7ted.macgacha.game.petit-planet-cn",
                window_name="星布谷地",
            ),
        ]
        fake_toolkit = SimpleNamespace(find_desktop_windows=lambda: fake_windows)
        fake_q = _FakeQuartz(
            {
                4242: {
                    "kCGWindowOwnerName": "wine64-preloader",
                    "kCGWindowName": "星布谷地",
                    "kCGWindowOwnerPID": 7777,
                    "kCGWindowBounds": {"X": 320, "Y": 120, "Width": 1920, "Height": 1112},
                    "kCGWindowIsOnscreen": True,
                }
            }
        )
        found = pm.find_game_window(toolkit_cls=fake_toolkit, quartz=fake_q)
        self.assertIsNotNone(found)
        assert found is not None
        self.assertEqual(found.window_id, 4242)
        self.assertEqual(found.class_name, "com.lo7ted.macgacha.game.petit-planet-cn")
        self.assertEqual(found.owner_pid, 7777)
        self.assertEqual(found.titlebar_h, 32)
        self.assertEqual(found.content_center, (1280.0, 692.0))

        # 3. Verify focus_window activates via NSRunningApplication.
        fg_state = {"pid": 1}

        class _FakeRunningApp:
            def unhide(self):
                pass

            def activateWithOptions_(self, _opts):
                fg_state["pid"] = 7777
                return True

        fake_ak = SimpleNamespace(
            NSApplicationActivateIgnoringOtherApps=2,
            NSRunningApplication=SimpleNamespace(
                runningApplicationWithProcessIdentifier_=lambda pid: _FakeRunningApp() if pid == 7777 else None
            ),
            NSWorkspace=SimpleNamespace(
                sharedWorkspace=lambda: SimpleNamespace(
                    frontmostApplication=lambda: SimpleNamespace(processIdentifier=lambda: fg_state["pid"])
                )
            ),
        )
        self.assertTrue(pm.focus_window(4242, timeout=0.5, quartz=fake_q, appkit=fake_ak))
        self.assertTrue(pm.is_window_foreground(4242, quartz=fake_q, appkit=fake_ak))

    def test_runner_task_executes_real_custom_action_with_abc_ime_guard(self) -> None:
        import subprocess

        script = r"""
import io, pathlib, sys
from unittest import mock
import numpy as np

root = pathlib.Path(sys.argv[1])
sys.path.insert(0, str(root))
sys.path.insert(0, str(root / "agent"))
sys.path.insert(0, str(root / "tools"))

import platform_macos as pm
import macos_runner as runner

pm.ensure_local_framework_mode()

class _Job:
    def __init__(self, ok=True, val=None):
        self.succeeded = ok
        self._val = val
    def wait(self): return self
    def get(self): return self._val

class _Inner:
    def __init__(self):
        self.connected = True
        self.cached_image = None
    def set_screenshot_use_raw_size(self, enable): pass
    def post_connection(self): return _Job(True)
    def post_screencap(self):
        img = np.zeros((1112, 1920, 3), dtype=np.uint8)
        img[:32, :, :] = 255
        img[32:, :, :] = (80, 90, 100)
        self.cached_image = img
        return _Job(True, img)

ime_state = {"cur": "com.tencent.inputmethod.wetype.pinyin", "history": []}

def _get_ime(*, tis=None):
    return ime_state["cur"]

def _set_ime(sid, *, tis=None):
    ime_state["cur"] = sid
    ime_state["history"].append(sid)
    return True

fake_win = pm.MacWindowInfo(
    window_id=9002,
    class_name="com.lo7ted.macgacha.game.petit-planet-cn",
    window_name="星布谷地",
    owner_pid=54321,
    x=0, y=0, width=1920, height=1112,
    is_onscreen=True,
)
real_ctrl = pm.create_macos_controller(
    fake_win.window_id,
    class_name=fake_win.class_name,
    window_name=fake_win.window_name,
    inner_controller=_Inner(),
)
fake_tasks = [
    runner.TaskSpec(name="smoke_msg", entry="MaaPetit_Daily_Message", label="烟雾测试消息", group="developer")
]
buf = io.StringIO()
with (
    mock.patch.object(runner, "discover_tasks", return_value=fake_tasks),
    mock.patch.object(pm, "find_game_window", return_value=fake_win),
    mock.patch.object(pm, "focus_window", return_value=True),
    mock.patch.object(pm, "create_macos_controller", return_value=real_ctrl),
    mock.patch.object(pm, "get_current_input_source_id", side_effect=_get_ime),
    mock.patch.object(pm, "select_input_source", side_effect=_set_ime),
    mock.patch.object(sys, "stdout", buf),
):
    rc = runner.run_task("smoke_msg", root=root)
    assert rc == 0, f"run_task failed (rc={rc}):\n{buf.getvalue()}"

assert ime_state["history"] == [pm.ABC_INPUT_SOURCE_ID, "com.tencent.inputmethod.wetype.pinyin"], ime_state
assert ime_state["cur"] == "com.tencent.inputmethod.wetype.pinyin"
print("RUNNER_TASK_OK")
"""
        res = subprocess.run(
            [sys.executable, "-c", script, str(ROOT)],
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(res.returncode, 0, f"stdout:\n{res.stdout}\nstderr:\n{res.stderr}")
        self.assertIn("RUNNER_TASK_OK", res.stdout)


class TestStage2BAppBundleAndDataIsolation(unittest.TestCase):
    def test_data_root_respects_maapetit_data_dir_override(self) -> None:
        from file_io import data_root

        with tempfile.TemporaryDirectory() as td:
            with mock.patch.dict(os.environ, {"MAAPETIT_DATA_DIR": td}, clear=False):
                self.assertEqual(data_root(ROOT).resolve(), Path(td).resolve())
            with mock.patch.dict(os.environ, {"MAAPETIT_DATA_DIR": "   "}, clear=False):
                self.assertEqual(data_root(ROOT), ROOT.resolve())

    def test_agent_server_abc_guard_switches_restores_and_skips_exploration(self) -> None:
        history: list[str] = []
        state = {"cur": "com.tencent.inputmethod.wetype.pinyin"}

        def _get_ime(*, tis=None):
            return state["cur"]

        def _set_ime(sid, *, tis=None):
            state["cur"] = sid
            history.append(sid)
            return True

        with (
            mock.patch.object(sys, "platform", "darwin"),
            mock.patch.object(pm, "get_current_input_source_id", side_effect=_get_ime),
            mock.patch.object(pm, "select_input_source", side_effect=_set_ime),
            mock.patch.dict(
                os.environ,
                {"MAAPETIT_AGENT_INSTANCE_ID": "default", "MAAPETIT_DISABLE_ABC_GUARD": ""},
                clear=False,
            ),
        ):
            self.assertFalse(pm.is_abc_guard_active())
            with pm.agent_server_abc_guard() as guard:
                self.assertIsInstance(guard, pm.AbcInputSourceGuard)
                self.assertTrue(pm.is_abc_guard_active())
                self.assertEqual(state["cur"], pm.ABC_INPUT_SOURCE_ID)
            self.assertFalse(pm.is_abc_guard_active())
            self.assertEqual(state["cur"], "com.tencent.inputmethod.wetype.pinyin")
            self.assertEqual(
                history,
                [pm.ABC_INPUT_SOURCE_ID, "com.tencent.inputmethod.wetype.pinyin"],
            )

            # Exception path still restores original IME
            history.clear()
            with self.assertRaises(RuntimeError):
                with pm.agent_server_abc_guard():
                    self.assertEqual(state["cur"], pm.ABC_INPUT_SOURCE_ID)
                    raise RuntimeError("boom")
            self.assertFalse(pm.is_abc_guard_active())
            self.assertEqual(state["cur"], "com.tencent.inputmethod.wetype.pinyin")
            self.assertEqual(
                history,
                [pm.ABC_INPUT_SOURCE_ID, "com.tencent.inputmethod.wetype.pinyin"],
            )

            # Resident exploration agent skips IME hijacking
            history.clear()
            with mock.patch.dict(
                os.environ,
                {"MAAPETIT_AGENT_INSTANCE_ID": "maapetit-exploration"},
                clear=False,
            ):
                with pm.agent_server_abc_guard() as guard:
                    self.assertIsNone(guard)
                    self.assertFalse(pm.is_abc_guard_active())
            self.assertEqual(history, [])

            # Explicit opt-out env disables guard cleanly
            with mock.patch.dict(
                os.environ,
                {"MAAPETIT_AGENT_INSTANCE_ID": "default", "MAAPETIT_DISABLE_ABC_GUARD": "1"},
                clear=False,
            ):
                with pm.agent_server_abc_guard() as guard:
                    self.assertIsNone(guard)
            self.assertEqual(history, [])

    def test_interface_and_macos_bundle_metadata_valid(self) -> None:
        import json
        import plistlib

        iface = json.loads((ROOT / "interface.json").read_text(encoding="utf-8"))
        self.assertIn("win", iface["agent_OS"])
        self.assertIn("mac", iface["agent_OS"])
        # Preserve petit_windows as controller[0] for upstream compatibility
        self.assertEqual(iface["controller"][0]["name"], "petit_windows")
        mac_ctrls = [c for c in iface["controller"] if c.get("name") == "petit_macos"]
        self.assertEqual(len(mac_ctrls), 1)
        mac_ctrl = mac_ctrls[0]
        self.assertEqual(mac_ctrl["type"], "MacOS")
        self.assertEqual(mac_ctrl["display_short_side"], 720)
        self.assertEqual(mac_ctrl["macos"]["screencap"], "ScreenCaptureKit")
        self.assertEqual(mac_ctrl["macos"]["input"], "GlobalEvent")
        self.assertIn("petit_macos", iface["resource"][0]["controller"])

        for locale_rel in ("resource/i18n/zh_cn.json", "resource/i18n/en_us.json"):
            data = json.loads((ROOT / locale_rel).read_text(encoding="utf-8"))
            self.assertIn("controller.petit_macos.label", data)
            self.assertIn("controller.petit_macos.description", data)

        plist = plistlib.loads((ROOT / "client/src-tauri/Info.plist").read_bytes())
        self.assertTrue(plist.get("NSScreenCaptureUsageDescription"))
        self.assertTrue(plist.get("NSAppleEventsUsageDescription"))
        self.assertTrue(plist.get("NSHighResolutionCapable"))

        macos_conf = json.loads(
            (ROOT / "client/src-tauri/tauri.macos.conf.json").read_text(encoding="utf-8")
        )
        self.assertEqual(macos_conf["bundle"]["targets"], ["app"])
        self.assertEqual(macos_conf["bundle"]["macOS"]["minimumSystemVersion"], "14.0")


if __name__ == "__main__":
    unittest.main()
