//! macOS CoreGraphics 窗口元数据探测（仅 macOS 编译）。
//!
//! 零额外 Cargo 依赖：直接链接系统 `CoreGraphics.framework` 与 `CoreFoundation.framework`，
//! 通过 `CGWindowListCopyWindowInfo` 获取窗口真实逻辑尺寸、标题、宿主名与可见状态，
//! 供窗口枚举过滤 Wine 无标题假窗口，以及在代理控制器创建时预填充标题栏高度。

use std::collections::HashMap;
use std::ffi::{c_char, c_void, CStr};

type CFTypeRef = *const c_void;
type CFArrayRef = *const c_void;
type CFDictionaryRef = *const c_void;
type CFStringRef = *const c_void;
type CFNumberRef = *const c_void;
type CFBooleanRef = *const c_void;
type CFIndex = isize;

const K_CF_STRING_ENCODING_UTF8: u32 = 0x0800_0100;
const K_CF_NUMBER_SINT32_TYPE: CFIndex = 3;
const K_CF_NUMBER_SINT64_TYPE: CFIndex = 4;

const K_CG_WINDOW_LIST_OPTION_ALL: u32 = 0;
const K_CG_WINDOW_LIST_OPTION_INCLUDING_WINDOW: u32 = 1 << 3;
const K_CG_WINDOW_LIST_EXCLUDE_DESKTOP_ELEMENTS: u32 = 1 << 4;
const K_CG_NULL_WINDOW_ID: u32 = 0;

#[repr(C)]
#[derive(Default, Clone, Copy)]
struct CGPoint {
    x: f64,
    y: f64,
}

#[repr(C)]
#[derive(Default, Clone, Copy)]
struct CGSize {
    width: f64,
    height: f64,
}

#[repr(C)]
#[derive(Default, Clone, Copy)]
struct CGRect {
    origin: CGPoint,
    size: CGSize,
}

#[link(name = "CoreGraphics", kind = "framework")]
extern "C" {
    static kCGWindowNumber: CFStringRef;
    static kCGWindowName: CFStringRef;
    static kCGWindowOwnerName: CFStringRef;
    static kCGWindowBounds: CFStringRef;
    static kCGWindowLayer: CFStringRef;
    static kCGWindowIsOnscreen: CFStringRef;

    fn CGWindowListCopyWindowInfo(option: u32, relative_to_window: u32) -> CFArrayRef;
    fn CGRectMakeWithDictionaryRepresentation(dict: CFDictionaryRef, rect: *mut CGRect) -> u8;
}

#[link(name = "CoreFoundation", kind = "framework")]
extern "C" {
    fn CFRelease(cf: CFTypeRef);
    fn CFGetTypeID(cf: CFTypeRef) -> usize;
    fn CFStringGetTypeID() -> usize;
    fn CFNumberGetTypeID() -> usize;
    fn CFDictionaryGetTypeID() -> usize;
    fn CFBooleanGetTypeID() -> usize;

    fn CFArrayGetCount(the_array: CFArrayRef) -> CFIndex;
    fn CFArrayGetValueAtIndex(the_array: CFArrayRef, idx: CFIndex) -> *const c_void;
    fn CFDictionaryGetValue(the_dict: CFDictionaryRef, key: *const c_void) -> *const c_void;
    fn CFStringGetCString(
        the_string: CFStringRef,
        buffer: *mut c_char,
        buffer_size: CFIndex,
        encoding: u32,
    ) -> u8;
    fn CFNumberGetValue(
        number: CFNumberRef,
        the_type: CFIndex,
        value_ptr: *mut c_void,
    ) -> u8;
    fn CFBooleanGetValue(boolean: CFBooleanRef) -> u8;
}

/// CoreGraphics 窗口实时元数据快照。
#[derive(Debug, Clone)]
pub struct MacOSWindowMeta {
    pub window_id: u32,
    pub owner_name: String,
    pub window_name: String,
    pub x: i32,
    pub y: i32,
    pub width: i32,
    pub height: i32,
    pub layer: i32,
    pub is_onscreen: bool,
}

unsafe fn cf_string_to_rust(val: CFTypeRef) -> Option<String> {
    if val.is_null() || CFGetTypeID(val) != CFStringGetTypeID() {
        return None;
    }
    let mut buf = [0u8; 1024];
    let ok = CFStringGetCString(
        val as CFStringRef,
        buf.as_mut_ptr() as *mut c_char,
        buf.len() as CFIndex,
        K_CF_STRING_ENCODING_UTF8,
    );
    if ok == 0 {
        return None;
    }
    Some(
        CStr::from_ptr(buf.as_ptr() as *const c_char)
            .to_string_lossy()
            .into_owned(),
    )
}

unsafe fn cf_number_to_i64(val: CFTypeRef) -> Option<i64> {
    if val.is_null() || CFGetTypeID(val) != CFNumberGetTypeID() {
        return None;
    }
    let mut out64: i64 = 0;
    if CFNumberGetValue(
        val as CFNumberRef,
        K_CF_NUMBER_SINT64_TYPE,
        &mut out64 as *mut i64 as *mut c_void,
    ) != 0
    {
        return Some(out64);
    }
    let mut out32: i32 = 0;
    if CFNumberGetValue(
        val as CFNumberRef,
        K_CF_NUMBER_SINT32_TYPE,
        &mut out32 as *mut i32 as *mut c_void,
    ) != 0
    {
        return Some(out32 as i64);
    }
    None
}

unsafe fn cf_bool_to_rust(val: CFTypeRef) -> Option<bool> {
    if val.is_null() || CFGetTypeID(val) != CFBooleanGetTypeID() {
        return None;
    }
    Some(CFBooleanGetValue(val as CFBooleanRef) != 0)
}

unsafe fn parse_window_dict(dict: CFDictionaryRef) -> Option<MacOSWindowMeta> {
    if dict.is_null() || CFGetTypeID(dict) != CFDictionaryGetTypeID() {
        return None;
    }
    let wid_raw = cf_number_to_i64(CFDictionaryGetValue(dict, kCGWindowNumber as *const c_void))?;
    let window_id = u32::try_from(wid_raw).ok()?;
    if window_id == 0 {
        return None;
    }

    let owner_name = cf_string_to_rust(CFDictionaryGetValue(
        dict,
        kCGWindowOwnerName as *const c_void,
    ))
    .unwrap_or_default();
    let window_name = cf_string_to_rust(CFDictionaryGetValue(
        dict,
        kCGWindowName as *const c_void,
    ))
    .unwrap_or_default();
    let layer = cf_number_to_i64(CFDictionaryGetValue(dict, kCGWindowLayer as *const c_void))
        .unwrap_or(0) as i32;
    let is_onscreen = cf_bool_to_rust(CFDictionaryGetValue(
        dict,
        kCGWindowIsOnscreen as *const c_void,
    ))
    .unwrap_or(true);

    let mut rect = CGRect::default();
    let bounds_val = CFDictionaryGetValue(dict, kCGWindowBounds as *const c_void);
    if !bounds_val.is_null() && CFGetTypeID(bounds_val) == CFDictionaryGetTypeID() {
        let _ = CGRectMakeWithDictionaryRepresentation(bounds_val as CFDictionaryRef, &mut rect);
    }

    Some(MacOSWindowMeta {
        window_id,
        owner_name,
        window_name,
        x: rect.origin.x.round() as i32,
        y: rect.origin.y.round() as i32,
        width: rect.size.width.round().max(0.0) as i32,
        height: rect.size.height.round().max(0.0) as i32,
        layer,
        is_onscreen,
    })
}

/// 枚举当前会话所有非桌面元素的 macOS 窗口元数据，按 `CGWindowID` 建索引。
pub fn query_all_windows() -> HashMap<u32, MacOSWindowMeta> {
    let mut map = HashMap::new();
    unsafe {
        let arr = CGWindowListCopyWindowInfo(
            K_CG_WINDOW_LIST_OPTION_ALL | K_CG_WINDOW_LIST_EXCLUDE_DESKTOP_ELEMENTS,
            K_CG_NULL_WINDOW_ID,
        );
        if arr.is_null() {
            return map;
        }
        let count = CFArrayGetCount(arr);
        for idx in 0..count {
            let item = CFArrayGetValueAtIndex(arr, idx) as CFDictionaryRef;
            if let Some(meta) = parse_window_dict(item) {
                map.insert(meta.window_id, meta);
            }
        }
        CFRelease(arr);
    }
    map
}

/// 查询单个 `CGWindowID` 的实时窗口元数据。
pub fn query_window(window_id: u32) -> Option<MacOSWindowMeta> {
    if window_id == 0 {
        return None;
    }
    unsafe {
        let arr = CGWindowListCopyWindowInfo(K_CG_WINDOW_LIST_OPTION_INCLUDING_WINDOW, window_id);
        if arr.is_null() {
            return None;
        }
        let result = if CFArrayGetCount(arr) > 0 {
            let item = CFArrayGetValueAtIndex(arr, 0) as CFDictionaryRef;
            parse_window_dict(item)
        } else {
            None
        };
        CFRelease(arr);
        result
    }
}
