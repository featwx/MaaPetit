# Build & Packaging

This guide covers setting up a Windows x64 build machine, compiling the Tauri desktop client, assembling the locked Python + MaaFramework runtime, and syncing binaries locally.

## Build Environment Requirements

- **Operating System**: Windows 10 or Windows 11 x64.
- **Node.js**: `24.13.0` (pinned in `.node-version`; `scripts/build.ps1` aborts on version mismatch).
- **pnpm**: `10.28.0` (pinned in `client/package.json` under `packageManager`). You do not need global `pnpm`; `scripts/build.ps1` installs the exact version via `npm` into `.build/build-tools/` and reuses it on subsequent runs. Frontend installs run with `--frozen-lockfile` against `client/pnpm-lock.yaml`.
- **Rust**: `1.99.0` on the `x86_64-pc-windows-msvc` toolchain (pinned in `rust-toolchain.toml`). Cargo builds use `client/src-tauri/Cargo.lock` with `--locked`. If a project-local toolchain exists at `.build/cargo/bin/cargo.exe`, `scripts/build.ps1` uses `.build/cargo` and `.build/rustup` temporarily without mutating your system `PATH`.
- **Visual Studio C++ Tools**: Visual Studio 2022 or Build Tools for Visual Studio 2022 with the **Desktop development with C++** workload and Windows 10/11 SDK installed.
  - Note: The HDR D3D11 Compute Shader (`client/src-tauri/src/hdr/hdr_tonemap.hlsl`, `cs_5_0`) is compiled at runtime by dynamically loading Windows' built-in `d3dcompiler_47.dll`. Build hosts do **not** need external `fxc.exe` or `dxc.exe` binaries on `PATH`, and no shader-compiler crates are added to `Cargo.lock`.
- **Python & uv**: [uv](https://docs.astral.sh/uv/) (automatically provisions CPython `3.12.10` from `.python-version` and installs locked wheels from `uv.lock`), or Python `>= 3.11` with `uv` on `PATH` when assembling runtimes. The packaged release embeds standalone CPython `3.12.10`.
- **Shell & Network**: PowerShell (`pwsh` 7+ or Windows PowerShell) and HTTPS access to `npmjs.org`, `crates.io`, `pypi.org` (`files.pythonhosted.org`), `python.org`, and `github.com`.

## Linux Development & Runtime (Experimental)

Linux supports compiling and running the Tauri 2 (`WebKitGTK`) desktop client, connecting Linux controllers, and executing Python Agent tasks. Linux release archives and CI packaging are not yet generated, and `scripts/build.ps1` for Windows remains unchanged.

### System dependencies

Build-time dependencies (Tauri / WebKitGTK):

Fedora:

```bash
sudo dnf install webkit2gtk4.1-devel gtk3-devel libappindicator-gtk3-devel \
  librsvg2-devel openssl-devel libsoup3-devel \
  pkgconf-pkg-config gcc gcc-c++ make perl
```

Debian/Ubuntu:

```bash
sudo apt install libwebkit2gtk-4.1-dev libayatana-appindicator3-dev librsvg2-dev \
  libssl-dev libsoup-3.0-dev build-essential pkg-config
```

Arch:

```bash
sudo pacman -S webkit2gtk-4.1 libappindicator-gtk3 librsvg openssl libsoup3 base-devel
```

Runtime dependencies and tools:

- **Linux controller libraries**: PipeWire (`libpipewire-0.3`), `libei` (Gamescope input), and `dbus` (`xdg-desktop-portal` ScreenCast). For `Portal + UInput`, the current user also needs read/write access to `/dev/uinput`.
- **Rust**: `1.99.0` pinned by root `rust-toolchain.toml`; the first `cargo` invocation also installs the Windows target listed under `targets`, which is expected.
- **Node.js / pnpm**: Node.js `24.13.0` (`.node-version`) and pnpm `10.28.0` (`packageManager` in `client/package.json`). `scripts/linux-dev.sh` installs pnpm into `.build/build-tools/` without touching your global environment; other Node versions work for local debugging, but release builds must use the pinned version.
- **Python runtime (recommended: `uv`)**: Run `uv sync` at the repository root to create `.venv/` with CPython `3.12.10` (`.python-version`) and locked dependencies (`uv.lock`).
- **MaaFramework `5.14.2` Linux x86_64**:
  `https://github.com/MaaXYZ/MaaFramework/releases/download/v5.14.2/MAA-linux-x86_64-v5.14.2.zip`
  SHA-256: `638d61b914861f9cb7b500fe3fcc3232f552421fe5f0f65d7e88352c929a7706`. Point `MAAFW_LINUX_DIR` at the directory you extracted it to.

### Commands

```bash
# 1. Provision Python 3.12 runtime (.venv/)
uv sync

# 2. Compile check: frontend tsc/vite + Rust cargo check
scripts/linux-dev.sh check

# 3. Compile the debug client (client/src-tauri/target/debug/mxu, with embedded frontend dist)
scripts/linux-dev.sh build

# 4. Assemble .build/linux-dev/ and launch (picks newer of debug/release, or pass debug|release)
MAAFW_LINUX_DIR=/path/to/MAA-linux-x86_64-v5.14.2 scripts/linux-dev.sh run
```

`run` does not require Node.js or pnpm:

- Copies the selected client binary to `.build/linux-dev/mxu`, copies all `.so*` files from `libMaaFramework.so`'s directory (including `libMaaToolkit.so`, `libMaaAgentClient.so`, `libMaaLinuxControlUnit.so`, `libonnxruntime.so.1`, and runtime dependencies) into `.build/linux-dev/maafw/`, and symlinks the repository's `interface.json`, `options/`, `tasks/`, `resource/`, `agent/`, and `ai/`.
- Automatically exports `MAAFW_BINARY_PATH=.build/linux-dev/maafw`. When `MAAPETIT_PYTHON` is unset and `.venv/bin/python3` exists, it also exports `MAAPETIT_PYTHON` automatically (you can override it manually; otherwise the Rust host probes `cwd/python/bin/python3`, `.venv`, and `python3` on `PATH`).
- Writes configuration and logs into `.build/linux-dev/config/` and `.build/linux-dev/debug/`, keeping the repository root clean.

A release-grade Tauri build (without an installer) uses the same entry point as Windows:

```bash
# Run scripts/linux-dev.sh check first so pnpm 10.28.0 exists in .build/build-tools
export PATH="$PWD/.build/build-tools/node_modules/.bin:$PATH"
pnpm --dir client install --frozen-lockfile
pnpm --dir client run build:app
```

The output is `client/src-tauri/target/release/mxu`.

### Known limitations and troubleshooting

- No Linux release packages are produced yet; `Start Game` and `Close Game` remain Windows-only and are hidden in Linux task lists.
- GNOME hides tray icons by default; install and enable the AppIndicator/KStatusNotifierItem extension. A failed tray init is only logged and does not affect the main window.
- If WebKitGTK shows a blank window under Wayland, retry with `WEBKIT_DISABLE_DMABUF_RENDERER=1 MAAFW_LINUX_DIR=... scripts/linux-dev.sh run`.
- If `libMaaFramework.so` is present on disk but fails to load (`dlopen`), verify the `MAAFW_LINUX_DIR` extraction is complete; the UI itself still opens. However, in release builds, if `libMaaFramework.so` is missing altogether, the install-integrity check displays a blocking modal.
- A bare `cargo build --release` or `cargo build` still points the webview at the Vite dev server (the window shows `Could not connect to localhost:1420`); use `scripts/linux-dev.sh build` (which runs `tauri build --no-bundle --debug`) or `pnpm --dir client run build:app` (`tauri build --no-bundle`) for release builds.
- Fedora 45 and newer ship OpenSSL 4.0, while `openssl-sys 0.9.111` (pulled in through `native-tls` and pinned by `Cargo.lock`) only supports up to OpenSSL 3.x, so `cargo check` aborts inside that dependency's build script. Build on a distribution with OpenSSL 3.x (Fedora 44 and Debian 13 are verified), or adjust the local OpenSSL 3.x compatibility toolchain as needed.
- For controller selection, wrapping Flatpak launchers in host `gamescope`, and Portal permissions, see [Connection, Display & HDR](../manual/connection.md#linux-gnome-wayland-connection--verification) and [FAQ & Troubleshooting](../manual/faq.md#linux-gnome-wayland-troubleshooting).

## Building From a Clean Checkout

Run `scripts/build.ps1` from the repository root:

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File scripts/build.ps1 -Action Package
```

`Package` is the default `-Action`. It executes the full pipeline in order:

1. Verifies host Python `>= 3.11` and runs `python scripts/release.py check` (lockfiles, three-file client version parity, OCR model byte sizes and SHA-256 hashes, `interface.json` imports/locales, JSON syntax, Python `compile()` syntax, and GitHub `< 100 MiB` file limit).
2. Verifies Node `v24.13.0`, bootstraps `pnpm@10.28.0` into `.build/build-tools/`, runs `pnpm install --frozen-lockfile`, and compiles the frontend (`client/dist`) plus Tauri release executable (`client/src-tauri/target/release/mxu.exe`) via `pnpm build:app`.
3. Downloads CPython `3.12.10` and MaaFramework SDK `5.14.2` into `.build/downloads/` (SHA-256 verified against `build/runtime.lock.json`) and installs the 6 locked Windows x64 wheels into the embedded runtime via `uv export --frozen --no-default-groups` + `uv pip install --target --require-hashes`.
4. Assembles a clean runtime staging tree, generates `maafw/integrity.json`, collects third-party npm and Cargo dependency licenses, and runs two isolated embedded-Python verification subprocesses (MaaFramework CPU bundle load + `agent/main.py` custom action/recognition registration).
5. Emits release archives, optional installer and checksums under `artifacts/` (where `{version}` comes from `interface.json`):
   - `artifacts/MaaPetit-v{version}-win-x86_64.zip`: portable Windows x64 runtime package.
   - `artifacts/MaaPetit-v{version}-source.zip`: corresponding public source tree and build scripts.
   - `artifacts/MaaPetit-v{version}-SHA256SUMS.txt`: SHA-256 checksums for the archives above.

## Partial Build Actions & Local Client Sync

`scripts/build.ps1` accepts five `-Action` values plus optional tool paths:

| Command | What It Runs |
| --- | --- |
| `python scripts/release.py check` (or `-Action Check`) | Fast static check of manifests, lockfiles, three client versions, OCR hashes, JSON, and Python syntax |
| `pwsh -NoProfile -File scripts/build.ps1 -Action Runtime` | Prepares and verifies a standalone runtime under `.build/runtime-<guid>/` without compiling the Rust/React client |
| `pwsh -NoProfile -File scripts/build.ps1 -Action Build` | Compiles `client/dist` and `client/src-tauri/target/release/mxu.exe` without assembling release zip archives |
| `pwsh -NoProfile -File scripts/build.ps1 -Action Local` | Compiles the desktop client, backs up root `MaaPetit.exe`, replaces it with `mxu.exe`, and verifies SHA-256 |
| `pwsh -NoProfile -File scripts/build.ps1 -Action Package` | Full client build + runtime assembly + `artifacts/` zip and checksum packaging |

Optional parameters on `scripts/build.ps1`:

- `-ClientCache <dir>` and `-SaveClientCache <dir>`: reuse or save prebuilt desktop client outputs (`scripts/release.py check-client-cache`) when `client/`, `.node-version`, and `rust-toolchain.toml` have not changed.
- `-PnpmStore <dir>`: override pnpm's content-addressable store directory (used by CI caching under `.build/pnpm-store`).

### How `-Action Local` Protects Your Working Binary

When updating a local `MaaPetit.exe` at the repository root:

1. Close `MaaPetit.exe` before syncing. If a running process is detected, `Update-LocalClient` aborts after compilation and leaves `client/src-tauri/target/release/mxu.exe` ready for a rerun.
2. `Update-LocalClient` checks that `mxu.exe`'s PE `ProductVersion` matches `client/package.json`.
3. If root `MaaPetit.exe` already has the exact same SHA-256 hash, replacement is skipped.
4. Otherwise the previous `MaaPetit.exe` is backed up to `.build/client-backups/<yyyyMMdd-HHmmss>-<guid>/MaaPetit.exe`, replaced, and re-hashed to confirm byte-for-byte integrity.

### Version Alignment Rules

- **Application & resource version**: `version` in `interface.json`.
- **Desktop client version**: declared in `client/package.json`, `client/src-tauri/Cargo.toml`, and `client/src-tauri/tauri.conf.json`. All three files must carry the exact same version string or `scripts/release.py check` fails immediately.

## Locked Runtime Dependencies & Models

### `build/runtime.lock.json` & `uv.lock`

`build/runtime.lock.json` stores only the SHA-256 digests for the two non-PyPI Windows x64 archives (their versions and URLs are derived from `.python-version` and `uv.lock`, avoiding duplicate version declarations):

- **Embedded CPython** (`python_embed_sha256`): `python-{version}-embed-amd64.zip` from `.python-version`, configured with `python312._pth` enabling `Lib/site-packages` and `import site`.
- **MaaFramework SDK** (`maafw_sdk_sha256`): `MAA-win-x86_64-v{version}.zip` from `uv.lock`'s `maafw` package, extracting `bin/*.dll` into `maafw/`, `share/MaaAgentBinary/*` into `maafw/MaaAgentBinary/`, and `LICENSE.md` to `licenses/MaaFramework-LGPL-3.0.md`.

`pyproject.toml` and `uv.lock` are the single source of truth for Python dependencies (6 runtime packages under `[project].dependencies`; release/dev tools such as `pillow` stay isolated in `[dependency-groups]` and never enter the shipped runtime):

- `maafw==5.14.2` (duplicate `maa/bin/` DLLs removed in favor of `maafw/`)
- `MaaAgentBinary==1.0.1`
- `numpy==1.26.4`
- `opencv-python==4.10.0.84`
- `scipy==1.13.1`
- `StrEnum==0.4.15`

`scripts/release.py` exports the locked runtime dependencies with `uv export --frozen --no-default-groups` and installs verified binary wheels directly into `python/Lib/site-packages` with `uv pip install --target --require-hashes --only-binary :all:`, so the embedded Python runtime never installs or runs `pip`. During staging, `prepare()` also writes `maafw/integrity.json` (recording sizes and SHA-256 hashes of all `maafw/*.dll` files for client-side load-failure diagnostics) and copies `build/runtime.lock.json` to `runtime-manifest.json`.

### `build/resource-models.lock.json`

OCR assets in `resource/model/ocr/` (`det.onnx`, `rec.onnx`, `keys.txt`, PP-OCRv6 small from `MaaCommonAssets`) are checked against byte sizes and SHA-256 digests in `build/resource-models.lock.json`. If you update any OCR file, update `build/resource-models.lock.json` and `THIRD_PARTY_NOTICES.md` together.

## Build Caches, Licenses & Clean-Machine Prerequisites

- **Ignored build workspaces**: `.build/` (including `.build/downloads/`, `.build/runtime-*/`, `.build/build-tools/`, `.build/npm-cache/`, `.build/client-backups/`) and `artifacts/` are excluded by `.gitignore`. When a GitHub Actions build fails, `.build/npm-cache/_logs/*.log` is uploaded as the `MaaPetit-build-npm-logs` artifact (7-day retention).
- **Third-party license collection**: `collect_dependency_licenses()` walks installed packages under `client/node_modules/.pnpm` and compiled registry crates from `client/src-tauri/Cargo.lock` (via `CARGO_HOME/registry`), copying all `LICENSE*`, `LICENCE*`, `NOTICE*`, `COPYRIGHT*`, and `COPYING*` files into `licenses/dependencies/{npm,cargo}/` alongside Python, wheel, and MaaFramework notices.
- **Target user machine prerequisites**: Windows WebView2 uses the system-installed runtime (the client prompts and bootstraps installation if missing). End-user systems also require the Microsoft Visual C++ Redistributable (`vcruntime140` / `msvcp140`); final startup verification should be tested on a clean Windows environment, and actual task behavior must be verified inside the game.

## Public Source Scope & Licensing

`SOURCE_DIRS` (`agent`, `ai`, `client`, `resource`, `tasks`, `options`, `docs`, `build`, `scripts`, `tests`, `licenses`, `.github`) and `SOURCE_FILES` (`interface.json`, `.gitignore`, `.gitattributes`, `.node-version`, `.python-version`, `rust-toolchain.toml`, `pyproject.toml`, `uv.lock`, `README.md`, `README.en.md`, `CHANGELOG.md`, `THIRD_PARTY_NOTICES.md`, `LICENSE`, `LICENSE.md`) in `scripts/release.py` define the exact contents of `MaaPetit-v{version}-source.zip`.

Personal local AI editor files (such as `AGENTS*.md`, `CLAUDE*.md`, `GEMINI*.md`, `.claude/`, `.cursor/`, `.codex/`, `.mcp.json`) are stripped automatically by `is_local_helper()`, while `ai/` (the published user MCP assistant) is preserved.

MaaPetit source code is licensed under `AGPL-3.0-only` (root `LICENSE`), with upstream licenses stored under `licenses/` and `THIRD_PARTY_NOTICES.md`. Game assets and OCR models carry their own respective terms separate from the code license.

For automated GitHub Releases, incremental `.patch.zip` generation, and mirror synchronization, continue to [Testing, CI & Release](testing-and-ci.md).

## NSIS 3 Installer and Silent Updates

Use `./scripts/build.ps1 -Action Package -InstallerMode Required` to require NSIS 3. `Auto` (default) creates the installer when available and reports a skip otherwise; `Skip` creates archives only. The Python equivalent is `python scripts/release.py package --installer auto|required|skip`.

> Uninstall uses a static file whitelist generated at install time. Files added by later in-app ZIP or incremental updates may remain after uninstall; this avoids deleting user files outside the manifest.

To wrap an existing portable ZIP or staged directory, run `python scripts/release.py installer --input artifacts/MaaPetit-v<version>-win-x86_64.zip`. Compiler discovery checks `MAAPETIT_MAKENSIS`, PATH, `NSISDIR`, Program Files and `.build/nsis/*/makensis.exe`. No global software is installed. Windows 2022 CI uses `Auto`: it logs the compiler version and builds the setup package when NSIS is available, and skips that optional package otherwise. A generated setup executable is included in SHA256SUMS.

The Unicode NSIS wizard supports Simplified Chinese and English. It installs per user at `%LOCALAPPDATA%\Programs\MaaPetit`, rejecting drive roots, Temp, Program Files and Windows folders. Close MaaPetit before installing. Upgrades preserve `config/`, `cache/`, `logs/` and `debug/`. Uninstall keeps user data by default, including silent `/S` removal.

Background update checks are enabled by default every 30 minutes. Settings offer 15/30/60/360 minutes or disable automatic updates. The top bar shows a progress ring, then a download arrow. Only clicking the ready arrow while tasks are idle applies the update and restarts. In-app updates prefer the runtime ZIP and incremental patches over setup.exe. Release notes open in a centered dialog after an interactive upgrade launch, never on first install or unattended autostart.
