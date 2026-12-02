# AGENTS.md — HyperApkExtractor

Python 3 命令行工具，下载 HyperOS ROM，从镜像取出并整理系统 APK，把版本与包名记进 `app_version.json`、`app_code.json`、`app_name.json`。入口 `main.py`，发版脚本在 `ci/release.py`；推送 `main` 出 beta，人工打 tag 出 stable。

## 命令

| 用途 | 命令 |
| --- | --- |
| 装依赖 | `pip install -r requirements.txt`（`pyaxmlparser==0.3.31`） |
| 看用法与全部参数 | `python3 main.py -h` |
| 版本 dry-run | `python3 ci/release.py version --channel beta` |
| changelog dry-run | `python3 ci/release.py changelog --out /tmp/changelog.txt` |
| 脚本检查 | `python3 -m py_compile ci/release.py ci/test_release.py && python3 ci/test_release.py` |
| 本地提交门禁（只配一次） | `git config core.hooksPath .githooks` |
| 校验 workflow YAML | `python3 -c "import yaml,sys; [yaml.safe_load(open(f)) for f in sys.argv[1:]]" .github/workflows/*.yml` |
| 源码不得含服务器路径 | `grep -rn '/www/' ci .github && echo FAIL \|\| echo OK` |

本地运行需要 Python 3.x、`aria2c`、7zip；`tools/` 内置 `payload-dumper-go` 与 `extract.erofs`。自托管 runner 工作区会保留，看产物前先查 `output/` 是否有残留。

## 领域规则

- CI 依次跑 `version` → `changelog` → `pack` → `upload`；BUILD 取 1–99，beta 为 `X.Y.Z.N`，首次发版 changelog 是全量历史，基线是上一版 commit 与 tag 无关。
- `PLATFORMS` 固定 8 个目标：`windows-x86_64`、`linux-x86_64`、`linux-x86_64-wsl`、`linux-arm64`、`darwin-x86_64`、`darwin-arm64`、`android-arm64-v8a`、`android-x86_64`；每个 zip 带 `tools/payload-dumper-go` 与 `tools/extract.erofs`，Windows 另带 `cygwin1.dll` 与 `extract.erofs.exe`；macOS 两包 erofs 钉 `v1.8.10-251217`。
- 产物名 `HyperApkExtractor-<version>-<platform>.zip`，落在 `output/`。
- 设备字典分 `phone`、`pad`、`fold`、`flip` 四套，根目录 `app_version.json`、`app_code.json` 是当前生效的一套；`-t/--devicetype` 两个参数：第一个 `0`/`1` 表示不备份 / 备份当前字典，第二个 `ph`/`f`/`p`/`fp` 对应 phone/fold/pad/flip。
- 交互按 `-d` → `-p` → `-i` → `-f` → `-a` → `-n` → `-u` → `-m` → `-c` → `-o`。
- `OPENLIST_STORAGE_DIR` 来自 secret，脚本不写死服务器路径。

## 边界

### 始终

- 纯文档提交用 `docs:` 前缀，`paths-ignore` 会跳过发版；隐藏的 changelog 类型不要写进用户可见说明。
- `PLATFORMS` 表与上游资产名保持同步，`gh release download` 的模式按线上资产核对。

### 先问

- 改平台表、产物命名、OpenList 保留策略或 `.github/workflows/release.yml`。
- 抬 `erofs` 的 macOS tag pin。
- beta 与 stable 标签。

### 禁止

- 手改服务器上的 `CHANGELOG.md`、`changelog.txt` 或 `version.json`，CI 会重新生成。
- 提交 `output/`、`*.zip`、`__pycache__/`、`venv/` 或解出的 ROM 目录。
- 恢复 semantic-release、标记提交、`ci/release-*.sh`。
- 把两条通道当成分支：没有 `beta` 分支，通道只是版本状态。

## 完成标准

- `python3 -m py_compile ci/release.py ci/test_release.py` 无输出。
- `python3 ci/test_release.py` 结尾 `OK`。
- YAML 校验命令对所有 workflow 无异常退出。
- `grep -rn '/www/' ci .github --include='*.py' --include='*.yml'` 无输出。
- `git status --short` 不含 `output/`、`*.zip`、`__pycache__/`。
