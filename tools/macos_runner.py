#!/usr/bin/env python3
"""macOS local runner & read-only diagnostic CLI for MaaPetit (《星布谷地》助手).

Usage examples (on macOS with 《星布谷地》 running in 1920x1080 windowed mode):
    python3 tools/macos_runner.py --list-tasks
    python3 tools/macos_runner.py --check
    python3 tools/macos_runner.py --task claim_mail
    python3 tools/macos_runner.py --task fishing_spot --param '{"max_casts": 5}'
    python3 tools/macos_runner.py --calibrate-yaw --yaw-dx 1440
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path
import signal
import sys
import time
from typing import Any

import cv2
import numpy as np


ROOT = Path(__file__).resolve().parents[1]
AGENT_DIR = ROOT / "agent"
for _p in (str(ROOT), str(AGENT_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)


@dataclass(frozen=True)
class TaskSpec:
    name: str
    entry: str
    label: str
    group: str
    developer_only: bool = False
    is_pretask: bool = False
    pipeline_override: dict[str, Any] | None = None


_AGENT_MODULES: tuple[str, ...] = (
    "action.bazaar_bridge_fishing",
    "action.claim_tasks",
    "action.close_game",
    "action.coastal_fishing",
    "action.cooking",
    "action.daily_config",
    "action.daily_tasks",
    "action.exploration",
    "action.fishing",
    "action.game_key",
    "action.start_game",
    "recognition.ui_template",
)


def _resolve_i18n(text: str, i18n: dict[str, str]) -> str:
    if isinstance(text, str) and text.startswith("$"):
        return str(i18n.get(text[1:], text))
    return str(text or "")


def discover_tasks(root: Path = ROOT) -> list[TaskSpec]:
    """Load all runnable MaaPetit tasks from ``interface.json`` and imported ``tasks/*.json``."""
    iface_path = root / "interface.json"
    i18n_path = root / "resource" / "i18n" / "zh_cn.json"
    iface = json.loads(iface_path.read_text(encoding="utf-8-sig"))
    i18n = json.loads(i18n_path.read_text(encoding="utf-8-sig")) if i18n_path.is_file() else {}

    tasks: list[TaskSpec] = []
    seen_names: set[str] = set()

    def _append_task(raw: dict[str, Any], *, is_pretask: bool = False) -> None:
        name = str(raw.get("name") or "").strip()
        entry = str(raw.get("entry") or "").strip()
        if not name or not entry or name in seen_names:
            return
        seen_names.add(name)
        groups = raw.get("group") or []
        group = str(groups[0]) if isinstance(groups, list) and groups else str(groups or "")
        tasks.append(
            TaskSpec(
                name=name,
                entry=entry,
                label=_resolve_i18n(str(raw.get("label") or name), i18n),
                group=group,
                developer_only=bool(raw.get("developer_only", False)),
                is_pretask=is_pretask,
                pipeline_override=raw.get("pipeline_override") if isinstance(raw.get("pipeline_override"), dict) else None,
            )
        )

    for rel in iface.get("import", []):
        path = root / rel
        if not path.is_file():
            continue
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        for pre in data.get("pretask", []):
            if isinstance(pre, dict):
                _append_task(pre, is_pretask=True)
        for item in data.get("task", []):
            if isinstance(item, dict):
                _append_task(item, is_pretask=False)

    # Also expose resident exploration assist if present in pipeline.
    if "exploration" not in seen_names and (root / "resource" / "pipeline" / "exploration.json").is_file():
        tasks.append(
            TaskSpec(
                name="exploration",
                entry="MaaPetit_Exploration",
                label="常驻探索辅助（自动对话/拾取/钓鱼等）",
                group="periodic",
                developer_only=False,
            )
        )
    return tasks


def find_task_spec(query: str, tasks: list[TaskSpec]) -> TaskSpec | None:
    """Match a task by exact ``name``, pipeline ``entry``, or case-insensitive match."""
    q = str(query or "").strip()
    if not q:
        return None
    for spec in tasks:
        if spec.name == q or spec.entry == q:
            return spec
    ql = q.lower()
    for spec in tasks:
        if spec.name.lower() == ql or spec.entry.lower() == ql:
            return spec
    return None


def register_all_agent_handlers(resource) -> dict[str, Any]:
    """Mount all real MaaPetit custom actions and recognitions onto ``resource``."""
    import importlib
    from maa.library import Library

    # Lock Library._api_properties_initialized=True in direct framework mode before
    # registration.py imports maa.agent (whose __init__ calls Library.open(agent_server=True)).
    Library.version()
    from registration import _ACTION_TYPES, _RECOGNITION_TYPES, local_registration

    with local_registration(resource) as handlers:
        for mod_name in _AGENT_MODULES:
            importlib.import_module(mod_name)
    return {
        "handlers": handlers,
        "action_count": len(_ACTION_TYPES),
        "recognition_count": len(_RECOGNITION_TYPES),
    }


def _build_console_sink():
    from maa.context import ContextEventSink
    from maa.event_sink import NotificationType

    class _ConsoleEventSink(ContextEventSink):
        def on_node_action(self, context, noti_type, detail):
            del context
            if noti_type != NotificationType.Starting:
                return
            focus = detail.focus
            if isinstance(focus, dict):
                msg = focus.get("Node.Action.Starting")
                if msg:
                    print(f"[MaaPetit] {msg}", flush=True)

    return _ConsoleEventSink()


def _detect_screen_summary(tasker, frame: np.ndarray) -> tuple[str, list[str]]:
    """Run read-only OCR & template checks on a normalized 1280x720 frame."""
    from daily.runtime import _extract_ocr_hits
    from maa.pipeline import JOCR

    texts: list[str] = []
    try:
        job = tasker.post_recognition("OCR", JOCR(roi=(0, 0, 1280, 720), expected=[".*"]), frame)
        detail = job.wait().get()
        if detail and detail.nodes:
            reco = detail.nodes[-1].recognition
            hits = _extract_ocr_hits(reco)
            texts = [h.text for h in hits if h.text]
    except Exception:
        texts = []

    joined = " ".join(texts)

    # Check tool_tab template on main HUD (same calibrated ROI as claim_tasks._is_main_hud).
    tool_tpl_hit = False
    tpl_path = ROOT / "resource" / "image" / "fishing" / "tool_tab.png"
    if tpl_path.is_file() and frame.shape[:2] == (720, 1280):
        tpl = cv2.imdecode(np.fromfile(str(tpl_path), dtype=np.uint8), cv2.IMREAD_COLOR)
        if tpl is not None and tpl.ndim == 3:
            crop = frame[570:630, 1175:1265]
            if crop.shape[0] >= tpl.shape[0] and crop.shape[1] >= tpl.shape[1]:
                res = cv2.matchTemplate(crop, tpl, cv2.TM_CCOEFF_NORMED)
                _, max_val, _, _ = cv2.minMaxLoc(res)
                tool_tpl_hit = float(max_val) >= 0.75

    main_kws = ("活动中心", "星海唤舟", "星湾", "络米足迹", "背包", "街市导览", "显示鼠标")
    phone_kws = ("奇物商城", "万象收藏", "星订单", "小栖地")
    title_kws = ("开始游戏", "进入游戏", "点击进入")

    if tool_tpl_hit or any(kw in joined for kw in main_kws):
        state = "主界面（3D 可游玩 HUD" + ("，模板 tool_tab 命中" if tool_tpl_hit else "") + "）"
    elif any(kw in joined for kw in phone_kws):
        state = "手机菜单界面"
    elif any(kw in joined for kw in title_kws):
        state = "标题登录界面"
    elif texts:
        state = "其他界面（OCR 已识别到文字，非主界面）"
    else:
        state = "未识别到界面文字（可能处于黑屏/加载中/未获录屏权限）"
    return state, texts


def _check_onnx_models(sample_frame: np.ndarray | None) -> tuple[bool, list[dict[str, Any]]]:
    """Verify ONNX AI models (fish_det, coastal_seg, reticle_cls) load and run cleanly."""
    import coastal_ai

    probe = (
        sample_frame
        if sample_frame is not None and sample_frame.shape[:2] == (720, 1280)
        else np.zeros((720, 1280, 3), dtype=np.uint8)
    )
    results: list[dict[str, Any]] = []
    all_ok = True

    specs = (
        ("fish_det.onnx", coastal_ai.FISH_MODEL_PATH, coastal_ai.FishDetectorAI, "detect"),
        ("coastal_seg.onnx", coastal_ai.COASTAL_SEG_MODEL_PATH, coastal_ai.CoastalSegmenterAI, "segment"),
        ("reticle_cls.onnx", coastal_ai.RETICLE_CLS_MODEL_PATH, coastal_ai.ReticleClassifierAI, "classify"),
    )
    for label, path, cls, method in specs:
        if not path.is_file():
            results.append({"name": label, "ok": False, "backend": "missing", "ms": 0.0, "detail": "模型文件不存在"})
            all_ok = False
            continue
        inst = None
        try:
            t0 = time.perf_counter()
            inst = cls()
            ready = bool(inst.ready)
            backend = str(inst.backend)
            if not ready:
                results.append({"name": label, "ok": False, "backend": backend, "ms": 0.0, "detail": "加载失败"})
                all_ok = False
                continue
            if method == "detect":
                out = inst.detect(probe)
                detail = f"detections={len(out)}"
            elif method == "segment":
                out = inst.segment(probe)
                detail = f"ocean_px={out.ocean_px}, pier_px={out.pier_px}" if out is not None else "empty"
            else:
                out = inst.classify(probe, 640, 360)
                detail = f"label={out.label}" if out is not None else "empty"
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            results.append({"name": label, "ok": True, "backend": backend, "ms": round(elapsed_ms, 1), "detail": detail})
        except Exception as exc:
            results.append({"name": label, "ok": False, "backend": "error", "ms": 0.0, "detail": str(exc)})
            all_ok = False
        finally:
            if inst is not None:
                try:
                    inst.close()
                except Exception:
                    pass
    return all_ok, results


def run_list_tasks(*, show_all: bool = False, root: Path = ROOT) -> int:
    tasks = discover_tasks(root)
    print("MaaPetit 可运行任务列表（--task <名称>）：\n")
    print(f"  {'任务名称':<26s} {'Pipeline 入口':<30s} {'说明'}")
    print(f"  {'-' * 26} {'-' * 30} {'-' * 28}")
    for spec in tasks:
        if spec.developer_only and not show_all:
            continue
        suffix = " [开发]" if spec.developer_only else (" [启动前置]" if spec.is_pretask else "")
        print(f"  {spec.name:<26s} {spec.entry:<30s} {spec.label}{suffix}")
    if not show_all:
        dev_count = sum(1 for t in tasks if t.developer_only)
        if dev_count:
            print(f"\n（已隐藏 {dev_count} 个开发者占位/测试任务，传 --all 可显示全部）")
    return 0


def run_check(
    *,
    save_screenshot: Path | None = None,
    root: Path = ROOT,
) -> int:
    """Read-only diagnostic check: window, 32px crop -> 1280x720, IME, OCR, ONNX, main HUD."""
    from maa.resource import Resource
    from maa.tasker import Tasker

    from game_view import require_game_frame
    import platform_macos as pm

    pm.ensure_local_framework_mode()
    print("=== MaaPetit macOS 只读体检 (--check) ===\n")
    ok_all = True

    # 1. Window discovery
    win = pm.find_game_window()
    if win is None:
        print("[FAIL] 1. 游戏窗口：未找到《星布谷地》窗口（请确认游戏已通过 MacGacha 启动且处于 1920×1080 窗口化模式）。")
        return 1
    print(
        f"[ OK ] 1. 游戏窗口：window_id={win.window_id} | class={win.class_name!r} | "
        f"title={win.window_name!r} | pid={win.owner_pid} | "
        f"bounds=({win.x:.0f}, {win.y:.0f}, {win.width:.0f}x{win.height:.0f}) | "
        f"titlebar_h={win.titlebar_h}px"
    )

    # 2. Controller connection + 32px titlebar crop -> 1280x720 verification
    controller = pm.create_macos_controller(
        win.window_id,
        class_name=win.class_name,
        window_name=win.window_name,
    )
    if not controller.post_connection().wait().succeeded:
        print("[FAIL] 2. 控制器连接：MacOSTitlebarController 连接失败（请检查系统「屏幕录制」与「辅助功能」权限）。")
        return 1

    t0 = time.perf_counter()
    cap_job = controller.post_screencap().wait()
    cap_ms = (time.perf_counter() - t0) * 1000.0
    frame = controller.cached_image if cap_job.succeeded else None
    if frame is None or getattr(frame, "size", 0) == 0:
        print("[FAIL] 2. 截屏校验：ScreenCaptureKit 返回空帧（请检查终端应用的「屏幕录制」权限）。")
        return 1

    fh, fw = int(frame.shape[0]), int(frame.shape[1])
    raw_wh = controller.last_raw_size
    try:
        viewport = require_game_frame(frame)
        normalized = viewport.normalize(frame)
        print(
            f"[ OK ] 2. 截屏对齐：原始={raw_wh} -> 裁切标题栏 {controller.titlebar_h}px -> "
            f"输出={fw}x{fh}（严格 1280x720 对齐，耗时 {cap_ms:.1f}ms）"
        )
    except Exception as exc:
        normalized = frame
        ok_all = False
        print(
            f"[FAIL] 2. 截屏对齐：原始={raw_wh}, titlebar_h={controller.titlebar_h}px, "
            f"输出={fw}x{fh}，校验失败：{exc}"
        )

    if save_screenshot is not None:
        try:
            save_screenshot.parent.mkdir(parents=True, exist_ok=True)
            ok_enc, buf = cv2.imencode(".png", normalized)
            if ok_enc:
                save_screenshot.write_bytes(buf.tobytes())
                print(f"       已保存体检截图：{save_screenshot}（可肉眼确认顶部无白色标题栏残留）")
        except Exception as exc:
            print(f"[WARN] 保存体检截图失败：{exc}")

    # 3. Current IME check (read-only)
    cur_ime = pm.get_current_input_source_id()
    if cur_ime is None:
        print("[WARN] 3. 输入法状态：未能读取当前 macOS 输入法 ID。")
    elif cur_ime in pm.FALLBACK_ASCII_INPUT_SOURCE_IDS:
        print(f"[ OK ] 3. 输入法状态：当前为 {cur_ime}（英文键盘，Wine 按键友好）。")
    else:
        print(
            f"[WARN] 3. 输入法状态：当前为 {cur_ime}（非英文键盘；--check 不修改输入法，"
            f"运行 --task 时会自动切换至 {pm.ABC_INPUT_SOURCE_ID} 并在退出时恢复）。"
        )

    # 4. Resource + custom handlers + OCR + screen recognition
    log_dir = root / "debug" / "macos_runner"
    log_dir.mkdir(parents=True, exist_ok=True)
    Tasker.set_log_dir(str(log_dir))
    Tasker.set_save_on_error(False)

    resource = Resource()
    resource.use_cpu()
    if not resource.post_bundle(root / "resource").wait().succeeded:
        print(f"[FAIL] 4. 资源加载：无法加载 {root / 'resource'}。")
        ok_all = False
    else:
        reg_info = register_all_agent_handlers(resource)
        tasker = Tasker()
        if not tasker.bind(resource, controller):
            print("[FAIL] 4. 会话绑定：Tasker.bind 失败。")
            ok_all = False
        else:
            t_ocr = time.perf_counter()
            screen_state, ocr_texts = _detect_screen_summary(tasker, normalized)
            ocr_ms = (time.perf_counter() - t_ocr) * 1000.0
            preview = " / ".join(ocr_texts[:10]) if ocr_texts else "（无）"
            print(
                f"[ OK ] 4. 资源与 OCR：已挂载 {reg_info['action_count']} 个自定义动作、"
                f"{reg_info['recognition_count']} 个自定义识别器；OCR 耗时 {ocr_ms:.1f}ms"
            )
            print(f"       当前画面判定：{screen_state}")
            print(f"       OCR 文本样例（共 {len(ocr_texts)} 条）：{preview}")

    # 5. ONNX models check
    onnx_ok, onnx_items = _check_onnx_models(normalized)
    badge = "[ OK ]" if onnx_ok else "[FAIL]"
    print(f"{badge} 5. ONNX AI 模型自检：")
    for item in onnx_items:
        sub = "OK" if item["ok"] else "FAIL"
        print(
            f"       - {item['name']:<18s} [{sub}] backend={item['backend']:<11s} "
            f"time={item['ms']:.1f}ms ({item['detail']})"
        )
    if not onnx_ok:
        ok_all = False

    yaw_s, pitch_s = pm.get_camera_scales()
    print(
        f"\n环境参数：{pm.ENV_YAW_SCALE}={yaw_s}, {pm.ENV_PITCH_SCALE}={pitch_s}"
    )
    print("体检结论：" + ("全部核心检查通过，可以运行 --task <任务名>！" if ok_all else "存在失败项，请先按上方提示排查。"))
    return 0 if ok_all else 1


def _deep_merge_override(base: dict[str, Any], extra: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for k, v in extra.items():
        if isinstance(v, dict) and isinstance(merged.get(k), dict):
            merged[k] = _deep_merge_override(merged[k], v)
        else:
            merged[k] = v
    return merged


def run_task(
    task_query: str,
    *,
    param_json: str = "",
    focus_lost_mode: str = "pause",
    root: Path = ROOT,
) -> int:
    """Execute a real MaaPetit task on macOS with automatic ABC IME switch & restore."""
    from maa.resource import Resource
    from maa.tasker import Tasker

    import platform_macos as pm

    pm.ensure_local_framework_mode()
    tasks = discover_tasks(root)
    spec = find_task_spec(task_query, tasks)
    if spec is None:
        print(f"错误：未找到任务 {task_query!r}。请先执行 --list-tasks 查看可用任务名。", file=sys.stderr)
        return 2

    extra_param: dict[str, Any] = {}
    if param_json:
        try:
            parsed = json.loads(param_json)
            if not isinstance(parsed, dict):
                raise ValueError("--param 必须是 JSON 对象")
            extra_param = parsed
        except Exception as exc:
            print(f"错误：解析 --param 失败：{exc}", file=sys.stderr)
            return 2

    # Special case: start_game can launch MacGacha even before the game window exists.
    if spec.name == "start_game" and pm.find_game_window() is None:
        import start_game as sg_bootstrap

        record: dict[str, Any] = {"stage": "launch", "success": False}
        timeout = int(extra_param.get("timeout", 900))
        program = pm.resolve_mac_launcher(str(extra_param.get("path") or ""))
        print(f"[Runner] 正在通过 MacGacha 启动《星布谷地》：{program}", flush=True)
        pm.launch_game_macos(program, timeout, record, save_record=sg_bootstrap.save_record)
        pm.prepare_game_macos(root, timeout, record, save_record=sg_bootstrap.save_record)
        print("[Runner] 《星布谷地》已启动并进入主页。", flush=True)
        return 0

    win = pm.find_game_window()
    if win is None:
        print("错误：未找到运行中的《星布谷地》窗口，请先启动游戏或运行 --task start_game。", file=sys.stderr)
        return 1

    log_dir = root / "debug" / "macos_runner"
    log_dir.mkdir(parents=True, exist_ok=True)
    Tasker.set_log_dir(str(log_dir))
    Tasker.set_save_on_error(False)

    override: dict[str, Any] = {
        "MaaPetit_FocusLost": {"custom_action_param": {"mode": focus_lost_mode}},
        "MaaPetit_DisplayProfile": {"custom_action_param": {"profile": "Windowed16x9"}},
    }
    if spec.pipeline_override:
        override = _deep_merge_override(override, spec.pipeline_override)
    if extra_param:
        override = _deep_merge_override(override, {spec.entry: {"custom_action_param": extra_param}})

    print(
        f"[Runner] 准备执行任务：{spec.name}（{spec.label}，入口={spec.entry}）\n"
        f"[Runner] 目标窗口：window_id={win.window_id}, bounds=({win.x:.0f},{win.y:.0f},{win.width:.0f}x{win.height:.0f}), "
        f"titlebar_h={win.titlebar_h}px",
        flush=True,
    )

    tasker = None
    handlers: dict[str, Any] = {}
    interrupted = False

    with pm.AbcInputSourceGuard() as ime_guard:
        if ime_guard.switched:
            print(
                f"[Runner] 输入法已自动切换：{ime_guard.previous_id} -> {ime_guard.active_id}（退出时自动恢复）",
                flush=True,
            )
        else:
            print(f"[Runner] 当前输入法：{ime_guard.active_id or '未知'}", flush=True)

        prev_sigint = signal.getsignal(signal.SIGINT)
        prev_sigterm = signal.getsignal(signal.SIGTERM)

        def _handle_stop(signum, _frame):
            nonlocal interrupted
            interrupted = True
            print(f"\n[Runner] 收到中断信号 ({signum})，正在安全停止任务并恢复输入法……", flush=True)
            if tasker is not None:
                try:
                    tasker.post_stop()
                except Exception:
                    pass

        signal.signal(signal.SIGINT, _handle_stop)
        signal.signal(signal.SIGTERM, _handle_stop)
        try:
            if not pm.focus_window(win.window_id):
                print("[WARN] 未能确认窗口已置前，继续尝试连接执行……", flush=True)

            resource = Resource()
            resource.use_cpu()
            if not resource.post_bundle(root / "resource").wait().succeeded:
                print(f"错误：无法加载资源目录 {root / 'resource'}。", file=sys.stderr)
                return 1
            reg_info = register_all_agent_handlers(resource)
            handlers = reg_info["handlers"]

            controller = pm.create_macos_controller(
                win.window_id,
                class_name=win.class_name,
                window_name=win.window_name,
            )
            if not controller.post_connection().wait().succeeded:
                print("错误：无法连接 macOS 游戏窗口控制器。", file=sys.stderr)
                return 1

            tasker = Tasker()
            sink = _build_console_sink()
            tasker.add_context_sink(sink)
            if not tasker.bind(resource, controller):
                print("错误：Tasker.bind 失败。", file=sys.stderr)
                return 1

            job = tasker.post_task(spec.entry, override)
            while not job.done:
                time.sleep(0.1)
            detail = job.get()
            succeeded = bool(detail and getattr(getattr(detail, "status", None), "succeeded", False))
            if interrupted:
                print("[Runner] 任务已中断退出。", flush=True)
                return 130
            print(f"[Runner] 任务结束：{'成功' if succeeded else '未成功/失败'}。", flush=True)
            return 0 if succeeded else 1
        finally:
            if tasker is not None:
                try:
                    tasker.post_stop().wait()
                except Exception:
                    pass
            for handler in handlers.values():
                ev = getattr(handler, "callback_finished", None)
                if ev is not None:
                    ev.wait(timeout=3.0)
            signal.signal(signal.SIGINT, prev_sigint)
            signal.signal(signal.SIGTERM, prev_sigterm)
            ime_guard.restore()
            if ime_guard.switched:
                print(f"[Runner] 输入法已恢复为：{ime_guard.previous_id}", flush=True)


def compute_recommended_scale(
    expected_deg: float,
    observed_deg: float,
    current_scale: float = 1.0,
) -> float:
    """Compute recommended ``MAAPETIT_MAC_YAW_SCALE`` from expected vs. observed camera angle."""
    if expected_deg <= 0 or observed_deg <= 0 or current_scale <= 0:
        raise ValueError("角度和当前缩放系数必须为正数。")
    return round(float(current_scale) * (float(expected_deg) / float(observed_deg)), 4)


def run_calibrate_yaw(
    *,
    yaw_dx: int = 1440,
    pitch_dy: int = 0,
    max_step: int = 40,
    step_interval: float = 0.014,
    expected_deg: float = 180.0,
    once: bool = False,
) -> int:
    """Interactive helper to calibrate ``MAAPETIT_MAC_YAW_SCALE`` / ``MAAPETIT_MAC_PITCH_SCALE``."""
    import platform_macos as pm

    win = pm.find_game_window()
    if win is None:
        print("错误：未找到《星布谷地》窗口，请先进入游戏 3D 主界面后再校准。", file=sys.stderr)
        return 1

    yaw_scale, pitch_scale = pm.get_camera_scales()
    cx, cy = win.content_center
    print(
        f"=== MaaPetit macOS 3D 镜头灵敏度校准 (--calibrate-yaw) ===\n"
        f"目标窗口：window_id={win.window_id}, 画面中心=({cx:.1f}, {cy:.1f}), titlebar_h={win.titlebar_h}px\n"
        f"测试参数：dx={yaw_dx}, dy={pitch_dy}, max_step={max_step}, interval={step_interval * 1000:.1f}ms\n"
        f"当前系数：{pm.ENV_YAW_SCALE}={yaw_scale}, {pm.ENV_PITCH_SCALE}={pitch_scale}\n"
        f"说明：MaaPetit Windows 基准下 180° 水平转镜约需 1440~1500 dx（360° 约 2880~3000 dx）。",
        flush=True,
    )

    dummy_ctrl = type(
        "_CalibCtrl",
        (),
        {"info": {"type": "custom", "platform": "darwin", "window_id": win.window_id}},
    )()

    with pm.AbcInputSourceGuard() as ime_guard:
        try:
            while True:
                print("\n2 秒后将置前游戏窗口并执行一次转镜，请记住当前画面正前方的参照物……", flush=True)
                time.sleep(2.0)
                if not pm.focus_window(win.window_id):
                    print("[FAIL] 无法将《星布谷地》窗口置前。", file=sys.stderr)
                    return 1
                time.sleep(0.25)

                t0 = time.perf_counter()
                ok = pm.relative_camera_macos(
                    dummy_ctrl,
                    int(yaw_dx),
                    int(pitch_dy),
                    max_step=int(max_step),
                    step_interval=float(step_interval),
                )
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                steps = pm.split_camera_deltas(
                    int(yaw_dx),
                    int(pitch_dy),
                    yaw_scale=yaw_scale,
                    pitch_scale=pitch_scale,
                    max_step=int(max_step),
                )
                print(
                    f"[{'OK' if ok else 'FAIL'}] 已发送 {len(steps)} 步 Quartz 相对位移（总计 "
                    f"dx={sum(s[0] for s in steps)}, dy={sum(s[1] for s in steps)}，耗时 {elapsed_ms:.1f}ms）。",
                    flush=True,
                )
                if once:
                    return 0 if ok else 1

                ans = input(
                    f"请输入目测实际旋转角度（例如 180 / 240 / 360，直接回车重试，输入 q 退出）[预期 {expected_deg:.0f}°]: "
                ).strip()
                if ans.lower() in ("q", "quit", "exit"):
                    return 0
                if not ans:
                    continue
                try:
                    obs = float(ans)
                    rec = compute_recommended_scale(expected_deg, obs, yaw_scale)
                    print(f"\n建议设置环境变量：\n  export {pm.ENV_YAW_SCALE}={rec}\n", flush=True)
                    apply_now = input("是否立刻用该新系数再测一次？[Y/n]: ").strip().lower()
                    if apply_now in ("", "y", "yes"):
                        os.environ[pm.ENV_YAW_SCALE] = str(rec)
                        yaw_scale = rec
                except ValueError:
                    print("未识别的角度数字，跳过计算。")
        except KeyboardInterrupt:
            print("\n已退出校准。", flush=True)
            return 0
        finally:
            ime_guard.restore()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="macos_runner.py",
        description="MaaPetit macOS 核心引擎本机体检与任务启动器",
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="只读体检：窗口识别、32px 裁切对齐、OCR 与 ONNX 自检")
    mode.add_argument("--list-tasks", action="store_true", help="列出所有可运行任务名称与入口")
    mode.add_argument("--task", metavar="NAME", help="运行指定任务（自动切 ABC 输入法并在退出/Ctrl+C 时恢复）")
    mode.add_argument("--calibrate-yaw", action="store_true", help="3D 视角 360°/180° 灵敏度系数校准工具")

    parser.add_argument("--all", action="store_true", help="配合 --list-tasks 显示全部开发者/占位任务")
    parser.add_argument(
        "--save-screenshot",
        default=str(ROOT / "debug" / "macos_check.png"),
        help="配合 --check 保存 1280x720 裁切体检截图路径（传 '' 禁用）",
    )
    parser.add_argument("--param", default="", help="配合 --task 传入 JSON 对象覆盖 custom_action_param")
    parser.add_argument(
        "--focus-lost",
        choices=("pause", "return"),
        default="pause",
        help="配合 --task 设置游戏离开前台时的行为（默认 pause）",
    )
    parser.add_argument("--yaw-dx", type=int, default=1440, help="配合 --calibrate-yaw 设置测试水平像素（默认 1440）")
    parser.add_argument("--pitch-dy", type=int, default=0, help="配合 --calibrate-yaw 设置测试俯仰像素（默认 0）")
    parser.add_argument("--max-step", type=int, default=40, help="配合 --calibrate-yaw 设置单步最大位移（默认 40）")
    parser.add_argument("--step-interval", type=float, default=0.014, help="配合 --calibrate-yaw 设置步间隔秒数（默认 0.014）")
    parser.add_argument("--expected-deg", type=float, default=180.0, help="配合 --calibrate-yaw 设置目标角度（默认 180°）")
    parser.add_argument("--once", action="store_true", help="配合 --calibrate-yaw 仅执行一次非交互测试")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.list_tasks:
        return run_list_tasks(show_all=bool(args.all))
    if args.check:
        save_path = Path(args.save_screenshot) if str(args.save_screenshot or "").strip() else None
        return run_check(save_screenshot=save_path)
    if args.task:
        return run_task(args.task, param_json=args.param, focus_lost_mode=args.focus_lost)
    if args.calibrate_yaw:
        return run_calibrate_yaw(
            yaw_dx=args.yaw_dx,
            pitch_dy=args.pitch_dy,
            max_step=args.max_step,
            step_interval=args.step_interval,
            expected_deg=args.expected_deg,
            once=bool(args.once),
        )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
