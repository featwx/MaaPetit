"""Split, calibrated standalone daily UI claim tasks for 《星布谷地》(Petit Planet).

Every coordinate, ROI, and template in this module is calibrated from real
1280x720 launch-day 《星布谷地》 screenshots:
- `maapetit.claim_mail`: 手机(Esc) -> 底部栏飞件箱 -> 日常飞件 / 系统飞件 领取全部 (+可选删除已读)
- `maapetit.claim_events`: 手机(Esc) -> 活动中心 -> 树下七日七盏茶签到 + 其他活动安全领奖
- `maapetit.claim_bazaar_daily`: 街市导览 -> 每日交游 -> 领取可领的街乐果冻
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import re
import sys
import time as wall_time

import cv2
import numpy as np
from maa.custom_action import CustomAction

from account_state import load_account_state, save_account_state
from claim_assist import (
    FOOTPRINTS_SCROLL_DURATION_MS,
    FOOTPRINTS_SCROLL_END,
    FOOTPRINTS_SCROLL_END_HOLD_MS,
    FOOTPRINTS_SCROLL_POST_DELAY,
    FOOTPRINTS_SCROLL_PT,
    FOOTPRINTS_SCROLL_START,
    FOOTPRINTS_SCROLL_WHEEL_DELTA,
    FOOTPRINTS_SCROLL_WHEEL_STEPS,
    claim_encyclopedia_category_page,
    claim_encyclopedia_collection_value_page,
)
from client_config import parse_custom_param
from daily.runtime import RESOURCE, Runtime
from registration import agent_action
from task_control import task_time


# Calibrated 1280x720 ROIs & fallback points.
PHONE_APPS_ROI = (90, 140, 410, 440)
PHONE_DOCK_ROI = (100, 570, 390, 90)
PHONE_MAIL_FALLBACK = (368, 615)

CLOSE_X_ROI = (1150, 0, 130, 100)
CLOSE_X_FALLBACK = (1222, 40)

MAIL_TABS_ROI = (20, 55, 470, 75)
MAIL_DAILY_TAB_FALLBACK = (145, 92)
MAIL_SYS_TAB_FALLBACK = (335, 92)
MAIL_CLAIM_ALL_ROI = (210, 620, 240, 80)
MAIL_CLAIM_ALL_FALLBACK = (326, 661)
MAIL_DELETE_READ_ROI = (20, 620, 220, 80)
MAIL_DELETE_READ_FALLBACK = (125, 661)

EVENTS_HEADER_ROI = (30, 15, 240, 85)
EVENTS_PILLS_ROI = (25, 130, 250, 460)
EVENTS_CONTENT_ROI = (280, 100, 980, 600)
EVENTS_CAT_POINTS = ((75, 108), (152, 108))
# 树下七日七盏茶 01..07 card centers (calibrated from 1280x720 launch screenshot).
SEVEN_TEA_CARDS = (
    (826, 488),
    (945, 488),
    (1064, 488),
    (826, 628),
    (945, 628),
    (1064, 628),
    (1182, 558),
)

BAZAAR_HEADER_ROI = (20, 15, 260, 75)
BAZAAR_CAP_ROI = (750, 15, 340, 65)
BAZAAR_CARDS_ROI = (160, 320, 960, 330)
BAZAAR_TAB_DAILY = (145, 215)

FOOTPRINTS_HEADER_ROI = (30, 15, 260, 75)
FOOTPRINTS_HEADER_KEYWORDS = ("足迹手册", "络米足迹", "常驻")
FOOTPRINTS_TOP_TABS_ROI = (25, 10, 425, 68)
FOOTPRINTS_DAILY_TAB_BADGE_ROI = (260, 0, 220, 68)
FOOTPRINTS_DAILY_HINT_ROI = (20, 175, 920, 115)
FOOTPRINTS_DAILY_ANIM_ROI = (40, 180, 1180, 460)
FOOTPRINTS_DAILY_REWARD_ROI = (860, 400, 400, 240)
FOOTPRINTS_HUD_ENTRY_ROI = (900, 0, 380, 100)
FOOTPRINTS_SIDEBAR_ROI = (40, 68, 105, 632)
FOOTPRINTS_CARDS_ROI = (140, 100, 1030, 610)
FOOTPRINTS_JUMP_UP_ROI = (1135, 145, 115, 105)
FOOTPRINTS_JUMP_UP_PT = (1191, 191)
FOOTPRINTS_JUMP_DOWN_ROI = (1135, 590, 115, 115)
FOOTPRINTS_JUMP_DOWN_PT = (1191, 650)

# 万象收藏 calibrated 1280x720 ROIs & safe click centers (always click button center, never the top-right badge!).
ENCYCLOPEDIA_HEADER_ROI = (20, 15, 220, 75)
ENCYCLOPEDIA_MAIN_BADGE_ROI = (10, 80, 1250, 620)
ENCYCLOPEDIA_MAIN_TARGETS: tuple[tuple[str, int, int], ...] = (
    ("植物", 584, 238),
    ("杂物", 1014, 244),
    ("家具", 258, 478),
    ("服饰", 872, 399),
    ("生物", 598, 535),
    ("菜肴", 995, 577),
    ("当前收藏值", 147, 655),
)
ENCYCLOPEDIA_TOP_PILL_ROI = (340, 6, 600, 76)
ENCYCLOPEDIA_MILESTONE_BAR_ROI = (280, 608, 940, 98)
ENCYCLOPEDIA_CAPSULE_ROI = (50, 605, 280, 95)
ENCYCLOPEDIA_CAPSULE_PT = (180, 656)
ENCYCLOPEDIA_GROUP_GIFT_ROI = (1110, 82, 85, 535)
ENCYCLOPEDIA_RETURN_PT = (1222, 40)
ENCYCLOPEDIA_CATEGORY_KEYWORDS = ("生物", "植物", "杂物", "家具", "服饰", "菜肴")

PHONE_SETTINGS_FALLBACK = (163, 615)
SETTINGS_HEADER_ROI = (40, 15, 200, 85)
SETTINGS_TOP_PILL_ROI = (485, 10, 315, 75)
SETTINGS_ACCOUNT_FALLBACK = (751, 44)
REDEEM_GO_ROI = (960, 180, 240, 90)
REDEEM_GO_FALLBACK = (1084, 220)
REDEEM_MODAL_TITLE_ROI = (480, 185, 320, 60)
REDEEM_INLINE_ERR_ROI = (450, 248, 380, 62)
REDEEM_INPUT_PT = (580, 322)
REDEEM_CLEAR_PT = (737, 319)
REDEEM_PASTE_PT = (793, 322)
REDEEM_SUBMIT_ROI = (520, 410, 240, 85)
REDEEM_SUBMIT_FALLBACK = (639, 449)
REDEEM_RESULT_TEXT_ROI = (410, 250, 460, 150)
REDEEM_CONFIRM_ROI = (520, 420, 240, 85)
REDEEM_CONFIRM_FALLBACK = (639, 458)
REDEEM_MODAL_CLOSE_PT = (859, 212)

HUD_PHONE_BTN_PT = (52, 40)
PHONE_APP_KEYWORDS = ("奇物商城", "星海唤舟", "络米足迹", "万象收藏", "星订单", "小栖地")
MAIN_HUD_KEYWORDS = ("星湾", "络米足迹", "背包", "街市导览")
REWARD_POPUP_PROMPT_KEYWORDS = ("点击屏幕继续", "点击空白处继续", "点击任意位置继续", "点击继续")
REWARD_POPUP_TITLE_KEYWORDS = ("获得物品", "恭喜获得")
REWARD_POPUP_PROMPT_ROI = (420, 560, 440, 150)
REWARD_POPUP_TITLE_ROI = (480, 110, 320, 95)
SAFE_CLAIM_KEYWORDS = ("一键领取", "全部领取", "领取全部", "领取奖励", "领奖", "签到", "领取")
FORBIDDEN_BUTTON_KEYWORDS = ("购买", "充值", "前往", "去完成", "解锁", "兑换", "抽取", "祈愿")


def _load_bgr(rel_path: str) -> np.ndarray | None:
    path = RESOURCE / "image" / rel_path
    if not path.is_file():
        return None
    raw = cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_COLOR)
    return np.ascontiguousarray(raw) if raw is not None and raw.ndim == 3 else None


def _match_template_center(
    frame: np.ndarray,
    template: np.ndarray | None,
    roi: tuple[int, int, int, int],
    threshold: float = 0.78,
) -> tuple[int, int] | None:
    if template is None:
        return None
    rx, ry, rw, rh = roi
    crop = frame[ry : ry + rh, rx : rx + rw]
    th, tw = template.shape[:2]
    if crop.shape[0] < th or crop.shape[1] < tw:
        return None
    res = cv2.matchTemplate(crop, template, cv2.TM_CCOEFF_NORMED)
    _, max_val, _, max_loc = cv2.minMaxLoc(res)
    if float(max_val) < threshold:
        return None
    return (rx + int(max_loc[0]) + tw // 2, ry + int(max_loc[1]) + th // 2)


def _is_main_hud(runtime: Runtime, frame: np.ndarray) -> bool:
    tool_tpl = _load_bgr("fishing/tool_tab.png")
    if _match_template_center(frame, tool_tpl, (1175, 570, 90, 60), threshold=0.75) is not None:
        return True
    return runtime.find_text(MAIN_HUD_KEYWORDS, roi=(950, 0, 330, 120), frame=frame) is not None


def _is_phone_open(runtime: Runtime, frame: np.ndarray) -> bool:
    mail_tpl = _load_bgr("ui/phone_mail.png")
    if _match_template_center(frame, mail_tpl, PHONE_DOCK_ROI, threshold=0.78) is not None:
        return True
    gear_tpl = _load_bgr("ui/phone_settings.png")
    if _match_template_center(frame, gear_tpl, PHONE_DOCK_ROI, threshold=0.78) is not None:
        return True
    return runtime.find_text(PHONE_APP_KEYWORDS, roi=PHONE_APPS_ROI, frame=frame, exact=True) is not None


def _has_reward_popup(runtime: Runtime, frame: np.ndarray, *, include_title: bool = True) -> bool:
    """Detect modal reward overlays strictly in their centered prompt/title zones (avoiding card descriptions)."""
    if runtime.find_text(REWARD_POPUP_PROMPT_KEYWORDS, roi=REWARD_POPUP_PROMPT_ROI, frame=frame) is not None:
        return True
    if include_title and runtime.find_text(REWARD_POPUP_TITLE_KEYWORDS, roi=REWARD_POPUP_TITLE_ROI, frame=frame) is not None:
        return True
    return False


def _dismiss_reward_popup(runtime: Runtime, screen_anchor: tuple[str, ...], anchor_roi: tuple[int, int, int, int]) -> bool:
    """Safely dismiss reward overlays until the underlying UI screen anchor is visible again."""
    dismissed = False
    for _ in range(4):
        if runtime.stopped:
            return dismissed
        frame = runtime.capture()
        if _has_reward_popup(runtime, frame, include_title=False):
            runtime.click(640, 675, post_delay=0.55)
            dismissed = True
            continue
        if runtime.find_text(screen_anchor, roi=anchor_roi, frame=frame) is not None:
            return dismissed
        # Underlying header vanished -> likely a reward popup without standard bottom prompt; tap neutral bottom edge.
        runtime.click(640, 675, post_delay=0.55)
        dismissed = True
    return dismissed


def _ensure_phone_open(runtime: Runtime) -> bool:
    """Ensure the in-game Phone menu is open (background: invisible Esc -> idle-yielded brief-focus Esc)."""
    for attempt in range(4):
        if runtime.stopped:
            return False
        frame = runtime.capture()
        if _is_phone_open(runtime, frame):
            return True
        if _is_main_hud(runtime, frame):
            if not runtime._use_background_input():
                runtime.press_key(27, post_delay=0.8)
            elif attempt == 0:
                # Try invisible background Esc first (zero focus / zero cursor borrow).
                runtime.press_key(27, post_delay=0.35)
            else:
                # 3D locked-cursor mode ignores background keys: wait for user keyboard/mouse pause,
                # pulse Esc briefly (~0.3s), and immediately restore the user's foreground window.
                runtime.press_key(27, post_delay=0.8, allow_brief_focus=True)
            continue
        # Some other sub-page is open: close via top-right X or Esc.
        close_tpl = _load_bgr("ui/close_x.png")
        pt = _match_template_center(frame, close_tpl, CLOSE_X_ROI, threshold=0.78)
        if pt is not None:
            runtime.click(pt[0], pt[1], post_delay=0.7)
        else:
            runtime.press_key(27, post_delay=0.7, allow_brief_focus=(attempt >= 1))
    return _is_phone_open(runtime, runtime.capture())


def _return_to_main_hud(runtime: Runtime) -> bool:
    """Close open UI overlays cleanly and return to the main HUD."""
    close_tpl = _load_bgr("ui/close_x.png")
    for _ in range(4):
        if runtime.stopped:
            return False
        frame = runtime.capture()
        if _is_main_hud(runtime, frame):
            return True
        if _is_phone_open(runtime, frame):
            # Phone overlay has a top-left close X at (58, 128) which works even in background.
            if runtime._use_background_input():
                runtime.click(58, 128, post_delay=0.65)
            else:
                runtime.press_key(27, post_delay=0.65)
            continue
        pt = _match_template_center(frame, close_tpl, CLOSE_X_ROI, threshold=0.78)
        if pt is not None:
            runtime.click(pt[0], pt[1], post_delay=0.65)
        else:
            runtime.press_key(27, post_delay=0.65)
    return _is_main_hud(runtime, runtime.capture())


def _finish_phone_subpage(runtime: Runtime) -> bool:
    """Close the active sub-page; in background mode stay on Phone so chained tasks need 0 focus flashes."""
    if not runtime._use_background_input():
        return _return_to_main_hud(runtime)
    close_tpl = _load_bgr("ui/close_x.png")
    for _ in range(4):
        if runtime.stopped:
            return False
        frame = runtime.capture()
        if _is_phone_open(runtime, frame) or _is_main_hud(runtime, frame):
            return True
        pt = _match_template_center(frame, close_tpl, CLOSE_X_ROI, threshold=0.78)
        if pt is not None:
            runtime.click(pt[0], pt[1], post_delay=0.65)
        else:
            runtime.click(CLOSE_X_FALLBACK[0], CLOSE_X_FALLBACK[1], post_delay=0.65)
    frame = runtime.capture()
    return _is_phone_open(runtime, frame) or _is_main_hud(runtime, frame)


def _is_card_claimed(frame: np.ndarray, cx: int, cy: int) -> bool:
    """On 树下七日七盏茶, claimed cards turn olive-gold (darker V), while unclaimed cards are bright cream."""
    patch = frame[max(0, cy - 42) : min(720, cy - 12), max(0, cx - 35) : min(1280, cx + 35)]
    if patch.size == 0:
        return False
    hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)
    # Claimed card has warm olive-gold background (S >= 65, V <= 200)
    olive_ratio = float(np.mean((hsv[:, :, 1] >= 65) & (hsv[:, :, 2] <= 205)))
    return olive_ratio >= 0.45


def _has_red_dot(frame: np.ndarray, roi: tuple[int, int, int, int]) -> bool:
    rx, ry, rw, rh = roi
    patch = frame[ry : ry + rh, rx : rx + rw]
    if patch.size == 0:
        return False
    hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)
    mask1 = cv2.inRange(hsv, np.array([0, 145, 165], dtype=np.uint8), np.array([15, 255, 255], dtype=np.uint8))
    mask2 = cv2.inRange(hsv, np.array([165, 145, 165], dtype=np.uint8), np.array([179, 255, 255], dtype=np.uint8))
    return int(cv2.countNonZero(cv2.bitwise_or(mask1, mask2))) >= 24


@agent_action("maapetit.claim_mail")
class ClaimMailAction(CustomAction):
    """Open 飞件箱 via Phone dock and claim both 日常飞件 and 系统飞件."""

    def run(self, context, argv):
        runtime = Runtime(context, allow_background=True)
        params = parse_custom_param(argv.custom_action_param)
        delete_read = bool(params.get("delete_read_mail", False))
        mail_tpl = _load_bgr("ui/phone_mail.png")

        runtime.log("开始执行【领取飞件箱】……")
        frame = runtime.capture()
        in_mail = runtime.find_text(("飞件箱", "日常飞件", "系统飞件"), roi=(20, 15, 480, 120), frame=frame) is not None

        if not in_mail:
            if not _ensure_phone_open(runtime):
                runtime.log("未能打开手机界面，跳过领取飞件箱。")
                return False
            frame = runtime.capture()
            mail_pt = _match_template_center(frame, mail_tpl, PHONE_DOCK_ROI, threshold=0.74) or PHONE_MAIL_FALLBACK
            runtime.click(mail_pt[0], mail_pt[1], post_delay=0.9)
            if runtime.wait_for_text(("飞件箱", "日常飞件", "系统飞件"), roi=(20, 15, 480, 120), timeout=4.0) is None:
                runtime.log("未检测到飞件箱界面，已安全返回。")
                _finish_phone_subpage(runtime)
                return False

        claimed_tabs: list[str] = []
        for tab_name, tab_fallback in (("日常飞件", MAIL_DAILY_TAB_FALLBACK), ("系统飞件", MAIL_SYS_TAB_FALLBACK)):
            if runtime.stopped:
                return False
            if runtime.click_text(tab_name, roi=MAIL_TABS_ROI, post_delay=0.6) is None:
                runtime.click(tab_fallback[0], tab_fallback[1], post_delay=0.6)

            # Click 领取全部
            if runtime.click_text(("领取全部", "一键领取"), roi=MAIL_CLAIM_ALL_ROI, post_delay=0.8) is None:
                runtime.click(MAIL_CLAIM_ALL_FALLBACK[0], MAIL_CLAIM_ALL_FALLBACK[1], post_delay=0.8)
            _dismiss_reward_popup(runtime, ("飞件箱", "日常飞件", "系统飞件"), (20, 15, 480, 120))
            claimed_tabs.append(tab_name)

            if delete_read:
                if runtime.click_text("删除已读", roi=MAIL_DELETE_READ_ROI, post_delay=0.6) is None:
                    runtime.click(MAIL_DELETE_READ_FALLBACK[0], MAIL_DELETE_READ_FALLBACK[1], post_delay=0.6)
                # Confirm deletion dialog if present
                runtime.click_text(("确认", "确定"), roi=(380, 320, 520, 260), post_delay=0.5)

        _finish_phone_subpage(runtime)
        suffix = "（并清理已读）" if delete_read else ""
        runtime.log(f"【领取飞件箱】完成：已处理 {' / '.join(claimed_tabs)}{suffix}。")
        return True


@agent_action("maapetit.claim_events")
class ClaimEventsAction(CustomAction):
    """Open 活动中心 via Phone and claim 树下七日七盏茶 check-in and safe event rewards."""

    def _claim_safe_buttons(self, runtime: Runtime) -> int:
        claimed = 0
        for _ in range(6):
            if runtime.stopped:
                break
            frame = runtime.capture()
            hits = runtime.ocr(roi=EVENTS_CONTENT_ROI, frame=frame)
            target = None
            for kw in SAFE_CLAIM_KEYWORDS:
                for hit in hits:
                    text = hit.text.strip()
                    if any(bad in text for bad in FORBIDDEN_BUTTON_KEYWORDS):
                        continue
                    if text == kw or (len(text) <= 6 and kw in text):
                        target = hit
                        break
                if target is not None:
                    break
            if target is None:
                break
            runtime.click_box(target.box, post_delay=0.8)
            _dismiss_reward_popup(runtime, ("活动中心",), EVENTS_HEADER_ROI)
            claimed += 1
        return claimed

    def _handle_seven_tea(self, runtime: Runtime) -> int:
        frame = runtime.capture()
        clicked = 0
        for cx, cy in SEVEN_TEA_CARDS:
            if runtime.stopped:
                break
            if _is_card_claimed(frame, cx, cy):
                continue
            runtime.click(cx, cy, post_delay=0.75)
            if _dismiss_reward_popup(runtime, ("活动中心",), EVENTS_HEADER_ROI):
                clicked += 1
                frame = runtime.capture()
                break  # Only 1 daily tea check-in is claimable per day.
            # Stop after trying the first unclaimed card so we don't needlessly poke future locked days.
            break
        return clicked

    def run(self, context, argv):
        runtime = Runtime(context, allow_background=True)
        runtime.log("开始执行【活动中心签到与领奖】……")

        frame = runtime.capture()
        in_events = runtime.find_text("活动中心", roi=EVENTS_HEADER_ROI, frame=frame) is not None
        if not in_events:
            opened_via_shortcut = False
            # In foreground on 3D HUD, use F2 directly; in background (or when Phone is already open),
            # relay straight through the Phone screen so chained tasks need 0 focus flashes.
            if not runtime._use_background_input() and _is_main_hud(runtime, frame):
                runtime.press_key(113, post_delay=1.0)
                opened_via_shortcut = runtime.wait_for_text("活动中心", roi=EVENTS_HEADER_ROI, timeout=2.5) is not None
            if not opened_via_shortcut:
                if not _ensure_phone_open(runtime):
                    runtime.log("未能打开手机界面，跳过活动中心。")
                    return False
                if runtime.click_text("活动中心", roi=PHONE_APPS_ROI, post_delay=1.0) is None:
                    runtime.log("未在手机界面识别到「活动中心」，已安全返回。")
                    _finish_phone_subpage(runtime)
                    return False
                if runtime.wait_for_text("活动中心", roi=EVENTS_HEADER_ROI, timeout=4.5) is None:
                    runtime.log("未能进入活动中心，已安全返回。")
                    _finish_phone_subpage(runtime)
                    return False

        total_claimed = 0
        visited_labels: set[str] = set()

        for cat_idx, (cat_x, cat_y) in enumerate(EVENTS_CAT_POINTS):
            if runtime.stopped:
                return False
            if cat_idx > 0:
                runtime.click(cat_x, cat_y, post_delay=0.65)
            frame = runtime.capture()
            pill_hits = runtime.ocr(roi=EVENTS_PILLS_ROI, frame=frame)
            # Filter out tiny non-pill fragments and deduplicate by vertical row.
            pill_rows: list[tuple[str, tuple[int, int, int, int]]] = []
            for hit in sorted(pill_hits, key=lambda h: h.box[1]):
                txt = hit.text.strip()
                if len(txt) < 2 or txt in visited_labels:
                    continue
                if pill_rows and abs(hit.box[1] - pill_rows[-1][1][1]) < 24:
                    continue
                pill_rows.append((txt, hit.box))

            for label, box in pill_rows:
                if runtime.stopped:
                    return False
                visited_labels.add(label)
                px, py, pw, ph = box
                pill_roi = (max(0, px - 25), max(0, py - 22), min(250, pw + 75), min(70, ph + 36))
                should_visit = (
                    "七日" in label
                    or "七盏茶" in label
                    or "成长礼" in label
                    or "签到" in label
                    or _has_red_dot(frame, pill_roi)
                )
                if not should_visit:
                    continue
                runtime.click_box(box, post_delay=0.75)
                if "七日" in label or "七盏茶" in label:
                    total_claimed += self._handle_seven_tea(runtime)
                total_claimed += self._claim_safe_buttons(runtime)
                frame = runtime.capture()

        _finish_phone_subpage(runtime)
        runtime.log(f"【活动中心签到与领奖】完成：共触发安全领奖/签到 {total_claimed} 次。")
        return True


@agent_action("maapetit.claim_bazaar_daily")
class ClaimBazaarDailyAction(CustomAction):
    """Claim completed 每日交游 rewards inside 星空街市 -> 街市导览."""

    def run(self, context, argv):
        runtime = Runtime(context, allow_background=True)
        runtime.log("开始执行【星空街市 · 每日交游领奖】……")

        frame = runtime.capture()
        in_guide = runtime.find_text(("街市导览", "每日交游"), roi=(20, 15, 420, 260), frame=frame) is not None
        if not in_guide:
            # If a previous task left Phone open for relay, close it in background to reveal 3D HUD.
            if _is_phone_open(runtime, frame):
                _return_to_main_hud(runtime)
                frame = runtime.capture()
            # In 星空街市, 街市导览 is on the top-right HUD ([F5] 街市导览).
            hud_hit = runtime.find_text("街市导览", roi=(1060, 0, 180, 100), frame=frame)
            if hud_hit is None:
                # Not in 星空街市 yet: auto-navigate to 艾莎莎尼 and teleport to 星空街市.
                from navigation.beacon_nav import travel_to_bazaar

                nav_runtime = Runtime(context, allow_background=False)
                if travel_to_bazaar(nav_runtime):
                    frame = runtime.capture()
                    hud_hit = runtime.find_text("街市导览", roi=(1060, 0, 180, 100), frame=frame)
            if hud_hit is not None:
                if runtime._use_background_input():
                    runtime.press_key(116, post_delay=0.35)
                    if runtime.find_text(("街市导览", "每日交游"), roi=(20, 15, 420, 260)) is None:
                        runtime.press_key(116, post_delay=0.85, allow_brief_focus=True)
                else:
                    runtime.press_key(116, post_delay=0.9)  # F5
                if runtime.wait_for_text(("街市导览", "每日交游"), roi=(20, 15, 420, 260), timeout=3.5) is not None:
                    frame = runtime.capture()
                    in_guide = True
        if not in_guide:
            runtime.log("未能进入星空街市或打开「街市导览」界面，已安全返回。")
            return False

        # Ensure first tab (每日交游) is active
        if runtime.find_text("每日交游", roi=(170, 130, 260, 100), frame=frame) is None:
            runtime.click(BAZAAR_TAB_DAILY[0], BAZAAR_TAB_DAILY[1], post_delay=0.6)
            frame = runtime.capture()

        cap_hit = runtime.find_text("上限", roi=BAZAAR_CAP_ROI, frame=frame)
        cap_before = cap_hit.text if cap_hit else ""

        claimed = 0
        for _ in range(8):
            if runtime.stopped:
                return False
            frame = runtime.capture()
            hit = runtime.find_text("领取", roi=BAZAAR_CARDS_ROI, frame=frame, exact=True)
            if hit is None:
                break
            runtime.click_box(hit.box, post_delay=0.8)
            _dismiss_reward_popup(runtime, ("街市导览", "每日交游"), (20, 15, 420, 260))
            claimed += 1

        after_frame = runtime.capture()
        cap_after_hit = runtime.find_text("上限", roi=BAZAAR_CAP_ROI, frame=after_frame)
        cap_info = cap_after_hit.text if cap_after_hit else cap_before

        # Close 街市导览 cleanly
        close_tpl = _load_bgr("ui/close_x.png")
        pt = _match_template_center(after_frame, close_tpl, CLOSE_X_ROI, threshold=0.75)
        if pt is not None:
            runtime.click(pt[0], pt[1], post_delay=0.6)
        else:
            runtime.press_key(27, post_delay=0.6)

        extra = f"（{cap_info}）" if cap_info else ""
        runtime.log(f"【星空街市 · 每日交游领奖】完成：共领取 {claimed} 项奖励{extra}。")
        return True


def _find_gift_badges(frame: np.ndarray, tpl: np.ndarray | None, roi: tuple[int, int, int, int]) -> list[tuple[int, int]]:
    if tpl is None:
        return []
    rx, ry, rw, rh = roi
    crop = frame[ry : ry + rh, rx : rx + rw]
    th, tw = tpl.shape[:2]
    if crop.shape[0] < th or crop.shape[1] < tw:
        return []
    res = cv2.matchTemplate(crop, tpl, cv2.TM_CCOEFF_NORMED)
    ys, xs = np.where(res >= 0.78)
    raw_hits = sorted(
        ((float(res[y, x]), rx + int(x) + tw // 2, ry + int(y) + th // 2) for y, x in zip(ys, xs)),
        reverse=True,
    )
    deduped: list[tuple[int, int]] = []
    for _, px, py in raw_hits:
        if all(abs(px - hx) > 16 or abs(py - hy) > 16 for hx, hy in deduped):
            deduped.append((px, py))
    # Prioritize sub-category badges (x < 102) before main-category badges (x >= 102).
    deduped.sort(key=lambda pt: (0 if pt[0] < 102 else 1, pt[1]))
    return deduped


def _has_orange_jump_btn(frame: np.ndarray, roi: tuple[int, int, int, int]) -> bool:
    rx, ry, rw, rh = roi
    hsv = cv2.cvtColor(frame[ry : ry + rh, rx : rx + rw], cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, np.array([3, 150, 180], dtype=np.uint8), np.array([16, 255, 255], dtype=np.uint8))
    return int(cv2.countNonZero(mask)) >= 220


def _frame_changed(prev: np.ndarray | None, curr: np.ndarray, roi: tuple[int, int, int, int]) -> bool:
    if prev is None or prev.shape != curr.shape:
        return True
    rx, ry, rw, rh = roi
    diff = cv2.absdiff(prev[ry : ry + rh, rx : rx + rw], curr[ry : ry + rh, rx : rx + rw])
    return float(np.mean(diff)) > 2.5


@agent_action("maapetit.claim_footprints")
class ClaimFootprintsAction(CustomAction):
    """Open 足迹手册 (hotkey L) and claim permanent milestones + daily planet-orbit rewards."""

    @staticmethod
    def _wait_daily_orbit_badge(
        runtime: Runtime,
        badge_tpl: np.ndarray | None,
        *,
        max_wait: float = 4.5,
    ) -> tuple[np.ndarray, list[tuple[int, int]]]:
        """Wait for unread-distance (+N) and orbit fill animations on 「每日」 to settle and yield the reward badge."""
        deadline = task_time.monotonic() + max_wait
        prev_frame: np.ndarray | None = None
        quiet_polls = 0
        frame = runtime.capture()
        while not runtime.stopped:
            badges = _find_gift_badges(frame, badge_tpl, FOOTPRINTS_DAILY_REWARD_ROI)
            if badges:
                return (frame, badges)
            tab_has_badge = bool(_find_gift_badges(frame, badge_tpl, FOOTPRINTS_DAILY_TAB_BADGE_ROI))
            animating = prev_frame is None or _frame_changed(prev_frame, frame, FOOTPRINTS_DAILY_ANIM_ROI)
            if tab_has_badge or animating:
                quiet_polls = 0
            else:
                quiet_polls += 1
                if quiet_polls >= 2:
                    return (frame, [])
            if task_time.monotonic() >= deadline:
                if tab_has_badge:
                    runtime.log("「每日」页签显示待领角标，但未在等待时间内检测到右侧奖励气泡角标。", detail=True)
                return (frame, [])
            prev_frame = frame
            task_time.sleep(0.35)
            frame = runtime.capture()
        return (frame, [])

    @classmethod
    def _claim_daily_orbit_rewards(cls, runtime: Runtime, badge_tpl: np.ndarray | None) -> int:
        """Switch to the 「每日」 tab (when unlocked) and claim all ready orbit reward bubbles."""
        frame = runtime.capture()
        daily_tab = runtime.find_text("每日", roi=FOOTPRINTS_TOP_TABS_ROI, frame=frame, exact=True)
        if daily_tab is None:
            return 0

        on_daily = (
            runtime.find_text(("每日足迹行为", "今日已走过星球"), roi=FOOTPRINTS_DAILY_HINT_ROI, frame=frame)
            is not None
        )
        if not on_daily:
            runtime.click_box(daily_tab.box, post_delay=0.75)

        claimed_daily = 0
        stall_count = 0
        for round_idx in range(15):
            if runtime.stopped:
                break
            wait_sec = 4.8 if round_idx == 0 else 2.4
            frame, badges = cls._wait_daily_orbit_badge(runtime, badge_tpl, max_wait=wait_sec)
            if not badges:
                break
            bx, by = badges[0]
            # Reward bubble sits centered to the lower-left of its top-right gift badge
            # (calibrated on 1280x720: badge=(1145, 484), bubble center~(1101, 520)).
            click_x = max(860, bx - 44)
            click_y = min(680, by + 36)
            runtime.click(click_x, click_y, post_delay=0.8)
            dismissed = _dismiss_reward_popup(runtime, FOOTPRINTS_HEADER_KEYWORDS, FOOTPRINTS_HEADER_ROI)
            after_frame = runtime.capture()
            after_badges = _find_gift_badges(after_frame, badge_tpl, FOOTPRINTS_DAILY_REWARD_ROI)
            if dismissed or not after_badges or _frame_changed(frame, after_frame, FOOTPRINTS_DAILY_REWARD_ROI):
                claimed_daily += 1
                stall_count = 0
            else:
                stall_count += 1
                if stall_count >= 2:
                    break
        return claimed_daily

    def run(self, context, argv):
        runtime = Runtime(context, allow_background=True)
        badge_tpl = _load_bgr("ui/gift_badge.png")
        runtime.log("开始执行【领取足迹手册】……")

        frame = runtime.capture()
        in_fp = runtime.find_text(FOOTPRINTS_HEADER_KEYWORDS, roi=FOOTPRINTS_HEADER_ROI, frame=frame) is not None
        if not in_fp:
            opened_via_shortcut = False
            if _is_main_hud(runtime, frame):
                if not runtime._use_background_input():
                    runtime.press_key(ord("L"), post_delay=0.9)
                    opened_via_shortcut = (
                        runtime.wait_for_text(FOOTPRINTS_HEADER_KEYWORDS, roi=FOOTPRINTS_HEADER_ROI, timeout=2.0)
                        is not None
                    )
                if not opened_via_shortcut:
                    if runtime.click_text("络米足迹", roi=FOOTPRINTS_HUD_ENTRY_ROI, post_delay=1.0) is not None:
                        opened_via_shortcut = (
                            runtime.wait_for_text(FOOTPRINTS_HEADER_KEYWORDS, roi=FOOTPRINTS_HEADER_ROI, timeout=2.5)
                            is not None
                        )
            if not opened_via_shortcut:
                if _ensure_phone_open(runtime):
                    runtime.click_text("络米足迹", roi=PHONE_APPS_ROI, post_delay=1.0)
            if runtime.wait_for_text(FOOTPRINTS_HEADER_KEYWORDS, roi=FOOTPRINTS_HEADER_ROI, timeout=4.0) is None:
                runtime.log("未能打开「足迹手册」，已安全返回。")
                _finish_phone_subpage(runtime)
                return False

        # If we landed on the 「每日」 tab already, switch back to 「常驻」 first so permanent milestones are checked.
        frame = runtime.capture()
        if (
            runtime.find_text(("每日足迹行为", "今日已走过星球"), roi=FOOTPRINTS_DAILY_HINT_ROI, frame=frame)
            is not None
        ):
            perm_tab = runtime.find_text("常驻", roi=FOOTPRINTS_TOP_TABS_ROI, frame=frame, exact=True)
            if perm_tab is not None:
                runtime.click_box(perm_tab.box, post_delay=0.7)

        claimed = 0
        consecutive_jumps = 0
        scroll_steps = 0
        just_scrolled = False
        last_jump_frame: np.ndarray | None = None
        last_scroll_frame: np.ndarray | None = None
        tried_badges: list[tuple[int, int]] = []

        for _ in range(40):
            if runtime.stopped:
                return False
            frame = runtime.capture()

            # 1. Claim all visible golden 领取 cards first.
            hit = runtime.find_text("领取", roi=FOOTPRINTS_CARDS_ROI, frame=frame, exact=True)
            if hit is not None:
                runtime.click_box(hit.box, post_delay=0.75)
                _dismiss_reward_popup(runtime, FOOTPRINTS_HEADER_KEYWORDS, FOOTPRINTS_HEADER_ROI)
                claimed += 1
                consecutive_jumps = 0
                scroll_steps = 0
                just_scrolled = False
                last_jump_frame = None
                last_scroll_frame = None
                tried_badges.clear()
                continue

            # 2. Primary navigation: click right-side floating orange gift jump button (up or down).
            # If we just scrolled down and overshot a partially-clipped card, the upper-right prompt
            # appears immediately — click it first so nothing is missed.
            has_up = _has_orange_jump_btn(frame, FOOTPRINTS_JUMP_UP_ROI)
            has_down = _has_orange_jump_btn(frame, FOOTPRINTS_JUMP_DOWN_ROI)
            jump_stalled = last_jump_frame is not None and not _frame_changed(
                last_jump_frame, frame, FOOTPRINTS_CARDS_ROI
            )
            if (has_up or has_down) and consecutive_jumps < 5 and not jump_stalled:
                if just_scrolled and has_up:
                    pt = FOOTPRINTS_JUMP_UP_PT
                elif has_down:
                    pt = FOOTPRINTS_JUMP_DOWN_PT
                else:
                    pt = FOOTPRINTS_JUMP_UP_PT
                last_jump_frame = frame
                runtime.click(pt[0], pt[1], post_delay=0.75)
                consecutive_jumps += 1
                just_scrolled = False
                scroll_steps = 0
                last_scroll_frame = None
                continue

            badges = _find_gift_badges(frame, badge_tpl, FOOTPRINTS_SIDEBAR_ROI)
            if not badges and not (has_up or has_down):
                break

            # 3. Prefer instant zero-inertia mouse wheel scroll over the cards viewport;
            #    fall back to fast ease-out drag + end-hold only if wheel scroll is unavailable.
            # If scrolling overshoots a card, step 2 catches the upper-right orange prompt next turn.
            can_scroll = scroll_steps < 5 and _frame_changed(last_scroll_frame, frame, FOOTPRINTS_CARDS_ROI)
            if can_scroll:
                last_scroll_frame = frame
                if not runtime.scroll(
                    FOOTPRINTS_SCROLL_PT[0],
                    FOOTPRINTS_SCROLL_PT[1],
                    dy=FOOTPRINTS_SCROLL_WHEEL_DELTA,
                    steps=FOOTPRINTS_SCROLL_WHEEL_STEPS,
                    post_delay=FOOTPRINTS_SCROLL_POST_DELAY,
                ):
                    runtime.swipe(
                        FOOTPRINTS_SCROLL_START[0],
                        FOOTPRINTS_SCROLL_START[1],
                        FOOTPRINTS_SCROLL_END[0],
                        FOOTPRINTS_SCROLL_END[1],
                        duration_ms=FOOTPRINTS_SCROLL_DURATION_MS,
                        end_hold_ms=FOOTPRINTS_SCROLL_END_HOLD_MS,
                        post_delay=FOOTPRINTS_SCROLL_POST_DELAY,
                    )
                scroll_steps += 1
                just_scrolled = True
                last_jump_frame = None
                continue

            # 4. Fallback: switch to the next sidebar category/sub-category carrying an orange gift badge.
            next_badge: tuple[int, int] | None = None
            for cand in badges:
                if all(abs(cand[0] - tb[0]) > 14 or abs(cand[1] - tb[1]) > 14 for tb in tried_badges):
                    next_badge = cand
                    break
            if next_badge is None:
                break

            bx, by = next_badge
            tried_badges.append((bx, by))
            consecutive_jumps = 0
            scroll_steps = 0
            just_scrolled = False
            last_jump_frame = None
            last_scroll_frame = None
            target_x = max(30, bx - 32)
            target_y = min(690, by + 20)
            runtime.click(target_x, target_y, post_delay=0.75)

        claimed_daily = 0
        if not runtime.stopped:
            claimed_daily = self._claim_daily_orbit_rewards(runtime, badge_tpl)

        _finish_phone_subpage(runtime)
        if claimed_daily > 0:
            runtime.log(
                f"【领取足迹手册】完成：共领取 {claimed + claimed_daily} 项奖励（常驻 {claimed} 项，每日绕圈 {claimed_daily} 次）。"
            )
        else:
            runtime.log(f"【领取足迹手册】完成：共领取 {claimed} 项足迹奖励。")
        return True


def _get_clipboard_text() -> str | None:
    """Read current UTF-16LE text from the Windows clipboard if available."""
    if sys.platform == "darwin":
        from platform_macos import get_clipboard_text
        return get_clipboard_text()
    if os.name != "nt":
        return None
    CF_UNICODETEXT = 13
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
    user32.IsClipboardFormatAvailable.restype = wintypes.BOOL
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.GetClipboardData.argtypes = [wintypes.UINT]
    user32.GetClipboardData.restype = wintypes.HANDLE
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = wintypes.BOOL

    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalSize.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalSize.restype = ctypes.c_size_t
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalUnlock.restype = wintypes.BOOL

    if not user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
        return None
    for _ in range(5):
        if user32.OpenClipboard(None):
            break
        wall_time.sleep(0.05)
    else:
        return None

    try:
        hmem = user32.GetClipboardData(CF_UNICODETEXT)
        if not hmem:
            return None
        byte_len = int(kernel32.GlobalSize(hmem))
        if byte_len <= 0:
            return None
        ptr = kernel32.GlobalLock(hmem)
        if not ptr:
            return None
        try:
            raw = ctypes.wstring_at(ptr, byte_len // 2)
            nul = raw.find("\0")
            return raw[:nul] if nul >= 0 else raw
        finally:
            kernel32.GlobalUnlock(hmem)
    finally:
        user32.CloseClipboard()


def _set_clipboard_text(text: str) -> bool:
    """Write UTF-16LE text to the Windows clipboard for IME-safe one-click pasting."""
    if sys.platform == "darwin":
        from platform_macos import set_clipboard_text
        return set_clipboard_text(text)
    if os.name != "nt":
        return False
    CF_UNICODETEXT = 13
    GMEM_MOVEABLE = 0x0002
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.EmptyClipboard.argtypes = []
    user32.EmptyClipboard.restype = wintypes.BOOL
    user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    user32.SetClipboardData.restype = wintypes.HANDLE
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = wintypes.BOOL

    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalUnlock.restype = wintypes.BOOL
    kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalFree.restype = wintypes.HGLOBAL

    encoded = (text + "\0").encode("utf-16-le")
    for _ in range(5):
        if user32.OpenClipboard(None):
            break
        wall_time.sleep(0.05)
    else:
        return False

    hmem = None
    try:
        user32.EmptyClipboard()
        hmem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(encoded))
        if not hmem:
            return False
        ptr = kernel32.GlobalLock(hmem)
        if not ptr:
            kernel32.GlobalFree(hmem)
            return False
        try:
            ctypes.memmove(ptr, encoded, len(encoded))
        finally:
            kernel32.GlobalUnlock(hmem)
        if not user32.SetClipboardData(CF_UNICODETEXT, hmem):
            kernel32.GlobalFree(hmem)
            return False
        hmem = None  # Clipboard owns handle now
        return True
    finally:
        user32.CloseClipboard()


def _parse_redeem_codes(raw: str) -> list[str]:
    tokens = re.split(r"[\s,，;；|、]+", str(raw or "").strip())
    seen: set[str] = set()
    codes: list[str] = []
    for tok in tokens:
        code = tok.strip()
        if not code or code in seen:
            continue
        seen.add(code)
        codes.append(code)
    return codes


def _load_builtin_redeem_codes() -> list[str]:
    path = RESOURCE / "data" / "redeem_codes.json"
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return []
    raw = data.get("codes") if isinstance(data, dict) else data
    if not isinstance(raw, list):
        return []
    return _parse_redeem_codes(" ".join(str(x) for x in raw if x))


def _load_done_redeem_codes() -> set[str]:
    state = load_account_state()
    uid = str(state.get("current_uid") or "default")
    bucket = state.get("accounts", {}).get(uid, {}) if isinstance(state.get("accounts"), dict) else {}
    done = bucket.get("redeemed_codes", []) if isinstance(bucket, dict) else []
    return {str(c).strip() for c in done if str(c).strip()}


def _mark_redeem_code_done(code: str) -> None:
    state = load_account_state()
    uid = str(state.get("current_uid") or "default")
    accounts = state.setdefault("accounts", {})
    if not isinstance(accounts, dict):
        accounts = {}
        state["accounts"] = accounts
    bucket = accounts.setdefault(uid, {})
    if not isinstance(bucket, dict):
        bucket = {}
        accounts[uid] = bucket
    done = bucket.setdefault("redeemed_codes", [])
    if not isinstance(done, list):
        done = []
        bucket["redeemed_codes"] = done
    if code not in done:
        done.append(code)
    save_account_state(state)


REDEEM_NON_TERMINAL_HINTS = (
    "频繁",
    "冷却",
    "网络",
    "服务器",
    "连接",
    "超时",
    "繁忙",
    "重试",
    "稍后再试",
    "稍候再试",
    "系统错误",
    "系统繁忙",
    "系统异常",
    "系统维护",
    "未开启",
    "尚未",
    "暂未",
    "未成功",
    "不成功",
)
REDEEM_DEFINITE_TERMINAL_KEYWORDS = (
    "兑换成功",
    "已被使用",
    "已使用",
    "已兑换",
    "已领取",
    "已被领完",
    "已领完",
    "已用完",
    "重复兑换",
    "过期",
    "失效",
    "不存在",
    "上限",
    "兑换码错误",
    "格式错误",
    "输入错误",
    "有误",
    "不匹配",
)
REDEEM_FALLBACK_TERMINAL_KEYWORDS = ("成功", "重复", "无效")


def _is_terminal_redeem_message(msg_text: str) -> bool:
    text = str(msg_text or "").strip()
    if not text:
        return False
    # Explicit transient / maintenance / pre-open notices must never blacklist a code.
    if any(kw in text for kw in ("未开启", "尚未开启", "暂未开启")):
        return False
    if any(kw in text for kw in REDEEM_DEFINITE_TERMINAL_KEYWORDS):
        return True
    if any(kw in text for kw in REDEEM_NON_TERMINAL_HINTS):
        return False
    return any(kw in text for kw in REDEEM_FALLBACK_TERMINAL_KEYWORDS)


def _has_redeem_inline_error(frame: np.ndarray) -> bool:
    rx, ry, rw, rh = REDEEM_INLINE_ERR_ROI
    hsv = cv2.cvtColor(frame[ry : ry + rh, rx : rx + rw], cv2.COLOR_BGR2HSV)
    m1 = cv2.inRange(hsv, np.array([0, 100, 140], dtype=np.uint8), np.array([15, 255, 255], dtype=np.uint8))
    m2 = cv2.inRange(hsv, np.array([165, 100, 140], dtype=np.uint8), np.array([179, 255, 255], dtype=np.uint8))
    return int(cv2.countNonZero(cv2.bitwise_or(m1, m2))) >= 300


def _wait_redeem_submit_ready(runtime: Runtime, timeout: float = 7.5) -> bool:
    """Wait until the 5-second cooldown `兑换(Ns)` finishes and the button reads plain `兑换`."""
    deadline = task_time.monotonic() + max(0.5, float(timeout))
    while not runtime.stopped:
        frame = runtime.capture()
        hits = runtime.ocr(roi=REDEEM_SUBMIT_ROI, frame=frame)
        text = "".join(h.text.strip() for h in hits)
        if "兑换" in text and not any(ch in text for ch in ("(", "（", "s", "S", "0", "1", "2", "3", "4", "5", "6", "7", "8", "9")):
            return True
        if task_time.monotonic() >= deadline:
            return False
        runtime.sleep(0.4)
    return False


@agent_action("maapetit.redeem_codes")
class RedeemCodesAction(CustomAction):
    """Redeem built-in and custom gift codes via 手机 -> 设置 -> 账号 -> 前往兑换."""

    def run(self, context, argv):
        runtime = Runtime(context, allow_background=True)
        params = parse_custom_param(argv.custom_action_param)
        use_builtin = bool(params.get("use_builtin", True))
        custom_codes = _parse_redeem_codes(str(params.get("codes") or ""))
        done_codes = _load_done_redeem_codes()

        codes: list[str] = []
        skipped_codes: set[str] = set()
        if use_builtin:
            for c in _load_builtin_redeem_codes():
                if c in done_codes:
                    skipped_codes.add(c)
                    continue
                if c not in codes:
                    codes.append(c)
        for c in custom_codes:
            if c in done_codes:
                skipped_codes.add(c)
                continue
            if c not in codes:
                codes.append(c)

        skipped_total = len(skipped_codes)
        if not codes:
            if skipped_total > 0:
                runtime.log(f"【兑换码兑换】共 {skipped_total} 个兑换码均已记录兑换过，无需重复兑换。")
            else:
                runtime.log("未填写兑换码且未启用内置兑换码，已跳过。")
            return True

        gear_tpl = _load_bgr("ui/phone_settings.png")
        acct_tpl = _load_bgr("ui/settings_account.png")

        skip_note = f"（已跳过 {skipped_total} 个已记录兑换码）" if skipped_total else ""
        runtime.log(f"开始执行【兑换码兑换】（待提交 {len(codes)} 个{skip_note}）……")

        # 1. Navigate to 设置 -> 账号 (skip if redeem modal or account page is already open).
        frame = runtime.capture()
        in_modal = runtime.find_text(("请输入兑换码", "输入兑换码"), roi=REDEEM_MODAL_TITLE_ROI, frame=frame) is not None
        in_account = in_modal or runtime.find_text("前往兑换", roi=REDEEM_GO_ROI, frame=frame) is not None
        if not in_account:
            in_settings = runtime.find_text("设置", roi=SETTINGS_HEADER_ROI, frame=frame) is not None
            if not in_settings:
                if not _ensure_phone_open(runtime):
                    runtime.log("未能打开手机界面，跳过兑换码兑换。")
                    return False
                frame = runtime.capture()
                gear_pt = _match_template_center(frame, gear_tpl, PHONE_DOCK_ROI, threshold=0.74) or PHONE_SETTINGS_FALLBACK
                runtime.click(gear_pt[0], gear_pt[1], post_delay=0.9)
                if runtime.wait_for_text("设置", roi=SETTINGS_HEADER_ROI, timeout=4.0) is None:
                    runtime.log("未能进入设置界面，已安全返回。")
                    _finish_phone_subpage(runtime)
                    return False

            # Click Account tab (5th icon in top-center pill)
            frame = runtime.capture()
            if runtime.find_text("前往兑换", roi=REDEEM_GO_ROI, frame=frame) is None:
                acct_pt = _match_template_center(frame, acct_tpl, SETTINGS_TOP_PILL_ROI, threshold=0.72) or SETTINGS_ACCOUNT_FALLBACK
                runtime.click(acct_pt[0], acct_pt[1], post_delay=0.75)
                if runtime.wait_for_text("前往兑换", roi=REDEEM_GO_ROI, timeout=3.5) is None:
                    runtime.log("未在设置→账号页找到「前往兑换」，已安全返回。")
                    _finish_phone_subpage(runtime)
                    return False

        # 2. Redeem each code sequentially using the built-in paste button (IME-safe!).
        succeeded = 0
        modal_open = in_modal
        borrowed_clip_prior: str | None = None
        borrowed_clip_code: str | None = None

        def _restore_borrowed_clipboard() -> None:
            nonlocal borrowed_clip_prior, borrowed_clip_code
            if borrowed_clip_prior is None or borrowed_clip_code is None:
                borrowed_clip_prior = None
                borrowed_clip_code = None
                return
            try:
                if borrowed_clip_prior != borrowed_clip_code and _get_clipboard_text() == borrowed_clip_code:
                    _set_clipboard_text(borrowed_clip_prior)
            except Exception:
                pass
            finally:
                borrowed_clip_prior = None
                borrowed_clip_code = None

        try:
            for idx, code in enumerate(codes, 1):
                if runtime.stopped:
                    return False

                if not modal_open:
                    frame = runtime.capture()
                    if runtime.find_text(("请输入兑换码", "输入兑换码"), roi=REDEEM_MODAL_TITLE_ROI, frame=frame) is not None:
                        modal_open = True
                    else:
                        if runtime.click_text("前往兑换", roi=REDEEM_GO_ROI, post_delay=0.65) is None:
                            runtime.click(REDEEM_GO_FALLBACK[0], REDEEM_GO_FALLBACK[1], post_delay=0.65)
                        if runtime.wait_for_text(("请输入兑换码", "输入兑换码"), roi=REDEEM_MODAL_TITLE_ROI, timeout=3.5) is None:
                            runtime.log(f"第 {idx} 个兑换码（{code}）未弹出输入框，跳过。")
                            continue
                        modal_open = True
                else:
                    # Modal stayed open after an inline error: click input-box × clear button first.
                    runtime.click(REDEEM_CLEAR_PT[0], REDEEM_CLEAR_PT[1], post_delay=0.25)

                prior_clip = _get_clipboard_text()
                pasted = _set_clipboard_text(code)
                if pasted:
                    borrowed_clip_prior = prior_clip
                    borrowed_clip_code = code
                    runtime.click(REDEEM_PASTE_PT[0], REDEEM_PASTE_PT[1], post_delay=0.4)
                    _restore_borrowed_clipboard()
                else:
                    runtime.click(REDEEM_INPUT_PT[0], REDEEM_INPUT_PT[1], post_delay=0.25)
                    runtime.controller.post_input_text(code).wait()
                    runtime.sleep(0.35)

                # Wait out the 5-second server cooldown `兑换(Ns)` if active before submitting.
                _wait_redeem_submit_ready(runtime, timeout=7.5)

                # Click 兑换
                if runtime.click_text("兑换", roi=REDEEM_SUBMIT_ROI, post_delay=0.6, exact=True) is None:
                    runtime.click(REDEEM_SUBMIT_FALLBACK[0], REDEEM_SUBMIT_FALLBACK[1], post_delay=0.6)

                # Poll for either the 兑换提示 confirmation dialog (success) OR the inline red toast (already used / invalid).
                outcome_deadline = task_time.monotonic() + 4.5
                resolved = False
                while not runtime.stopped and task_time.monotonic() < outcome_deadline:
                    res_frame = runtime.capture()
                    if runtime.find_text(("兑换提示", "确认"), roi=(420, 180, 440, 340), frame=res_frame) is not None:
                        body_hits = runtime.ocr(roi=REDEEM_RESULT_TEXT_ROI, frame=res_frame)
                        msg_text = " ".join(h.text.strip() for h in body_hits if h.text.strip())
                        if "成功" in msg_text:
                            succeeded += 1
                        if _is_terminal_redeem_message(msg_text):
                            _mark_redeem_code_done(code)
                        runtime.log(f"兑换码 {code}：{msg_text or '已提交'}", detail=True)
                        if runtime.click_text("确认", roi=REDEEM_CONFIRM_ROI, post_delay=0.65, exact=True) is None:
                            runtime.click(REDEEM_CONFIRM_FALLBACK[0], REDEEM_CONFIRM_FALLBACK[1], post_delay=0.65)
                        modal_open = False
                        resolved = True
                        break

                    if _has_redeem_inline_error(res_frame):
                        err_hits = runtime.ocr(roi=REDEEM_INLINE_ERR_ROI, frame=res_frame)
                        msg_text = " ".join(h.text.strip() for h in err_hits if h.text.strip())
                        if _is_terminal_redeem_message(msg_text):
                            _mark_redeem_code_done(code)
                        runtime.log(f"兑换码 {code}：{msg_text or '内联提示失败'}", detail=True)
                        resolved = True
                        break

                    runtime.sleep(0.35)

                if not resolved:
                    runtime.log(f"兑换码 {code} 未检测到结果提示，继续下一个。", detail=True)
        finally:
            _restore_borrowed_clipboard()

        # Close redeem modal if it remained open after the last inline error.
        if modal_open:
            runtime.click(REDEEM_MODAL_CLOSE_PT[0], REDEEM_MODAL_CLOSE_PT[1], post_delay=0.5)

        _finish_phone_subpage(runtime)
        runtime.log(f"【兑换码兑换】完成：共提交 {len(codes)} 个，成功 {succeeded} 个（奖励请前往飞件箱领取）。")
        return True


def _find_gift_badges_roi(
    frame: np.ndarray,
    tpl: np.ndarray | None,
    roi: tuple[int, int, int, int],
    *,
    threshold: float = 0.76,
) -> list[tuple[int, int]]:
    """Detect all orange gift badges in ROI, deduplicated and ordered left-to-right."""
    if tpl is None:
        return []
    rx, ry, rw, rh = roi
    crop = frame[ry : ry + rh, rx : rx + rw]
    th, tw = tpl.shape[:2]
    if crop.shape[0] < th or crop.shape[1] < tw:
        return []
    res = cv2.matchTemplate(crop, tpl, cv2.TM_CCOEFF_NORMED)
    ys, xs = np.where(res >= threshold)
    raw_hits = sorted(
        ((float(res[y, x]), rx + int(x) + tw // 2, ry + int(y) + th // 2) for y, x in zip(ys, xs)),
        reverse=True,
    )
    deduped: list[tuple[int, int]] = []
    for _, px, py in raw_hits:
        if all(abs(px - hx) > 16 or abs(py - hy) > 16 for hx, hy in deduped):
            deduped.append((px, py))
    deduped.sort(key=lambda pt: (pt[0], pt[1]))
    return deduped


def _encyclopedia_main_target(bx: int, by: int) -> tuple[str, int, int]:
    """Map an orange gift badge on 万象收藏 main desk to its parent button center (never click the badge!)."""
    best: tuple[float, str, int, int] | None = None
    for name, cx, cy in ENCYCLOPEDIA_MAIN_TARGETS:
        if cx <= bx + 18 and cy >= by - 18:
            dist = ((bx - cx) ** 2 + (by - cy) ** 2) ** 0.5
            if dist <= 150.0 and (best is None or dist < best[0]):
                best = (dist, name, cx, cy)
    if best is not None:
        return (best[1], best[2], best[3])
    return ("分类", max(40, bx - 46), min(680, by + 30))


def _is_encyclopedia_bar_expanded(frame: np.ndarray) -> bool:
    """Expanded bottom milestone progress bar fills (380..1160, 640..688) with dark brown."""
    hsv = cv2.cvtColor(frame[640:688, 380:1160], cv2.COLOR_BGR2HSV)
    return float(np.mean(hsv[:, :, 2] < 95)) >= 0.55


def _is_encyclopedia_top_tab_selected(frame: np.ndarray, tab_x: int) -> bool:
    """Selected top sub-tab circle shows bright yellow in its lower half (y=45..63, below any 新/gift badge)."""
    x1 = max(0, tab_x - 14)
    x2 = min(1280, tab_x + 14)
    patch = frame[45:63, x1:x2]
    if patch.size == 0:
        return False
    hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)
    mask = (hsv[:, :, 0] >= 15) & (hsv[:, :, 0] <= 32) & (hsv[:, :, 1] >= 100) & (hsv[:, :, 2] >= 180)
    return float(np.mean(mask)) >= 0.18


def _dismiss_encyclopedia_reward(runtime: Runtime) -> bool:
    """Dismiss the 获得物品 / 点击屏幕继续 overlay inside 万象收藏."""
    dismissed = False
    for _ in range(4):
        if runtime.stopped:
            return dismissed
        frame = runtime.capture()
        if _has_reward_popup(runtime, frame):
            runtime.click(640, 675, post_delay=0.65)
            dismissed = True
            continue
        break
    return dismissed


def _is_encyclopedia_main_header(runtime: Runtime, frame: np.ndarray) -> bool:
    """Return True only on the 万象收藏 main desk header (never on the 万象收藏值 sub-page)."""
    hit = runtime.find_text("万象收藏", roi=ENCYCLOPEDIA_HEADER_ROI, frame=frame)
    if hit is None:
        return False
    return "收藏值" not in (getattr(hit, "text", "") or "")


@agent_action("maapetit.claim_encyclopedia")
class ClaimEncyclopediaAction(CustomAction):
    """Open 万象收藏 via Phone and claim all milestone / collection rewards without clicking orange badges directly."""

    def _claim_collection_value_page(self, runtime: Runtime, badge_tpl: np.ndarray | None) -> int:
        return claim_encyclopedia_collection_value_page(runtime, badge_tpl, return_to_main=True)

    def _claim_category_page(self, runtime: Runtime, badge_tpl: np.ndarray | None) -> int:
        return claim_encyclopedia_category_page(runtime, badge_tpl, return_to_main=True)

    def run(self, context, argv):
        runtime = Runtime(context, allow_background=True)
        badge_tpl = _load_bgr("ui/gift_badge.png")
        runtime.log("开始执行【领取万象收藏】……")

        claimed = 0
        frame = runtime.capture()
        in_main = _is_encyclopedia_main_header(runtime, frame)
        in_value_page = (
            not in_main
            and runtime.find_text("万象收藏值", roi=ENCYCLOPEDIA_HEADER_ROI, frame=frame) is not None
        )
        in_category = (
            not in_main
            and not in_value_page
            and runtime.find_text(ENCYCLOPEDIA_CATEGORY_KEYWORDS, roi=(70, 15, 220, 75), frame=frame) is not None
            and (
                _is_encyclopedia_bar_expanded(frame)
                or runtime.find_text("收集度", roi=ENCYCLOPEDIA_CAPSULE_ROI, frame=frame) is not None
            )
        )

        if in_value_page:
            claimed += self._claim_collection_value_page(runtime, badge_tpl)
            frame = runtime.capture()
            in_main = _is_encyclopedia_main_header(runtime, frame)
        elif in_category:
            claimed += self._claim_category_page(runtime, badge_tpl)
            frame = runtime.capture()
            in_main = _is_encyclopedia_main_header(runtime, frame)

        if not in_main:
            if not _ensure_phone_open(runtime):
                runtime.log("未能打开手机界面，跳过领取万象收藏。")
                return False
            if runtime.click_text("万象收藏", roi=PHONE_APPS_ROI, post_delay=1.0) is None:
                runtime.log("未在手机界面识别到「万象收藏」，已安全返回。")
                _finish_phone_subpage(runtime)
                return False
            if runtime.wait_for_text("万象收藏", roi=ENCYCLOPEDIA_HEADER_ROI, timeout=4.5) is None:
                runtime.log("未能进入万象收藏界面，已安全返回。")
                _finish_phone_subpage(runtime)
                return False

        tried_main_targets: set[str] = set()
        for _ in range(8):
            if runtime.stopped:
                return False
            frame = runtime.capture()
            if not _is_encyclopedia_main_header(runtime, frame):
                runtime.click(ENCYCLOPEDIA_RETURN_PT[0], ENCYCLOPEDIA_RETURN_PT[1], post_delay=0.8)
                continue
            badges = _find_gift_badges_roi(frame, badge_tpl, ENCYCLOPEDIA_MAIN_BADGE_ROI, threshold=0.76)
            next_target: tuple[str, int, int] | None = None
            for bx, by in badges:
                name, tx, ty = _encyclopedia_main_target(bx, by)
                key = f"{name}:{tx // 20}:{ty // 20}"
                if key not in tried_main_targets:
                    tried_main_targets.add(key)
                    next_target = (name, tx, ty)
                    break
            if next_target is None:
                break

            name, tx, ty = next_target
            runtime.click(tx, ty, post_delay=0.95)
            if name == "当前收藏值":
                claimed += self._claim_collection_value_page(runtime, badge_tpl)
            else:
                claimed += self._claim_category_page(runtime, badge_tpl)

        _finish_phone_subpage(runtime)
        runtime.log(f"【领取万象收藏】完成：共领取 {claimed} 项收藏奖励。")
        return True


@agent_action("maapetit.auto_navigate")
class AutoNavigateAction(CustomAction):
    """3D beacon auto-navigation: travel to 星空街市 via 艾莎莎尼 or find any villager on the map."""

    def run(self, context, argv):
        from navigation.beacon_nav import BeaconNavigator, start_map_tracking, travel_to_bazaar
        from telemetry import emit_event, record_task_metrics

        runtime = Runtime(context, allow_background=False)
        params = parse_custom_param(argv.custom_action_param)
        mode = str(params.get("mode") or "bazaar").strip().lower()
        custom_npc = str(params.get("npc_name") or "").strip()
        started = wall_time.monotonic()

        if mode == "bazaar":
            ok = travel_to_bazaar(runtime)
            record_task_metrics(mode="bazaar", reached=bool(ok))
            emit_event(
                "navigate_route",
                {
                    "mode": "bazaar",
                    "outcome": "reached" if ok else ("stopped" if runtime.stopped else "failed"),
                    "duration_s": round(max(0.0, wall_time.monotonic() - started), 1),
                },
            )
            return ok

        target_name = "艾莎莎尼" if mode == "aisashani" else (custom_npc or "艾莎莎尼")
        runtime.log(f"开始自动寻路寻找友邻「{target_name}」……")
        if not start_map_tracking(runtime, target_name, category="友邻"):
            record_task_metrics(mode=mode, stage="map_track_failed")
            emit_event(
                "navigate_route",
                {
                    "mode": mode,
                    "outcome": "stopped" if runtime.stopped else "map_track_failed",
                    "duration_s": round(max(0.0, wall_time.monotonic() - started), 1),
                },
            )
            return False
        nav = BeaconNavigator(runtime)
        ok = nav.navigate_to(target_name, timeout_s=70.0)
        record_task_metrics(mode=mode, reached=bool(ok))
        emit_event(
            "navigate_route",
            {
                "mode": mode,
                "outcome": "reached" if ok else ("stopped" if runtime.stopped else "timeout"),
                "duration_s": round(max(0.0, wall_time.monotonic() - started), 1),
            },
        )
        if ok:
            runtime.log(f"【自动寻路】已到达「{target_name}」身边。")
        else:
            runtime.log(f"【自动寻路】未能在限时内到达「{target_name}」，请检查周边地形。")
        return ok
