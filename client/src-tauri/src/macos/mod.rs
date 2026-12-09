//! macOS 专属适配隔离模块：
//! - 32px 标题栏高度动态计算与顶部裁切偏移；
//! - Win32 虚拟键码 (VK) → macOS `CGKeyCode` 完整映射（与 `agent/platform_macos.py` 保持一致）；
//! - MacGacha Wine 假窗口过滤与《星布谷地》窗口优先级排序；
//! - `.app/Contents/Resources` 与内置 `python/bin/python3` 路径解析；
//! - 基于 `MaaCustomControllerCreate` 的零 PNG 编解码 macOS 代理控制器（`controller_proxy`）；
//! - macOS CoreGraphics 窗口元数据探测（`window_probe`，仅 macOS 编译）。

use std::path::{Path, PathBuf};

#[cfg(any(target_os = "macos", test))]
pub mod controller_proxy;

#[cfg(target_os = "macos")]
pub mod window_probe;

#[cfg(target_os = "macos")]
pub use controller_proxy::MacOSControllerHandle;

/// 《星布谷地》国服 MacGacha Bundle ID（实测精确值）。
pub const GAME_BUNDLE_ID: &str = "com.lo7ted.macgacha.game.petit-planet-cn";

/// MacGacha 《星布谷地》多区服 Bundle ID 前缀。
pub const GAME_BUNDLE_PREFIX: &str = "com.lo7ted.macgacha.game.petit-planet";

/// 允许通过环境变量强制覆盖 macOS 标题栏高度（像素）。
pub const ENV_TITLEBAR_H: &str = "MAAPETIT_MAC_TITLEBAR_H";

/// 按 16:9 游戏内容区动态计算 macOS 顶部标题栏高度（像素）。
///
/// 实测 MacGacha 1920×1112 窗口化返回 `1112 - round(1920 * 9 / 16) = 32`；
/// 1920×1080 无边框/全屏返回 `0`。支持 `MAAPETIT_MAC_TITLEBAR_H` 环境变量覆盖。
pub fn compute_titlebar_height(win_w: i32, win_h: i32) -> i32 {
    if let Ok(raw) = std::env::var(ENV_TITLEBAR_H) {
        let trimmed = raw.trim();
        if !trimmed.is_empty() {
            if let Ok(val) = trimmed.parse::<i32>() {
                if val >= 0 && val < win_h.max(1) {
                    return val;
                }
            }
        }
    }
    compute_titlebar_height_pure(win_w, win_h)
}

/// 纯函数版本（不读环境变量），便于单测与确定性计算。
pub fn compute_titlebar_height_pure(win_w: i32, win_h: i32) -> i32 {
    if win_w <= 0 || win_h <= 0 {
        return 0;
    }
    let expected_h = ((win_w as f64) * 9.0 / 16.0).round() as i32;
    let tb = (win_h - expected_h).max(0);
    if tb < win_h {
        tb
    } else {
        0
    }
}

/// 根据 OpenCV `CV_MAT_TYPE` 计算单像素字节数（`CV_8UC3=16 -> 3`，`CV_8UC4=24 -> 4`）。
pub fn opencv_pixel_bytes(mat_type: i32) -> Option<usize> {
    if mat_type < 0 {
        return None;
    }
    let depth = mat_type & 7;
    let channels = ((mat_type >> 3) + 1) as usize;
    let depth_bytes: usize = match depth {
        0 | 1 => 1,     // CV_8U / CV_8S
        2 | 3 | 7 => 2, // CV_16U / CV_16S / CV_16F
        4 | 5 => 4,     // CV_32S / CV_32F
        6 => 8,         // CV_64F
        _ => return None,
    };
    depth_bytes.checked_mul(channels)
}

/// 计算裁掉顶部 `crop_top` 行后的 `(byte_offset, cropped_height)`。
///
/// 当 `crop_top <= 0` 时返回 `Some((0, height))`；尺寸非法或溢出时返回 `None`。
pub fn compute_top_crop_slice(
    width: i32,
    height: i32,
    mat_type: i32,
    crop_top: i32,
) -> Option<(usize, i32)> {
    if width <= 0 || height <= 0 {
        return None;
    }
    if crop_top <= 0 {
        return Some((0, height));
    }
    if crop_top >= height {
        return None;
    }
    let pixel_bytes = opencv_pixel_bytes(mat_type)?;
    let row_bytes = (width as usize).checked_mul(pixel_bytes)?;
    let offset = (crop_top as usize).checked_mul(row_bytes)?;
    let new_height = height.checked_sub(crop_top)?;
    if new_height <= 0 {
        return None;
    }
    Some((offset, new_height))
}

/// 将 Win32 虚拟键码 (`VK_*`) 映射为 macOS `CGKeyCode`（与 `agent/platform_macos.py` 一致）。
pub fn vk_to_cgkeycode_opt(vk: i32) -> Option<i32> {
    let cg = match vk {
        // Letters A-Z (ASCII / Win32 VK 0x41..=0x5A)
        0x41 => 0,  // A -> kVK_ANSI_A
        0x42 => 11, // B -> kVK_ANSI_B
        0x43 => 8,  // C -> kVK_ANSI_C
        0x44 => 2,  // D -> kVK_ANSI_D
        0x45 => 14, // E -> kVK_ANSI_E
        0x46 => 3,  // F -> kVK_ANSI_F
        0x47 => 5,  // G -> kVK_ANSI_G
        0x48 => 4,  // H -> kVK_ANSI_H
        0x49 => 34, // I -> kVK_ANSI_I
        0x4A => 38, // J -> kVK_ANSI_J
        0x4B => 40, // K -> kVK_ANSI_K
        0x4C => 37, // L -> kVK_ANSI_L
        0x4D => 46, // M -> kVK_ANSI_M
        0x4E => 45, // N -> kVK_ANSI_N
        0x4F => 31, // O -> kVK_ANSI_O
        0x50 => 35, // P -> kVK_ANSI_P
        0x51 => 12, // Q -> kVK_ANSI_Q
        0x52 => 15, // R -> kVK_ANSI_R
        0x53 => 1,  // S -> kVK_ANSI_S
        0x54 => 17, // T -> kVK_ANSI_T
        0x55 => 32, // U -> kVK_ANSI_U
        0x56 => 9,  // V -> kVK_ANSI_V
        0x57 => 13, // W -> kVK_ANSI_W
        0x58 => 7,  // X -> kVK_ANSI_X
        0x59 => 16, // Y -> kVK_ANSI_Y
        0x5A => 6,  // Z -> kVK_ANSI_Z
        // Digits 0-9 (ASCII / Win32 VK 0x30..=0x39)
        0x30 => 29, // 0 -> kVK_ANSI_0
        0x31 => 18, // 1 -> kVK_ANSI_1
        0x32 => 19, // 2 -> kVK_ANSI_2
        0x33 => 20, // 3 -> kVK_ANSI_3
        0x34 => 21, // 4 -> kVK_ANSI_4
        0x35 => 23, // 5 -> kVK_ANSI_5
        0x36 => 22, // 6 -> kVK_ANSI_6
        0x37 => 26, // 7 -> kVK_ANSI_7
        0x38 => 28, // 8 -> kVK_ANSI_8
        0x39 => 25, // 9 -> kVK_ANSI_9
        // Core control / editing / whitespace keys
        0x08 => 51, // VK_BACK -> kVK_Delete
        0x09 => 48, // VK_TAB -> kVK_Tab
        0x0D => 36, // VK_RETURN -> kVK_Return
        0x10 => 56, // VK_SHIFT -> kVK_Shift
        0x11 => 59, // VK_CONTROL -> kVK_Control
        0x12 => 58, // VK_MENU (Alt/Option) -> kVK_Option
        0x14 => 57, // VK_CAPITAL -> kVK_CapsLock
        0x1B => 53, // VK_ESCAPE -> kVK_Escape
        0x20 => 49, // VK_SPACE -> kVK_Space
        // Left/right modifiers
        0x5B => 55, // VK_LWIN -> kVK_Command
        0x5C => 54, // VK_RWIN -> kVK_RightCommand
        0xA0 => 56, // VK_LSHIFT -> kVK_Shift
        0xA1 => 60, // VK_RSHIFT -> kVK_RightShift
        0xA2 => 59, // VK_LCONTROL -> kVK_Control
        0xA3 => 62, // VK_RCONTROL -> kVK_RightControl
        0xA4 => 58, // VK_LMENU -> kVK_Option
        0xA5 => 61, // VK_RMENU -> kVK_RightOption
        // Navigation & arrow keys
        0x21 => 116, // VK_PRIOR (PageUp) -> kVK_PageUp
        0x22 => 121, // VK_NEXT (PageDown) -> kVK_PageDown
        0x23 => 119, // VK_END -> kVK_End
        0x24 => 115, // VK_HOME -> kVK_Home
        0x25 => 123, // VK_LEFT -> kVK_LeftArrow
        0x26 => 126, // VK_UP -> kVK_UpArrow
        0x27 => 124, // VK_RIGHT -> kVK_RightArrow
        0x28 => 125, // VK_DOWN -> kVK_DownArrow
        0x2D => 114, // VK_INSERT -> kVK_Help
        0x2E => 117, // VK_DELETE -> kVK_ForwardDelete
        // Function keys F1-F20 (Win32 VK 0x70..=0x83)
        0x70 => 122, // F1
        0x71 => 120, // F2
        0x72 => 99,  // F3
        0x73 => 118, // F4
        0x74 => 96,  // F5
        0x75 => 97,  // F6
        0x76 => 98,  // F7
        0x77 => 100, // F8
        0x78 => 101, // F9
        0x79 => 109, // F10
        0x7A => 103, // F11
        0x7B => 111, // F12
        0x7C => 105, // F13
        0x7D => 107, // F14
        0x7E => 113, // F15
        0x7F => 106, // F16
        0x80 => 64,  // F17
        0x81 => 79,  // F18
        0x82 => 80,  // F19
        0x83 => 90,  // F20
        // Numpad (Win32 VK 0x60..=0x6F)
        0x60 => 82, // NUMPAD0
        0x61 => 83, // NUMPAD1
        0x62 => 84, // NUMPAD2
        0x63 => 85, // NUMPAD3
        0x64 => 86, // NUMPAD4
        0x65 => 87, // NUMPAD5
        0x66 => 88, // NUMPAD6
        0x67 => 89, // NUMPAD7
        0x68 => 91, // NUMPAD8
        0x69 => 92, // NUMPAD9
        0x6A => 67, // MULTIPLY
        0x6B => 69, // ADD
        0x6D => 78, // SUBTRACT
        0x6E => 65, // DECIMAL
        0x6F => 75, // DIVIDE
        // OEM punctuation (US ANSI layout)
        0xBA => 41, // ;
        0xBB => 24, // =
        0xBC => 43, // ,
        0xBD => 27, // -
        0xBE => 47, // .
        0xBF => 44, // /
        0xC0 => 50, // `
        0xDB => 33, // [
        0xDC => 42, // \
        0xDD => 30, // ]
        0xDE => 39, // '
        _ => return None,
    };
    Some(cg)
}

/// 将 Win32 VK 转为 macOS `CGKeyCode`；不在映射表中的键码保持原值透传。
pub fn vk_to_cgkeycode(vk: i32) -> i32 {
    match vk_to_cgkeycode_opt(vk) {
        Some(cg) => cg,
        None => {
            log::debug!("vk_to_cgkeycode: unmapped keycode {vk} (0x{vk:X}), passing through");
            vk
        }
    }
}

/// 判断窗口标题是否匹配《星布谷地》/ Petit Planet。
pub fn is_macos_game_title(title: &str) -> bool {
    let trimmed = title.trim();
    if trimmed == "星布谷地" {
        return true;
    }
    if let Some(rest) = trimmed.strip_prefix("Petit") {
        let rest_trimmed = rest.trim_start();
        return rest_trimmed == "Planet";
    }
    false
}

/// 过滤 Wine/MacGacha 启动期无标题或小尺寸占位假窗口（如 0×0 / 500×500）。
///
/// 仅当已知有效尺寸（`has_bounds == true`）时按尺寸过滤；未拿到尺寸时只过滤空标题且无匹配类名的窗口。
pub fn is_dummy_wine_window(
    class_name: &str,
    window_name: &str,
    width: i32,
    height: i32,
    has_bounds: bool,
) -> bool {
    let title_empty = window_name.trim().is_empty();
    let title_is_game = is_macos_game_title(window_name);
    if has_bounds && (width < 640 || height < 360) && !title_is_game {
        if title_empty || class_name.starts_with(GAME_BUNDLE_PREFIX) {
            return true;
        }
    }
    false
}

/// macOS 桌面窗口排序优先级：优先展示 `com.lo7ted.macgacha.game.petit-planet-cn`（`星布谷地`）与更大面积窗口。
pub fn macos_window_priority(
    class_name: &str,
    window_name: &str,
    width: i32,
    height: i32,
) -> (u8, i64) {
    let mut score: u8 = 0;
    if class_name == GAME_BUNDLE_ID {
        score = score.saturating_add(100);
    } else if class_name.starts_with(GAME_BUNDLE_PREFIX) {
        score = score.saturating_add(50);
    }
    if is_macos_game_title(window_name) {
        score = score.saturating_add(20);
    }
    if width >= 640 && height >= 360 {
        score = score.saturating_add(10);
    }
    let area = (width.max(0) as i64).saturating_mul(height.max(0) as i64);
    (score, area)
}

/// 当可执行文件位于 `<App>.app/Contents/MacOS/<bin>` 时，解析同包下的 `Contents/Resources/` 目录。
pub fn resolve_macos_bundle_resources_dir(exe_path: &Path) -> Option<PathBuf> {
    let macos_dir = exe_path.parent()?;
    if macos_dir.file_name().and_then(|n| n.to_str()) != Some("MacOS") {
        return None;
    }
    let contents_dir = macos_dir.parent()?;
    let resources_dir = contents_dir.join("Resources");
    if resources_dir.is_dir() {
        Some(resources_dir)
    } else {
        None
    }
}

/// 在 macOS 上把 Windows 风格的 `./python/python.exe`（或内置 Python 入口）自动解析到
/// `.app/Contents/Resources/python/bin/python3`（若不存在则回退到系统 `python3`）。
pub fn resolve_macos_python_exec(child_exec: &str, cwd: &Path) -> Option<PathBuf> {
    let trimmed = child_exec.trim();
    if trimmed.is_empty() {
        return None;
    }
    let normalized_slashes = trimmed.replace('\\', "/");
    let lower = normalized_slashes.to_ascii_lowercase();
    let file_name = lower.rsplit('/').next().unwrap_or(&lower);
    let is_windows_python = file_name.starts_with("python") && file_name.ends_with(".exe");
    let is_bundled_unix_python =
        lower == "./python/bin/python3" || lower == "python/bin/python3";

    if !is_windows_python && !is_bundled_unix_python {
        return None;
    }

    for rel in [
        "python/bin/python3",
        "python/bin/python3.12",
        "python/python3",
    ] {
        let candidate = cwd.join(rel);
        if candidate.is_file() {
            return Some(candidate);
        }
    }

    Some(PathBuf::from("python3"))
}

/// 判断给定解释器路径是否位于当前应用目录内嵌的 `python/` 运行时中。
pub fn is_bundled_python_exec(exec_path: &Path, cwd: &Path) -> bool {
    exec_path.starts_with(cwd.join("python"))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;
    use std::time::{SystemTime, UNIX_EPOCH};

    fn make_temp_dir(label: &str) -> PathBuf {
        let nanos = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let dir = std::env::temp_dir().join(format!(
            "maapetit_macos_test_{}_{}_{}",
            label,
            std::process::id(),
            nanos
        ));
        fs::create_dir_all(&dir).unwrap();
        dir
    }

    #[test]
    fn titlebar_height_matches_macgacha_measurements() {
        assert_eq!(compute_titlebar_height_pure(1920, 1112), 32);
        assert_eq!(compute_titlebar_height_pure(1920, 1080), 0);
        assert_eq!(compute_titlebar_height_pure(1280, 752), 32);
        assert_eq!(compute_titlebar_height_pure(1280, 720), 0);
        assert_eq!(compute_titlebar_height_pure(2560, 1472), 32);
        assert_eq!(compute_titlebar_height_pure(0, 1112), 0);
        assert_eq!(compute_titlebar_height_pure(1920, 0), 0);
    }

    #[test]
    fn top_crop_slice_computes_exact_bgr_byte_offset() {
        // CV_8UC3 = 16 -> 3 bytes per pixel; 32 rows * 1920 px * 3 bytes = 184_320
        assert_eq!(
            compute_top_crop_slice(1920, 1112, 16, 32),
            Some((32 * 1920 * 3, 1080))
        );
        // CV_8UC4 = 24 -> 4 bytes per pixel
        assert_eq!(
            compute_top_crop_slice(1920, 1112, 24, 32),
            Some((32 * 1920 * 4, 1080))
        );
        assert_eq!(compute_top_crop_slice(1920, 1080, 16, 0), Some((0, 1080)));
        assert_eq!(compute_top_crop_slice(1920, 32, 16, 32), None);
        assert_eq!(compute_top_crop_slice(0, 1080, 16, 32), None);
    }

    #[test]
    fn vk_to_cgkeycode_matches_agent_platform_macos_table() {
        // Core keys verified on M6 / MacGacha Wine 11.22
        assert_eq!(vk_to_cgkeycode_opt(0x1B), Some(53)); // Esc
        assert_eq!(vk_to_cgkeycode_opt(0x57), Some(13)); // W
        assert_eq!(vk_to_cgkeycode_opt(0x41), Some(0));  // A
        assert_eq!(vk_to_cgkeycode_opt(0x53), Some(1));  // S
        assert_eq!(vk_to_cgkeycode_opt(0x44), Some(2));  // D
        assert_eq!(vk_to_cgkeycode_opt(0x45), Some(14)); // E
        assert_eq!(vk_to_cgkeycode_opt(0x46), Some(3));  // F
        assert_eq!(vk_to_cgkeycode_opt(0x52), Some(15)); // R
        assert_eq!(vk_to_cgkeycode_opt(0x51), Some(12)); // Q
        assert_eq!(vk_to_cgkeycode_opt(0x43), Some(8));  // C
        assert_eq!(vk_to_cgkeycode_opt(0x4C), Some(37)); // L
        assert_eq!(vk_to_cgkeycode_opt(0x4B), Some(40)); // K
        assert_eq!(vk_to_cgkeycode_opt(0x4D), Some(46)); // M
        assert_eq!(vk_to_cgkeycode_opt(0x5A), Some(6));  // Z
        assert_eq!(vk_to_cgkeycode_opt(0x20), Some(49)); // Space
        assert_eq!(vk_to_cgkeycode_opt(0x09), Some(48)); // Tab
        assert_eq!(vk_to_cgkeycode_opt(0x0D), Some(36)); // Return
        assert_eq!(vk_to_cgkeycode_opt(0x12), Some(58)); // Alt/Option
        assert_eq!(vk_to_cgkeycode_opt(0x70), Some(122)); // F1
        assert_eq!(vk_to_cgkeycode_opt(0x7B), Some(111)); // F12
        // Unmapped code passes through safely
        assert_eq!(vk_to_cgkeycode(999), 999);
    }

    #[test]
    fn filters_dummy_wine_windows_and_prioritizes_game() {
        assert!(is_dummy_wine_window(GAME_BUNDLE_ID, "", 500, 500, true));
        assert!(is_dummy_wine_window(GAME_BUNDLE_ID, "", 0, 0, true));
        assert!(is_dummy_wine_window("other.app", "   ", 100, 100, true));
        assert!(!is_dummy_wine_window(
            GAME_BUNDLE_ID,
            "星布谷地",
            1920,
            1112,
            true
        ));
        assert!(!is_dummy_wine_window(
            GAME_BUNDLE_ID,
            "Petit Planet",
            1920,
            1112,
            true
        ));

        let game_prio = macos_window_priority(GAME_BUNDLE_ID, "星布谷地", 1920, 1112);
        let other_prio = macos_window_priority("com.apple.Terminal", "zsh", 1920, 1112);
        assert!(game_prio > other_prio);
    }

    #[test]
    fn resolves_macos_app_bundle_resources_directory() {
        let root = make_temp_dir("bundle");
        let app_contents = root.join("MaaPetit.app").join("Contents");
        let macos_dir = app_contents.join("MacOS");
        let res_dir = app_contents.join("Resources");
        fs::create_dir_all(&macos_dir).unwrap();
        fs::create_dir_all(&res_dir).unwrap();

        let exe = macos_dir.join("MaaPetit");
        assert_eq!(resolve_macos_bundle_resources_dir(&exe), Some(res_dir));

        let standalone = root.join("bin").join("MaaPetit");
        assert_eq!(resolve_macos_bundle_resources_dir(&standalone), None);

        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn resolves_windows_python_exec_to_bundled_macos_python3() {
        let cwd = make_temp_dir("pyexec");
        // Without bundled python -> falls back to system python3
        assert_eq!(
            resolve_macos_python_exec("./python/python.exe", &cwd),
            Some(PathBuf::from("python3"))
        );

        // With bundled python/bin/python3 -> prefers bundled binary
        let bundled = cwd.join("python").join("bin").join("python3");
        fs::create_dir_all(bundled.parent().unwrap()).unwrap();
        fs::write(&bundled, b"#!/bin/sh\n").unwrap();
        assert_eq!(
            resolve_macos_python_exec("./python/python.exe", &cwd),
            Some(bundled.clone())
        );
        assert!(is_bundled_python_exec(&bundled, &cwd));

        // Non-python executables remain untouched
        assert_eq!(resolve_macos_python_exec("./tools/helper", &cwd), None);

        let _ = fs::remove_dir_all(&cwd);
    }
}
