# AGENTS.md — HyperApkExtractor

Python 3 命令行工具，下载 HyperOS ROM，从镜像取出并整理系统 APK，把版本与包名记进 `app_version.json`、`app_code.json`、`app_name.json`。入口 `main.py`，发版脚本在 `ci/release.py`；`VERSION` 是四段 `X.Y.Z.B` 的唯一版本源（stable 的 `B` 恒为 `0`）：推送 `main` 时 `VERSION` 没变出 beta，变了就自动出 stable（同 run 建 tag 与 Release，不再退化成 beta）；也可人工推送与 `VERSION` 一致的四段 tag。

## 命令

| 用途 | 命令 |
| --- | --- |
| 装依赖 | `pip install -r requirements.txt`（`pyaxmlparser==0.3.31`） |
| 看用法与全部参数 | `python3 main.py -h` |
| 版本 dry-run | `python3 ci/release.py version --channel beta` |
| 发布说明 dry-run | `python3 ci/release.py notes --channel beta --prev-commit <上一版 commit> --out /tmp/notes.md` |
| 脚本检查 | `python3 -m py_compile ci/release.py ci/test_release.py && python3 ci/test_release.py` |
| 本地提交门禁（只配一次） | `git config core.hooksPath .githooks` |
| 校验 workflow YAML | `python3 -c "import yaml,sys; [yaml.safe_load(open(f)) for f in sys.argv[1:]]" .github/workflows/*.yml` |
| 源码不得含服务器路径 | `grep -rn '/www/' ci .github && echo FAIL \|\| echo OK` |

本地运行需要 Python 3.x、`aria2c`、7zip；`tools/` 内置 `payload-dumper-go` 与 `extract.erofs`。自托管 runner 工作区会保留，看产物前先查 `output/` 是否有残留。

## 领域规则

- CI 依次跑 `decide` → `version` → `prepare` → `upload`；beta 的 `B` 取 1–99 并由服务端自增，基线是上一版 commit 与 tag 无关。
- beta 发布说明纯自动生成，只出四组：`## 新增` / `## 改进` / `## 修复` / `## 安全`；破坏性用「破坏性：」前缀不另开组，空组省略，首行固定不带标题的 `测试版自动构建`。
- stable 的发布说明只能来自 `releases/<VERSION>.md`（例 `releases/1.0.0.0.md`）：缺文件、空文件、首行写 Markdown 标题都在构建前失败，不回退到 `git log`。
- 不建 `CHANGELOG.md`；GitHub Release 正文、App `version.json.notes`、storage README 三处同源，只有 GitHub 的标题来自 tag。
- 四组全空时统一写 `本次更新修复了一些问题并优化了稳定性。`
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

- 手改服务器上的 `version.json`（CI 会重新生成），或改写已发布的 `releases/<VERSION>.md`（历史保留，修正走新版本）。
- 提交 `output/`、`*.zip`、`__pycache__/`、`venv/` 或解出的 ROM 目录。
- 恢复 semantic-release、标记提交、`ci/release-*.sh`。
- 把两条通道当成分支：没有 `beta` 分支，通道只是版本状态。

## 完成标准

- `python3 -m py_compile ci/release.py ci/test_release.py` 无输出。
- `python3 ci/test_release.py` 结尾 `OK`。
- YAML 校验命令对所有 workflow 无异常退出。
- `grep -rn '/www/' ci .github --include='*.py' --include='*.yml'` 无输出。
- `git status --short` 不含 `output/`、`*.zip`、`__pycache__/`。
