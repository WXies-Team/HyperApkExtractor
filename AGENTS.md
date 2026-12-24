# AGENTS.md — HyperApkExtractor

Python 3 命令行工具：下载 HyperOS ROM，从镜像取出并整理系统 APK，把版本与包名记进 `app_version.json`、`app_code.json`、`app_name.json`。入口 `main.py`，发版脚本 `ci/release.py`。

## 命令

- 装依赖：`pip install -r requirements.txt`（`pyaxmlparser==0.3.31`）；本机还需 `aria2c`、7zip
- 用法：`python3 main.py -h`
- 本地最小验证（编写代码时只跑这些）：`python3 -m py_compile ci/release.py`；校验 workflow YAML：`python3 -c "import yaml,sys; [yaml.safe_load(open(f)) for f in sys.argv[1:]]" .github/workflows/*.yml`；源码不得含服务器路径：`grep -rn '/www/' ci .github --include='*.py' --include='*.yml'`
- 发版 dry-run（仅排障，不是本地构建）：`python3 ci/release.py version --channel beta`；`python3 ci/release.py notes --channel beta --prev-commit <上一版 commit> --out /tmp/notes.md`
- 完整构建必须交给 GitHub Actions：`.github/workflows/release.yml` 调 `ci/release.py prepare` 打 8 平台产物并上传；本地不运行 `release.py prepare`/`pack` 或完整 8 平台打包，需要完整产物时手动触发 workflow。
- 自托管 runner 工作区会保留，看产物前先查 `output/` 残留

## 硬约束

- 发版：`VERSION`（`X.Y.Z.B`，stable 末段 `0`）是唯一版本源，改 `VERSION` 的那次推送即发版；stable 说明 `releases/<VERSION>.md` 与 `VERSION` 同次提交，缺失构建失败；权威流程见 `@release`。
- 工具类发版走 `pack` 打 8 平台产物，只推 `main`、不发后端；本仓没有 `deploy-server.yml`。
- `PLATFORMS` 固定 8 个：`windows-x86_64`、`linux-x86_64`、`linux-x86_64-wsl`、`linux-arm64`、`darwin-x86_64`、`darwin-arm64`、`android-arm64-v8a`、`android-x86_64`；每个 zip 带 `tools/payload-dumper-go` 与 `tools/extract.erofs`，Windows 另带 `cygwin1.dll` 与 `extract.erofs.exe`；macOS 两包 erofs 钉 `v1.8.10-251217`。
- 产物名 `HyperApkExtractor-<version>-<platform>.zip`，落在 `output/`。
- 设备字典分 `phone`、`pad`、`fold`、`flip` 四套；根目录 `app_version.json`、`app_code.json` 是当前生效的一套；`-t/--devicetype` 两个参数：第一个 `0`/`1` 表示不备份 / 备份当前字典，第二个 `ph`/`f`/`p`/`fp` 对应 phone/fold/pad/flip。
- 交互顺序：`-d` → `-p` → `-i` → `-f` → `-a` → `-n` → `-u` → `-m` → `-c` → `-o`。
- `OPENLIST_STORAGE_DIR` 来自 secret，脚本不写死服务器路径；`tools/` 内置二进制不改。
- 禁止：改写已发布 `releases/<VERSION>.md`（历史保留，修正走新版本）；提交 `output/`、`*.zip`、`__pycache__/`、`venv/` 或解出的 ROM 目录；恢复 semantic-release、标记提交、`ci/release-*.sh`；把两条通道当成分支（没有 `beta` 分支）。
- 先问：改平台表、产物命名、OpenList 保留策略、`.github/workflows/release.yml`、抬 `erofs` 的 macOS tag pin。

## 验证

- 编写代码时本地只跑最小验证：「脚本检查」「校验 workflow YAML」「源码不得含服务器路径」三条全部通过并汇报跑了什么；`git status --short` 不含生成物。
- 不在本地运行 `release.py prepare`/`pack` 或 8 平台完整打包；完整 build 与发版由 `.github/workflows/release.yml` 在 Actions 执行。
- 同一失败检查连续两次不过，停下报告假设与下一步。
