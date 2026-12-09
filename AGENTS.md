# AGENTS.md — HyperApkExtractor

Python 3 命令行工具，下载 HyperOS ROM，从镜像取出并整理系统 APK，把版本与包名记进 `app_version.json`、`app_code.json`、`app_name.json`。入口 `main.py`，发版脚本在 `ci/release.py`。

## 命令

| 用途 | 命令 |
| --- | --- |
| 装依赖 | `pip install -r requirements.txt`（`pyaxmlparser==0.3.31`） |
| 看用法与全部参数 | `python3 main.py -h` |
| 脚本检查（CI 门禁） | `python3 -m py_compile ci/release.py ci/test_release.py && python3 ci/test_release.py` |
| 版本与说明 dry-run | `python3 ci/release.py version --channel beta`；`python3 ci/release.py notes --channel beta --prev-commit <上一版 commit> --out /tmp/notes.md` |
| 校验 workflow YAML | `python3 -c "import yaml,sys; [yaml.safe_load(open(f)) for f in sys.argv[1:]]" .github/workflows/*.yml` |
| 源码不得含服务器路径 | `grep -rn '/www/' ci .github --include='*.py' --include='*.yml'` |

本地运行需要 Python 3.x、`aria2c`、7zip；`tools/` 内置 `payload-dumper-go` 与 `extract.erofs`。自托管 runner 工作区会保留，看产物前先查 `output/` 是否有残留。

一次性配置提交钩子 `git config core.hooksPath .githooks`：这一条**替代**全局规则「不改 git config」中本仓库的本地 `core.hooksPath`，仅限该键。

## 发版

- `VERSION` 是四段 `X.Y.Z.B` 的唯一版本源，stable 的 `B` 恒为 `0`；改 `VERSION` 的那次推送就是发版。版本号、通道、分组与文案口径见 `release` 技能，本文件不复述。
- 发布说明源文件是 `releases/<VERSION>.md`，与 `VERSION` 同一次提交；缺文件时流水线在构建前失败。
- 工具类发版走 `pack` 打 8 平台产物，只推 `main` 不发后端；本仓没有 `deploy-server.yml`。

## 领域规则

- `PLATFORMS` 固定 8 个目标：`windows-x86_64`、`linux-x86_64`、`linux-x86_64-wsl`、`linux-arm64`、`darwin-x86_64`、`darwin-arm64`、`android-arm64-v8a`、`android-x86_64`；每个 zip 带 `tools/payload-dumper-go` 与 `tools/extract.erofs`，Windows 另带 `cygwin1.dll` 与 `extract.erofs.exe`；macOS 两包 erofs 钉 `v1.8.10-251217`。
- 产物名 `HyperApkExtractor-<version>-<platform>.zip`，落在 `output/`。
- 设备字典分 `phone`、`pad`、`fold`、`flip` 四套，根目录 `app_version.json`、`app_code.json` 是当前生效的一套；`-t/--devicetype` 两个参数：第一个 `0`/`1` 表示不备份 / 备份当前字典，第二个 `ph`/`f`/`p`/`fp` 对应 phone/fold/pad/flip。
- 交互按 `-d` → `-p` → `-i` → `-f` → `-a` → `-n` → `-u` → `-m` → `-c` → `-o`。
- `OPENLIST_STORAGE_DIR` 来自 secret，脚本不写死服务器路径。

## 边界

### 始终

- `PLATFORMS` 表与上游资产名保持同步，`gh release download` 的模式按线上资产核对。

### 先问

- 改平台表、产物命名、OpenList 保留策略或 `.github/workflows/release.yml`。
- 抬 `erofs` 的 macOS tag pin。

### 禁止

- 改写已发布的 `releases/<VERSION>.md`（历史保留，修正走新版本）。
- 提交 `output/`、`*.zip`、`__pycache__/`、`venv/` 或解出的 ROM 目录。
- 恢复 semantic-release、标记提交、`ci/release-*.sh`。
- 把两条通道当成分支：没有 `beta` 分支，通道只是版本状态。

## 完成标准

- 上表「脚本检查」「校验 workflow YAML」「源码不得含服务器路径」三条全部通过，并写明各自跑了什么、哪些没跑。
- `git status --short` 不含生成物。
