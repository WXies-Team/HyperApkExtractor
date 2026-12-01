# AGENTS.md — HyperApkExtractor

Python 3 命令行工具，下载 HyperOS ROM，从镜像里取出并整理系统 APK，把版本与包名记进 `app_version.json`、`app_code.json`、`app_name.json`。入口 `main.py`，发版脚本在 `ci/release.py`。发版只有 beta 与 stable 两条通道：推送 `main` 出 beta `X.Y.Z.N`（`VERSION` 加服务器 BUILD，不发 GitHub Release），抬 `VERSION` 或人工推 tag `X.Y.Z.0` 出 stable（GitHub Release latest）。版本规则见 `~/.config/opencode/docs/versioning.md`，实现见 `~/.config/opencode/docs/release-pipeline.md`。

## 命令

| 用途 | 命令 |
| --- | --- |
| 装依赖（唯一的 Python 依赖） | `pip install -r requirements.txt`（`pyaxmlparser==0.3.31`） |
| 看用法与全部参数 | `python3 main.py -h`（流程 `-d` → `-p` → `-i` → `-f` → …） |
| 版本 dry-run，不发布 | `python3 ci/release.py version --channel beta`（读服务器 BUILD，打印 version_name 与 version_code） |
| changelog dry-run，不发布 | `python3 ci/release.py changelog --out /tmp/changelog.txt`（全量历史） |
| 脚本检查 | `python3 -m py_compile ci/release.py ci/test_release.py && python3 ci/test_release.py` |
| 本地提交门禁（只配一次） | `git config core.hooksPath .githooks`（`.githooks/commit-msg` 调 `release.py check-msg`） |
| 校验 workflow YAML | `python3 -c "import yaml,sys; [yaml.safe_load(open(f)) for f in sys.argv[1:]]" .github/workflows/*.yml` |
| 源码不得含服务器路径 | `grep -rn '/www/' ci .github && echo FAIL \|\| echo OK` |

没有产品测试套件，`release.py` 的纯函数有 unittest 覆盖，其余靠本地手检。本地运行需要 Python 3.x、`aria2c`、7zip；分发包在 `tools/` 里内置 `payload-dumper-go` 与 `extract.erofs`，CI 用 `gh release download` 拉取，上游 500s 时重跑。自托管 runner 的工作区会保留，看产物前先查 `output/` 是否有残留。

## 领域规则

### 发版链路

- CI 依次跑 `python3 ci/release.py version` → `changelog` → `pack` → `upload`，一次算出四段版本号、增量 changelog、8 平台包并上传。
- BUILD 取 1–99，beta 的版本号是 `X.Y.Z.N`；首次发版的 changelog 是全量历史。
- changelog 基准是上一版的 commit，与 tag 无关。

### 8 平台打包

- `ci/release.py` 的 `PLATFORMS` 固定 8 个目标：`windows-x86_64`、`linux-x86_64`、`linux-x86_64-wsl`、`linux-arm64`、`darwin-x86_64`、`darwin-arm64`、`android-arm64-v8a`、`android-x86_64`。
- 每个 zip 带 `tools/payload-dumper-go` 与 `tools/extract.erofs`；Windows 包另带 `cygwin1.dll` 与 `extract.erofs.exe`。
- macOS 两包的 erofs 钉在 `v1.8.10-251217`，新版已去掉 `extract.erofs`。
- 产物名是 `HyperApkExtractor-<version>-<platform>.zip`，落在 `output/`。

### 设备字典

- 字典分 `phone`、`pad`、`fold`、`flip` 四套，运行时根目录的 `app_version.json`、`app_code.json` 是当前生效的一套。
- `-t/--devicetype` 收两个参数：第一个 `0`/`1` 表示切换前不备份/备份当前字典，第二个 `ph`/`f`/`p`/`fp` 对应 phone/fold/pad/flip。
- 流程按 `-d` → `-p` → `-i` → `-f` → `-a` → `-n` → `-u` → `-m` → `-c` → `-o` 顺序交互，完整说明看 `python3 main.py -h`。

## 按需阅读

| 任务 | 读什么 |
| --- | --- |
| 版本规则与模板 | `~/.config/opencode/docs/versioning.md`、`~/.config/opencode/docs/release-pipeline.md`、`~/.config/opencode/docs/committing.md` |
| 三个 Analysis 工具仓的共享约定 | `~/.config/opencode/docs/sister-repos.md` |
| CI 与部署行为 | `.github/workflows/release.yml`、`ci/release.py` |
| 最终用户用法 | `README.md` |
| 全局规则 | `~/.config/opencode/AGENTS.md` |

## 边界

### 始终

- 纯文档提交用 `docs:` 前缀，`paths-ignore` 会跳过发版；隐藏的 changelog 类型见 `committing.md` 的 §Types 与 changelog 分组。
- `ci/release.py` 的 `PLATFORMS` 表与上游资产名保持同步，`gh release download` 的模式按线上资产核对过。
- `ci/release.py` 不写死服务器路径，`OPENLIST_STORAGE_DIR` 来自 secret `SERVER_OPENLIST_DIR`。

### 先问

- 改平台表、产物命名、OpenList 保留策略，或 `.github/workflows/release.yml`。
- 抬 `ci/release.py` 里的依赖 pin：erofs 的 macOS tag 钉住是因为新版去掉了 `extract.erofs`。
- beta 与 stable 标签。

### 禁止

- 手改服务器上的 `CHANGELOG.md`、`changelog.txt` 或 `version.json`，CI 会重新生成并上传。
- 提交构建产物（`output/`、`*.zip`、`__pycache__/`、`venv/`）或解出的 ROM 目录。
- 恢复 semantic-release、`release.config.mjs`、标记提交、`release-notes.md` 或 `ci/release-*.sh`。
- 把两条通道当成分支：没有 `beta` 分支，通道只是版本状态。

## 完成标准

- `python3 -m py_compile ci/release.py ci/test_release.py` 无输出。
- `python3 ci/test_release.py` 通过，最后一行是 `OK`。
- 表里的 YAML 校验命令对 `.github/workflows/*.yml` 全部无异常退出。
- `python3 ci/release.py version --channel beta` 打印四段版本号且不报错（需要服务器 BUILD 可达）。
- `grep -rn '/www/' ci .github --include='*.py' --include='*.yml'` 无输出。
- `git status --short` 不含 `output/`、`*.zip`、`__pycache__/`。
