# 本地构建与打包

本文说明 MaaPetit 在 Windows x64 下的开发环境准备、`scripts/build.ps1` 各构建动作、本机客户端热同步、锁定依赖与许可证打包规则。GitHub Actions 自动发版、增量补丁生成与多线路镜像同步流程见 [测试、CI 与发布](testing-and-ci.md)。

## 构建环境要求

- **操作系统**：Windows 10 / 11 x64。
- **Node.js**：固定为 **`24.13.0`**，版本记录在根目录 `.node-version` 中（`scripts/build.ps1` 会在编译前严格比对 `node --version`）。
- **pnpm**：固定为 **`10.28.0`**，由 `client/package.json` 的 `packageManager` 字段（含 SHA-512 校验串）锁定。构建脚本通过 `npm` 将该版本直接安装到 `.build/build-tools/` 并在后续构建中复用，无需全局手动安装；前端依赖安装强制启用 `--frozen-lockfile`（冻结 `client/pnpm-lock.yaml`）。
- **Rust**：固定为 **`1.99.0`**，由根目录 `rust-toolchain.toml` 锁定。安装 Rust 时须选择 `x86_64-pc-windows-msvc` 工具链；构建桌面端时强制使用 `Cargo.lock` 与 `--locked`。若仓库 `.build/cargo/bin/cargo.exe` 存在局部工具链，构建脚本会临时切换 `CARGO_HOME` 与 `RUSTUP_HOME` 至 `.build/` 下，运行结束后恢复原环境变量，不改动系统 `PATH`。
- **C++ 编译工具链**：Visual Studio 2022 或 Visual Studio Build Tools 2022，勾选「使用 C++ 的桌面开发」工作负载及 Windows 10/11 SDK。
- **Python 与 uv**：推荐安装 [uv](https://docs.astral.sh/uv/)（自动按 `.python-version` 准备 CPython **`3.12.10`** 并按 `uv.lock` 安装锁定依赖；组装运行包时由 `scripts/release.py` 调用 `uv` 安装 wheels）；打包产出的便携运行包自带独立下载的嵌入式 Python **`3.12.10`**。
- **终端与网络**：PowerShell（推荐使用 PowerShell 7 `pwsh`，也兼容系统自带的 `powershell`），并具备访问 `registry.npmjs.org`、`crates.io`、`files.pythonhosted.org`、`www.python.org` 与 `github.com` 的网络连接。

> [!TIP]
> HDR 截图模块的 `hdr_tonemap.hlsl`（`cs_5_0`）采用运行时通过 `libloading` 动态加载系统 `d3dcompiler_47.dll` 编译的方案，零新增 Rust crate，构建主机无需额外配置离线 `fxc.exe` 路径。

## Linux 开发与运行（实验性）

Linux 支持桌面客户端（Tauri 2 + WebKitGTK）、Linux 控制器连接与 Python Agent 任务执行；目前不生成 Linux 发行安装包，也不改动 Windows 默认构建链路与 `scripts/build.ps1`。

### 系统依赖

构建期系统依赖（Tauri / WebKitGTK）：

Fedora：

```bash
sudo dnf install webkit2gtk4.1-devel gtk3-devel libappindicator-gtk3-devel \
  librsvg2-devel openssl-devel libsoup3-devel \
  pkgconf-pkg-config gcc gcc-c++ make perl
```

Debian/Ubuntu：

```bash
sudo apt install libwebkit2gtk-4.1-dev libayatana-appindicator3-dev librsvg2-dev \
  libssl-dev libsoup-3.0-dev build-essential pkg-config
```

Arch：

```bash
sudo pacman -S webkit2gtk-4.1 libappindicator-gtk3 librsvg openssl libsoup3 base-devel
```

运行期依赖与工具：

- **Linux 控制器系统库**：PipeWire（`libpipewire-0.3`）、`libei`（Gamescope 输入）与 `dbus`（`xdg-desktop-portal` ScreenCast）；若使用 `Portal + UInput` 模式，当前用户还需具备 `/dev/uinput` 读写权限。
- **Rust**：`1.99.0`（由根目录 `rust-toolchain.toml` 锁定；首次执行 `cargo` 时会按文件中的 `targets` 额外安装 Windows target，属正常现象）。
- **Node.js / pnpm**：Node.js `24.13.0`（`.node-version`）与 pnpm `10.28.0`（`client/package.json` 的 `packageManager`）。`scripts/linux-dev.sh` 把 pnpm 安装到 `.build/build-tools/`，不修改全局环境；其他 Node 版本可用于本地调试，发版构建必须使用锁定版本。
- **Python 运行环境（推荐 `uv`）**：在仓库根目录运行 `uv sync`（按 `.python-version` `3.12.10` 与 `uv.lock` 创建 `.venv/` 并安装锁定依赖）。
- **MaaFramework `5.14.2` Linux x86_64**：
  `https://github.com/MaaXYZ/MaaFramework/releases/download/v5.14.2/MAA-linux-x86_64-v5.14.2.zip`
  SHA-256：`638d61b914861f9cb7b500fe3fcc3232f552421fe5f0f65d7e88352c929a7706`。解压后把目录路径传给 `MAAFW_LINUX_DIR`。

### 命令

```bash
# 1. 准备 Python 3.12 运行环境（创建 .venv/）
uv sync

# 2. 编译检查：前端 tsc/vite + Rust cargo check
scripts/linux-dev.sh check

# 3. 编译 debug 客户端（client/src-tauri/target/debug/mxu，内嵌前端静态资源）
scripts/linux-dev.sh build

# 4. 组装 .build/linux-dev/ 运行目录并启动（默认选用较新的 debug/release 产物，也可传 debug 或 release）
MAAFW_LINUX_DIR=/path/to/MAA-linux-x86_64-v5.14.2 scripts/linux-dev.sh run
```

`run` 不依赖 Node.js/pnpm：

- 会把选定的客户端二进制复制到 `.build/linux-dev/mxu`，把 `libMaaFramework.so` 所在目录的全部 `.so*`（含 `libMaaToolkit.so`、`libMaaAgentClient.so`、`libMaaLinuxControlUnit.so`、`libonnxruntime.so.1` 及运行依赖）复制到 `.build/linux-dev/maafw/`，并以符号链接挂载仓库的 `interface.json`、`options/`、`tasks/`、`resource/`、`agent/`、`ai/`。
- 会自动导出 `MAAFW_BINARY_PATH=.build/linux-dev/maafw`；若未预设 `MAAPETIT_PYTHON` 且存在仓库 `.venv/bin/python3`，会自动使用 `.venv/bin/python3`（也可手动设置 `MAAPETIT_PYTHON=/path/to/python3` 覆盖，未设置时后端会依次探测 `cwd/python/bin/python3`、`.venv` 与 `PATH` 中的 `python3`）。
- 配置与日志写入 `.build/linux-dev/config/` 与 `.build/linux-dev/debug/`，不污染仓库根目录。

发布级 Tauri 构建（不生成安装器）与 Windows 使用同一入口：

```bash
# 首次先运行 scripts/linux-dev.sh check，确保 .build/build-tools 中有 pnpm 10.28.0
export PATH="$PWD/.build/build-tools/node_modules/.bin:$PATH"
pnpm --dir client install --frozen-lockfile
pnpm --dir client run build:app
```

输出为 `client/src-tauri/target/release/mxu`。

### 已知限制与排错

- 当前暂不生成 Linux 正式发行压缩包或 CI 构建产物；`启动游戏` 与 `关闭游戏` 仅面向 Windows 端，在 Linux 任务列表中保持隐藏。
- GNOME 默认不显示托盘图标时，安装并启用 AppIndicator/KStatusNotifierItem 扩展；托盘初始化失败只记录日志，不影响主窗口。
- Wayland 下若 WebKitGTK 出现空白窗口，可用 `WEBKIT_DISABLE_DMABUF_RENDERER=1 MAAFW_LINUX_DIR=... scripts/linux-dev.sh run` 重试。
- 若 `libMaaFramework.so` 文件存在但日志显示 `dlopen` 加载失败，先确认 `MAAFW_LINUX_DIR` 解压完整；界面本身仍可打开。但在 release 构建下若缺失 `.build/linux-dev/maafw/libMaaFramework.so` 文件，启动完整性校验会弹出提示并阻止继续加载。
- 只运行 `cargo build --release` 或 `cargo build` 得到的是仍指向 Vite dev server 的调试版前端（窗口里显示 `Could not connect to localhost:1420`）；请使用 `scripts/linux-dev.sh build`（内部调用 `tauri build --no-bundle --debug`）或发布级构建 `pnpm --dir client run build:app`（即 `tauri build --no-bundle`）。
- Fedora 45 起系统 OpenSSL 升到 4.0，而 `Cargo.lock` 锁定的 `openssl-sys 0.9.111`（经 `native-tls` 引入）只支持到 OpenSSL 3.x，`cargo check` 会在该依赖的 build script 直接中止。请用 OpenSSL 3.x 的发行版构建（Fedora 44、Debian 13 等已验证），或在本地对应环境中按需调整 OpenSSL 3.x 兼容工具链。
- 控制器选型、Flatpak 启动器配合 Gamescope 包装以及 Portal 权限排错见[连接、画面与 HDR](../manual/connection.md#linuxgnome-wayland连接与验证)与[常见问题与排障](../manual/faq.md#linuxgnome-wayland常见问题)。

## 使用 `scripts/build.ps1` 构建

所有构建操作均在仓库根目录通过 `scripts/build.ps1` 驱动。

### 动作与参数总览

| 参数 | 可选值 / 默认值 | 用途 |
| --- | --- | --- |
| `-Action` | `Package`（默认）、`Check`、`Runtime`、`Build`、`Local` | 指定要执行的构建阶段 |
| `-ClientCache` | 默认空字符串 | `Package` 模式下若指定预编译客户端缓存目录且校验通过，则跳过前端与 Rust 编译直接组装运行包 |
| `-SaveClientCache` | 默认空字符串 | `Package` 编译成功后将桌面客户端二进制与许可证元数据写入指定缓存目录 |
| `-PnpmStore` | 默认空字符串 | 覆盖 `pnpm install --store-dir` 路径（相对路径基于仓库根目录解析，便于 CI 缓存） |

### 1. 从干净源码完整打包（`-Action Package`）

在仓库根目录运行：

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File scripts/build.ps1 -Action Package
```

脚本按顺序执行以下步骤：

1. 验证主机 Python 版本 `>= 3.11`，调用 `python scripts/release.py check` 核对源码清单、三端版本号、JSON/Python 语法与 OCR 模型 SHA-256。
2. 核对 Node.js `v24.13.0` 与 pnpm `10.28.0`，在 `client/` 下执行 `pnpm install --frozen-lockfile` 与 `pnpm build:app`（调用 `tauri build --no-bundle -- --locked`）。
3. 按 `build/runtime.lock.json` 从锁定地址下载嵌入式 Python `3.12.10` 与 MaaFramework SDK `5.14.2`（核对 SHA-256，缓存在 `.build/downloads/`），再通过 `uv export --frozen --no-default-groups` 与 `uv pip install --target --require-hashes` 将 6 个锁定 Windows x64 Python wheels 安装进嵌入式运行环境。
4. 组装临时运行环境目录 `.build/runtime-<随机GUID>/`，在真实内嵌 Python 下执行 Agent 模块导入与 MaaFramework 资源加载自检（`verify-runtime`），收集第三方依赖许可证。
5. 在 `artifacts/` 下产出运行包、源码包、可选传统安装包与校验清单：
   - `artifacts/MaaPetit-v<interface版本>-win-x86_64.zip`：开箱即用的 Windows x64 便携运行包。
   - `artifacts/MaaPetit-v<interface版本>-win-x86_64-setup.exe`：NSIS 3 传统安装向导（编译器可用时）。
   - `artifacts/MaaPetit-v<interface版本>-source.zip`：对应版本的完整公开源码与构建脚本包。
   - `artifacts/MaaPetit-v<interface版本>-SHA256SUMS.txt`：上述产物的 SHA-256 校验清单。

### 2. 仅校验源码与清单（`-Action Check`）

```powershell
python scripts/release.py check
# 或通过构建脚本调用：
pwsh -NoProfile -ExecutionPolicy Bypass -File scripts/build.ps1 -Action Check
```

用于提交前快速核对锁文件一致性、版本号、JSON 格式与 Python 编译语法，不下载依赖也不启动编译。

### 3. 仅准备并验证运行环境（`-Action Runtime`）

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File scripts/build.ps1 -Action Runtime
```

跳过 Node.js 与 Rust 客户端编译，仅下载展开 `.build/runtime-<随机GUID>/` 并执行 Python Agent 导入与 MaaFramework 资源加载验证，适合单独调试 Python 依赖或流水线资源问题。

### 4. 仅编译桌面客户端（`-Action Build`）

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File scripts/build.ps1 -Action Build
```

完成源码检查后编译前端（产物位于 `client/dist/`）与 Rust Tauri 可执行文件（产物位于 `client/src-tauri/target/release/mxu.exe`），不下载 Python 运行时也不生成压缩包。

### 5. 编译并同步本机桌面程序（`-Action Local`）

当你在本地解压了运行环境并直接在仓库根目录调试桌面程序时，运行：

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File scripts/build.ps1 -Action Local
```

`Local` 在完成客户端编译后会执行 `Update-LocalClient` 安全替换流程：

1. 读取编译产物 `client/src-tauri/target/release/mxu.exe` 的 PE 文件属性 `VersionInfo.ProductVersion`，确认与 `client/package.json` 的 `version` 完全一致；不一致则拒绝替换。
2. 检查系统中是否有正在运行的 `MaaPetit.exe` 进程；若客户端未关闭，立即报错停止并保留编译产物，提示先退出客户端再重跑。
3. 比对新产物与根目录现有 `MaaPetit.exe` 的 SHA-256；哈希相同时直接跳过。
4. 将旧版 `MaaPetit.exe` 备份至 `.build/client-backups/<yyyyMMdd-HHmmss-GUID>/MaaPetit.exe`，复制新程序覆盖根目录 `MaaPetit.exe`，并再次核对目标文件的 SHA-256。

同一批前端或 Rust 修改只需运行一次 `Local` 同步即可。单独运行 `pnpm --dir client run build` 仅更新 `client/dist/`，桌面可执行程序须通过 `Local` 更新。

## 版本号与目录隔离规范

- **双轨版本号**：应用项目版本定义在根目录 `interface.json` 的 `version` 字段（如 `0.1.19-beta.1`）；桌面客户端二进制版本定义在 `client/package.json`、`client/src-tauri/Cargo.toml` 和 `client/src-tauri/tauri.conf.json` 三处（如 `2.7.1-maapetit.17`），三个客户端文件中的版本号必须完全一致。
- **构建缓存与诊断日志**：`.build/` 与 `artifacts/` 均已列入 `.gitignore`。`scripts/release.py` 强制限制所有构建输出路径必须位于 `.build/` 或 `artifacts/` 的子目录内，防止污染源码树。构建工具的 npm 缓存及安装日志保存在 `.build/npm-cache/`，GitHub Actions 构建失败时会自动上传 `.build/npm-cache/_logs/*.log` 为 `MaaPetit-build-npm-logs` 附件（保留 7 天）供排障。

## 运行时依赖锁与模型锁

### Python 与 MaaFramework 锁定（`build/runtime.lock.json` 与 `uv.lock`）

`build/runtime.lock.json` 仅记录两个非 PyPI Windows x64 二进制压缩包的 SHA-256 校验值（版本号与下载地址分别由 `.python-version` 和 `uv.lock` 推导，避免重复声明版本号）：

- CPython 嵌入式包（`python_embed_sha256`）：按 `.python-version` 推导 `python-{version}-embed-amd64.zip`
- MaaFramework 原生 SDK（`maafw_sdk_sha256`）：按 `uv.lock` 中的 `maafw` 版本推导 `MAA-win-x86_64-v{version}.zip`

根目录 `pyproject.toml` 与 `uv.lock` 作为 Python 依赖的单一真源（`[project].dependencies` 仅包含 6 个运行时依赖，`pillow` 等发版/开发辅助依赖隔离在 `[dependency-groups]` 中，不会进入运行包）：

- `maafw==5.14.2`、`MaaAgentBinary==1.0.1`、`numpy==1.26.4`、`opencv-python==4.10.0.84`、`scipy==1.13.1`、`StrEnum==0.4.15`

`scripts/release.py` 在打包时执行 `uv export --frozen --no-default-groups` 并通过 `uv pip install --target --require-hashes --only-binary :all:` 直接将锁定 wheel 写入嵌入式 `python/Lib/site-packages`（同时移除与 `maafw/` 重复的 `maa/bin/` DLL），运行包内无需安装 `pip`，也无需在用户机器上联网拉取依赖。更新 Python 依赖时只需更新 `pyproject.toml` 并执行 `uv lock`；若升级 `maafw` 或 Python 版本，须同步更新 `.python-version` 与 `build/runtime.lock.json`。

### OCR 模型锁定（`build/resource-models.lock.json`）

`resource/model/ocr/` 下的 PP-OCRv6 small 模型（`det.onnx`、`rec.onnx`）与字符字典（`keys.txt`）取自 `MaaCommonAssets`，由 `build/resource-models.lock.json` 锁定精确字节大小和 SHA-256。更换或微调 OCR 模型时，须同步更新 `build/resource-models.lock.json` 的来源、大小、哈希值以及根目录 `THIRD_PARTY_NOTICES.md`。

## 许可证收集与目标机器环境

- **许可证自动归档**：打包脚本在生成运行包时，会完整保留嵌入式 Python 及各 wheel 自带的 `*.dist-info` 许可文件、MaaFramework SDK 许可证、`licenses/` 目录与 `THIRD_PARTY_NOTICES.md`，并自动扫描已安装的前端 npm 包以及本次构建用到的 Rust crates 许可文件，统一写入运行包的 `licenses/dependencies/` 目录及清单文件。
- **目标系统运行库**：桌面端复用 Windows 系统已安装的 Microsoft Edge WebView2 运行时（缺失时客户端启动会引导下载），并要求用户系统具备 Microsoft Visual C++ 2015-2022 Redistributable (x64)。`verify-runtime` 仅在构建机核对模块导入与资源加载，正式发版前仍应在干净的 Windows x64 环境中完成启动、连接和游戏内实机任务验收。

## 源码公开范围与开源许可

源码包（`*-source.zip`）完整收录 `agent/`、`ai/`、`client/`、`resource/`、`tasks/`、`options/`、`docs/`、`build/`、`scripts/`、`tests/`、`licenses/`、`.github/` 目录，以及根目录 `interface.json`、版本锁定文件、构建配置、说明文档和许可证文件。

- 运行 `python scripts/release.py check` 或打包流程时，脚本会自动排除 `node_modules`、`target`、`dist`、`__pycache__` 等生成物，并按 `LOCAL_HELPER_PATTERNS` 过滤开发者个人本地 AI 工具目录或临时规则文件（公开给用户使用的 `ai/` 目录除外），在 `.build/source-files.txt` 输出最终纳入校验和公开的文件列表供核对。
- MaaPetit 自身源码采用 **AGPL-3.0-only** 许可证发布，全文见仓库根目录 `LICENSE`，上游框架（MXU、MaaFramework 等）许可原文保存在 `licenses/`。游戏相关视觉素材与 PP-OCRv6 模型的许可独立于代码许可证，详见 `THIRD_PARTY_NOTICES.md`。

## NSIS 3 传统安装包与静默更新

`./scripts/build.ps1 -Action Package -InstallerMode Required` 要求 NSIS 3，`Auto`（默认）在编译器可用时生成安装器，不可用时明确跳过；`Skip` 仅构建 ZIP。对应 Python 参数为 `python scripts/release.py package --installer auto|required|skip`。

> 卸载使用安装时生成的静态文件白名单。软件内 ZIP 或增量更新新增的文件可能在卸载后残留，这是为避免误删用户文件的安全取舍。

已有 ZIP 或干净 staged 目录可单独编包：`python scripts/release.py installer --input artifacts/MaaPetit-v<版本>-win-x86_64.zip`。编译器按 `MAAPETIT_MAKENSIS`、PATH、`NSISDIR`、Program Files 与 `.build/nsis/*/makensis.exe` 查找，脚本不会安装全局软件。GitHub Actions Windows 2022 使用 `Auto`：找到 NSIS 时记录版本并构建安装器，未找到时跳过可选安装器；发布时安装器一并进入 SHA256SUMS 校验。

安装器使用每用户权限，默认目录为 `%LOCALAPPDATA%\Programs\MaaPetit`；拒绝磁盘根目录、Temp、Program Files 与 Windows 目录。覆盖升级保留 `config/`、`cache/`、`logs/`、`debug/`，卸载默认也保留用户数据（静默 `/S` 不删除用户数据）。安装前须关闭 MaaPetit；安装向导支持简体中文与英文。

自动更新默认每 30 分钟静默检查并下载，可在设置中关闭或选择 15/30/60/360 分钟。顶栏进度环只展示下载状态，就绪后变为下载箭头；点击箭头且无任务运行时才应用并重启。软件内更新始终优先 ZIP/增量补丁，不能把 setup.exe 当成补丁。升级后交互启动显示本次更新日志；首次安装与无人值守自启动不会弹出。
