#!/usr/bin/env bash
# MaaPetit Linux 开发辅助脚本：编译检查、debug 构建、组装运行目录并启动客户端。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CLIENT_DIR="$ROOT/client"
TAURI_DIR="$CLIENT_DIR/src-tauri"
RUN_DIR="$ROOT/.build/linux-dev"
ACTION="${1:-check}"
PNPM="$ROOT/.build/build-tools/node_modules/.bin/pnpm"

fail() {
    printf 'error: %s\n' "$*" >&2
    exit 1
}

ensure_pnpm() {
    command -v node >/dev/null 2>&1 || fail "未找到 Node.js；请安装 .node-version 中的版本"
    command -v npm >/dev/null 2>&1 || fail "未找到 npm"

    local expected_node expected_pnpm actual_node
    expected_node="$(tr -d '[:space:]' < "$ROOT/.node-version")"
    expected_pnpm="$(node -e '
const fs = require("fs");
const pkg = JSON.parse(fs.readFileSync(process.argv[1], "utf8"));
const match = /^pnpm@([0-9]+\.[0-9]+\.[0-9]+)/.exec(pkg.packageManager || "");
if (!match) process.exit(1);
process.stdout.write(match[1]);
' "$CLIENT_DIR/package.json")"

    actual_node="$(node --version)"
    if [[ "$actual_node" != "v$expected_node" ]]; then
        printf 'warning: Node %s 与锁定的 v%s 不一致；本地调试可继续，发版构建必须使用锁定版本\n' \
            "$actual_node" "$expected_node" >&2
    fi

    if [[ ! -x "$PNPM" ]] || [[ "$("$PNPM" --version 2>/dev/null || true)" != "$expected_pnpm" ]]; then
        mkdir -p "$ROOT/.build/build-tools" "$ROOT/.build/npm-cache"
        npm install --prefix "$ROOT/.build/build-tools" --cache "$ROOT/.build/npm-cache" \
            --no-save --no-package-lock --ignore-scripts --no-audit --no-fund \
            "pnpm@$expected_pnpm" >/dev/null
    fi
    export PATH="$(dirname "$PNPM"):$PATH"
}

run_pnpm() {
    (cd "$CLIENT_DIR" && "$PNPM" "$@")
}

check_system_libs() {
    command -v pkg-config >/dev/null 2>&1 || fail "未找到 pkg-config（安装方式见 docs/zh-cn/develop/build.md）"
    local missing=()
    for pc in webkit2gtk-4.1 javascriptcoregtk-4.1 gtk+-3.0 libsoup-3.0 librsvg-2.0 openssl; do
        pkg-config --exists "$pc" || missing+=("$pc")
    done
    if ! pkg-config --exists appindicator3-0.1 \
        && ! pkg-config --exists ayatana-appindicator3-0.1; then
        missing+=("appindicator3-0.1/ayatana-appindicator3-0.1")
    fi
    if (( ${#missing[@]} > 0 )); then
        fail "缺少 Tauri Linux 构建依赖：${missing[*]}（安装方式见 docs/zh-cn/develop/build.md）"
    fi
}

install_and_build_frontend() {
    run_pnpm install --frozen-lockfile
    run_pnpm run build
}

case "$ACTION" in
    check)
        check_system_libs
        ensure_pnpm
        install_and_build_frontend
        (cd "$TAURI_DIR" && cargo check --locked)
        ;;
    build)
        check_system_libs
        ensure_pnpm
        run_pnpm install --frozen-lockfile
        run_pnpm exec tauri build --no-bundle --debug -- --locked
        ;;
    run)
        PROFILE="${2:-}"
        RELEASE_BIN="$TAURI_DIR/target/release/mxu"
        DEBUG_BIN="$TAURI_DIR/target/debug/mxu"
        case "$PROFILE" in
            "")
                if [[ -x "$RELEASE_BIN" ]] && [[ -x "$DEBUG_BIN" ]]; then
                    if [[ "$DEBUG_BIN" -nt "$RELEASE_BIN" ]]; then
                        BINARY="$DEBUG_BIN"
                    else
                        BINARY="$RELEASE_BIN"
                    fi
                elif [[ -x "$DEBUG_BIN" ]]; then
                    BINARY="$DEBUG_BIN"
                elif [[ -x "$RELEASE_BIN" ]]; then
                    BINARY="$RELEASE_BIN"
                else
                    fail "未找到客户端二进制；先运行 scripts/linux-dev.sh build 或 pnpm --dir client run build:app"
                fi
                ;;
            debug)
                BINARY="$DEBUG_BIN"
                [[ -x "$BINARY" ]] || fail "未找到 debug 客户端二进制；先运行 scripts/linux-dev.sh build"
                ;;
            release)
                BINARY="$RELEASE_BIN"
                [[ -x "$BINARY" ]] || fail "未找到 release 客户端二进制；先运行 pnpm --dir client run build:app"
                ;;
            *)
                fail "用法：$0 {check|build|run [debug|release]}"
                ;;
        esac
        [[ -n "${MAAFW_LINUX_DIR:-}" ]] || fail "请用 MAAFW_LINUX_DIR 指向 MAA-linux-x86_64-v5.14.2 的解压目录"
        [[ -d "$MAAFW_LINUX_DIR" ]] || fail "MAAFW_LINUX_DIR 不存在：$MAAFW_LINUX_DIR"

        LIB="$(find "$MAAFW_LINUX_DIR" \( -type f -o -type l \) -name 'libMaaFramework.so' -print -quit)"
        [[ -n "$LIB" ]] || fail "在 MAAFW_LINUX_DIR 中未找到 libMaaFramework.so"
        LIB_DIR="$(dirname "$LIB")"
        rm -rf "$RUN_DIR/maafw"
        mkdir -p "$RUN_DIR/maafw"
        cp -a "$LIB_DIR"/*.so* "$RUN_DIR/maafw/"

        SO_DIRS="$(find "$MAAFW_LINUX_DIR" -name '*.so*' -printf '%h\n' | sort -u | paste -sd: -)"

        printf 'info: launching %s\n' "$BINARY" >&2
        cp -f "$BINARY" "$RUN_DIR/mxu"
        chmod +x "$RUN_DIR/mxu"
        for entry in interface.json options tasks resource agent ai; do
            if [[ -e "$ROOT/$entry" ]]; then
                ln -sfn "$ROOT/$entry" "$RUN_DIR/$entry"
            fi
        done

        export MAAPETIT_DEV_HOME="$RUN_DIR"
        export MAAFW_BINARY_PATH="$RUN_DIR/maafw"
        export LD_LIBRARY_PATH="$RUN_DIR/maafw${SO_DIRS:+:$SO_DIRS}${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
        if [[ -z "${MAAPETIT_PYTHON:-}" ]] && [[ -x "$ROOT/.venv/bin/python3" ]]; then
            export MAAPETIT_PYTHON="$ROOT/.venv/bin/python3"
        fi
        printf 'info: agent Python: %s\n' "${MAAPETIT_PYTHON:-python3 (PATH)}" >&2
        cd "$RUN_DIR"
        exec "$RUN_DIR/mxu"
        ;;
    *)
        fail "用法：$0 {check|build|run [debug|release]}"
        ;;
esac
