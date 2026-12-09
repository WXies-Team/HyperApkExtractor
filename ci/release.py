#!/usr/bin/env python3
"""发版流水线统一入口（纯标准库；签名用 cryptography，SSH/构建用系统命令）。

原来的 7 个 shell 脚本（determine-version / gen-changelog / prepare-release /
pack-all / upload-openlist / sign-manifest / build-server /
deploy-server）合并成一个带子命令的 CLI：同一套日志、同一套错误处理、同一份
OpenList 协议实现，纯函数部分可单测。

子命令：
  version        算 VERSION_NAME / VERSION_CODE（写 GITHUB_ENV，VERSION 文件是唯一真相源）
  decide         判通道：VERSION 变更→stable，不变→beta，已发过→skip（不发 beta）
  notes          生成 beta 的 release.md（四组、Changelog: skip、未分类 notice）
  sync-notes     回填已发布版本的说明（重签 version.json + 换 README，不动产物）
  prepare        写 release.md（stable 只取 releases/<VERSION>.md），然后构建产物
  pack           工具仓 8 平台打包
  upload         上传产物 + 生成并签名 version.json + 更新下载卡片 + 归档
  policy         发布最低版本策略（读 ci/release-policy.json，签名上传 policy.json）
  server-build   Go 服务端测试 + 静态构建 + 打包 tar
  server-deploy  上传 tar → 原子切 symlink → supervisorctl → 健康检查 → 失败回滚
  artifact-name  打印客户端产物名（供 workflow 拼 GitHub Release 资产）
  check-msg      校验提交/PR 标题（本地 hook 用 --strict，CI 用默认警告）
"""
import argparse
import base64
import fcntl
import glob
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request

PROJECT = "HyperApkExtractor"
PRODUCT_CN = "HyperOS"
STORAGE = "https://storage.horatio.cn"
POLICY_FILE = "ci/release-policy.json"
APK_NAME_SUFFIX = "android-arm64-v8a"
# 平台词形是白名单：旧的 `-android-arm64-release` 之类不能静默混进清单。
ALLOWED_PLATFORMS = {
    "android-arm64-v8a", "android-x86_64",
    "linux-arm64", "linux-x86_64", "linux-x86_64-wsl",
    "darwin-arm64", "darwin-x86_64", "windows-x86_64",
}
TYPE_HEADER = "feat|fix|perf|refactor|docs|test|build|ci|chore|revert|style"

EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\uFE0F\u200D]")
CONVENTIONAL = re.compile(r"^([a-z]+)(?:\(([^)]*)\))?(!)?:\s*(.+)$")
AUTO_REVERT = re.compile(r'^Revert "(.*)"$')
BREAKING_FOOTER = re.compile(r"^BREAKING(?: |-)CHANGE:")
SKIP_TRAILER = re.compile(r"^\s*changelog\s*:\s*skip\s*$", re.IGNORECASE)
SKIP_SUBJECT = re.compile(r"\[skip changelog\]", re.IGNORECASE)
HEADER_LIMIT = 100
# 版本目录名是四段 X.Y.Z.B（stable 恒为 .0），也允许三段与预发布后缀。
VERSION_RE = re.compile(r"\d+\.\d+\.\d+(?:\.\d+)?(?:-[0-9A-Za-z.-]+)?")

# beta 纯自动只分四组：revert 归修复，安全条目只进安全组，破坏性用前缀不另开组。
# 分组标题带 `##`，与 stable 的 releases/<VERSION>.md 同一形状：GitHub 与 storage README
# 按 Markdown 渲染成小标题，App 侧 changelogHeading 去掉全部 `#` 后按分组渲染。
GROUPS = [("feat", "新增"), ("perf", "改进"), ("fix", "修复")]
HEADING = "## "
SECURITY_GROUP = "安全"
BREAKING_PREFIX = "破坏性："
REVERT_PREFIX = "回滚："
BETA_HEADER = "测试版自动构建"
EMPTY_NOTES = "本次更新修复了一些问题并优化了稳定性。"
NOTES_DIR = "releases"
HIDDEN = {"docs", "chore", "ci", "build", "refactor", "test", "style"}
CARD_HTML = """<div style="max-width: 780px; margin: 0 auto; padding: 4px; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif;">
<div style="text-align: center; margin: 16px 0 20px 0;">
<div style="font-size: 22px; font-weight: 700; margin-bottom: 6px;">HyperOS 下载中心</div>
<div style="font-size: 13px; opacity: 0.75;">两个版本通道相互独立 · 按需要选择，各通道按策略保留历史版本</div>
</div>
<div style="display: flex; flex-direction: column; gap: 14px;">
<a href="/HyperApkExtractor/stable/" style="display: flex; align-items: center; justify-content: space-between; padding: 16px 20px; border-radius: 14px; border: 1px solid rgba(125,125,125,0.22); background: rgba(125,125,125,0.05); text-decoration: none; color: inherit; box-sizing: border-box;">
<div style="display: flex; flex-direction: column; gap: 6px; min-width: 0;">
<div style="display: flex; align-items: center; gap: 8px;">
<span style="font-size: 16px; font-weight: 600;">正式版 (Stable)</span>
<span style="font-size: 11px; padding: 2px 8px; border-radius: 20px; background: rgba(34,197,94,0.18); color: #16a34a; font-weight: 600;">推荐日常</span>
</div>
<div style="font-size: 13px; opacity: 0.75; line-height: 1.4;">经过充分验证的稳定版本，功能完善 · 保留最新 3 版</div>
</div>
<div style="font-size: 13px; font-weight: 600; color: #16a34a; white-space: nowrap; margin-left: 16px; flex-shrink: 0;">进入通道 →</div>
</a>
<a href="/HyperApkExtractor/beta/" style="display: flex; align-items: center; justify-content: space-between; padding: 16px 20px; border-radius: 14px; border: 1px solid rgba(125,125,125,0.22); background: rgba(125,125,125,0.05); text-decoration: none; color: inherit; box-sizing: border-box;">
<div style="display: flex; flex-direction: column; gap: 6px; min-width: 0;">
<div style="display: flex; align-items: center; gap: 8px;">
<span style="font-size: 16px; font-weight: 600;">测试版 (Beta)</span>
<span style="font-size: 11px; padding: 2px 8px; border-radius: 20px; background: rgba(234,88,12,0.18); color: #ea580c; font-weight: 600;">先行尝鲜</span>
</div>
<div style="font-size: 13px; opacity: 0.75; line-height: 1.4;">每次 push 自动构建的新特性，欢迎体验与反馈 · 保留最新 2 版</div>
</div>
<div style="font-size: 13px; font-weight: 600; color: #ea580c; white-space: nowrap; margin-left: 16px; flex-shrink: 0;">进入通道 →</div>
</a>
</div>
<div style="text-align: center; margin: 20px 0 4px; font-size: 12px; opacity: 0.6;">版本号与更新说明由发布流水线自动生成 · 更新说明见各版本目录 README.md</div>
</div>
"""


# ---------------------------------------------------------------- 基础工具

def notice(msg):
    print("::notice::" + msg)


def warning(msg):
    print("::warning::" + msg)


def die(msg):
    print("::error::" + msg, file=sys.stderr)
    sys.exit(1)


def run(cmd, **kwargs):
    return subprocess.run(cmd, check=True, **kwargs)


def out(cmd):
    return subprocess.run(cmd, check=True, capture_output=True, text=True).stdout


def sh(value):
    return shlex.quote(str(value))


def runner_temp():
    return os.environ.get("RUNNER_TEMP") or tempfile.gettempdir()


def env(name, required=True):
    value = os.environ.get(name, "")
    if required and not value:
        die(f"{name} is required")
    return value


def write_env(pairs):
    path = os.environ.get("GITHUB_ENV")
    if not path:
        return
    with open(path, "a", encoding="utf-8") as fh:
        for key, value in pairs.items():
            fh.write(f"{key}={value}\n")


def write_output(pairs):
    path = os.environ.get("GITHUB_OUTPUT")
    if not path:
        return
    with open(path, "a", encoding="utf-8") as fh:
        for key, value in pairs.items():
            fh.write(f"{key}={value}\n")


# ---------------------------------------------------------------- OpenList 协议

def http_get(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": f"{PROJECT}-release"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", "replace")


def fetch_version_json(channel):
    """读通道根 version.json；不存在返回 None；网络/格式错误重试 3 次后 fail closed。

    不能直连 /HyperApkExtractor/<channel>/version.json —— 那是 SPA 路由，返回前端 HTML。
    先取 /api/fs/get 的 data.raw_url，再读真正的 JSON。把「不存在」误判成「网络失败」
    会让首版永远发不出去；反过来会把 BUILD 归 1，发出低于线上的版本。
    """
    api = f"{STORAGE}/api/fs/get?path=" + urllib.parse.quote(f"/{PROJECT}/{channel}/version.json", safe="/")
    raw = ""
    for attempt in range(3):
        try:
            doc = json.loads(http_get(api))
            if "object not found" in str(doc.get("message") or ""):
                notice(f"{PROJECT}/{channel}/version.json 不存在，按首次发版处理")
                return None
            raw = (doc.get("data") or {}).get("raw_url") or ""
            if doc.get("code") == 200 and raw:
                break
            raise ValueError("unexpected AList response")
        except Exception:
            if attempt == 2:
                die(f"读取服务器 {PROJECT}/{channel}/version.json 失败（已重试 3 次）：无法确认上一版时拒绝发版")
            time.sleep((attempt + 1) * 2)
    for attempt in range(3):
        try:
            doc = json.loads(http_get(raw))
            if not doc.get("versionName"):
                raise ValueError("missing versionName")
            return doc
        except Exception:
            if attempt == 2:
                die(f"{PROJECT}/{channel} version.json 缺少 versionName（文件损坏或 raw_url 失效）")
            time.sleep((attempt + 1) * 2)
    return None


def fetch_version_name(channel):
    doc = fetch_version_json(channel)
    return doc["versionName"] if doc else ""


def fetch_prev_commit(channel):
    try:
        doc = fetch_version_json(channel)
    except SystemExit:
        raise
    return (doc or {}).get("commit", "")


def fetch_json_file(path, label, missing_ok=False):
    """读 OpenList 上的任意 JSON；missing_ok 时缺失返回 None，其余错误 fail closed。"""
    api = f"{STORAGE}/api/fs/get?path=" + urllib.parse.quote(path, safe="/")
    raw = ""
    for attempt in range(3):
        try:
            doc = json.loads(http_get(api))
            if "object not found" in str(doc.get("message") or ""):
                if missing_ok:
                    return None
                die(f"{label} 不存在")
            raw = (doc.get("data") or {}).get("raw_url") or ""
            if doc.get("code") == 200 and raw:
                break
            raise ValueError("unexpected AList response")
        except Exception:
            if attempt == 2:
                die(f"读取 {label} 失败（已重试 3 次）")
            time.sleep((attempt + 1) * 2)
    for attempt in range(3):
        try:
            return json.loads(http_get(raw))
        except Exception:
            if attempt == 2:
                die(f"{label} 内容损坏")
            time.sleep((attempt + 1) * 2)
    return None


# ---------------------------------------------------------------- SSH / SCP

class Remote:
    def __init__(self, known_hosts=None, key_name="openlist_key"):
        self.host = env("SERVER_HOST")
        self.user = env("SERVER_USER")
        self.port = os.environ.get("SSH_PORT", "22")
        self.key = os.path.join(runner_temp(), key_name)
        os.makedirs(os.path.dirname(self.key), exist_ok=True)
        with open(self.key, "w", encoding="utf-8") as fh:
            fh.write(env("SERVER_SSH_KEY") + "\n")
        os.chmod(self.key, 0o600)
        self.known_hosts = known_hosts
        self.opts = ["-i", self.key, "-p", self.port, "-o", "BatchMode=yes"]
        if known_hosts:
            self.opts += ["-o", "StrictHostKeyChecking=yes", "-o", f"UserKnownHostsFile={known_hosts}"]
        else:
            self.opts += ["-o", "StrictHostKeyChecking=accept-new"]

    @property
    def target(self):
        return f"{self.user}@{self.host}"

    def run(self, command):
        run(["ssh", *self.opts, self.target, "bash -c " + sh(command)])

    def run_script(self, script, args):
        # 远端命令是单条 shell 字符串：逐个 quote，空参数才能保留成 ''（否则位置参数错位）。
        remote = "bash -s -- " + " ".join(shlex.quote(str(a)) for a in args)
        run(["ssh", *self.opts, self.target, remote], input=script, text=True)

    def scp(self, source, dest):
        run(["scp", "-i", self.key, "-P", self.port, *self.opts[4:], source, f"{self.target}:{dest}"])

    def close(self):
        try:
            os.remove(self.key)
        except FileNotFoundError:
            pass


def known_hosts_for(host, port):
    """优先用 SERVER_KNOWN_HOSTS；没有就 ssh-keyscan 一次（TOFU），并提示补 secret。"""
    path = os.path.join(runner_temp(), "known_hosts")
    pinned = os.environ.get("SERVER_KNOWN_HOSTS", "")
    if pinned:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(pinned + "\n")
        return path
    result = subprocess.run(["ssh-keyscan", "-p", str(port), "-T", "10", host], capture_output=True, text=True)
    if result.returncode != 0 or not result.stdout.strip():
        die(f"无法获取 {host} 主机密钥")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(result.stdout)
    warning("SERVER_KNOWN_HOSTS 未配置，本次用 ssh-keyscan 临时校验；建议补该 secret")
    return path


# ---------------------------------------------------------------- 版本

def version_code(name):
    try:
        major, minor, patch, build = (int(x) for x in name.split("."))
    except Exception:
        die(f"版本号无法解析: {name}")
    return major * 1_000_000 + minor * 10_000 + patch * 100 + build


def read_version_file(path):
    """VERSION 是四段 X.Y.Z.B，stable 的 B 恒为 0；beta 的 B 由服务端算，不写进文件。"""
    if not os.path.isfile(path):
        die(f"缺少 {path}（内容应为 X.Y.Z.0，如 1.0.4.0）")
    with open(path, encoding="utf-8") as fh:
        version = "".join(fh.read().split())
    if not re.fullmatch(r"\d+\.\d+\.\d+\.0", version):
        die(f"{path} 必须是四段 X.Y.Z.0（stable 的构建位固定 0），收到: {version}")
    return version


SKIP_RELEASE = re.compile(r"(?i)\[skip\s+release\]")


def has_skip_release(subject):
    """标题里出现 [skip release] 就跳过本次正式版发布（正文不参与判定）。"""
    return bool(SKIP_RELEASE.search(subject))


def decide_release(changed, version, current_stable, tag_exists, skip_marker):
    """VERSION 变了就只能走 stable，绝不退化成 beta。纯函数，单测直测。

    返回 (mode, detail)，mode 取 stable / beta / skip / invalid：
      stable   VERSION 变更且高于当前 stable → 同一次提交自动发正式版。
      beta     VERSION 没变，或标题写了 [skip release]（记账式升版）。
      skip     VERSION 变了但已发过（tag 已存在或等于当前 stable）→ 整条流水线不跑。
      invalid  VERSION 变了但格式非法或低于当前 stable → 失败关闭，不发 beta 掩盖错误。
    """
    if not changed or skip_marker:
        return "beta", "提交标题含 [skip release]" if skip_marker else "VERSION 未变化"
    if not re.fullmatch(r"\d+\.\d+\.\d+\.0", version):
        return "invalid", f"VERSION 必须是 X.Y.Z.0，收到: {version}"
    if tag_exists:
        return "skip", f"tag {version} 已存在"
    if current_stable:
        if current_stable == version:
            return "skip", f"stable 已是 {version}"
        if version_code(version) < version_code(current_stable):
            return "invalid", f"{version} 低于当前 stable {current_stable}"
    return "stable", version


def cmd_decide(args):
    """push 到 main 时判断本次是 stable、beta，还是什么都不发。"""
    if os.environ.get("GITHUB_REF", "").startswith("refs/tags/"):
        print("tag push：通道由 ref 决定，decide 跳过")
        write_env({"IS_RELEASE": "0", "RELEASE_TAG": "", "SKIP_PIPELINE": "0"})
        return
    version = read_version_file(args.version_file)
    head = args.sha or "HEAD"
    subject = out(["git", "log", "-1", "--format=%s", head])
    skip_marker = has_skip_release(subject)
    before = (args.before or "").strip()
    changed = False
    if before and before.strip("0"):
        changed = subprocess.run(
            ["git", "diff", "--quiet", f"{before}..{head}", "--", args.version_file],
            capture_output=True,
        ).returncode != 0
    current = fetch_version_name("stable") if changed else ""
    tag_exists = subprocess.run(
        ["git", "rev-parse", "-q", "--verify", f"refs/tags/{version}"], capture_output=True
    ).returncode == 0
    mode, detail = decide_release(changed, version, current, tag_exists, skip_marker)
    if args.dry_run:
        print(f"changed={changed} current_stable={current or '<none>'} -> {mode} {detail}")
        return
    if mode == "invalid":
        die(f"VERSION 已变更但不能发正式版：{detail}")
    if mode == "skip":
        notice(f"VERSION 未带来新 stable（{detail}），本次不发布")
    elif mode == "stable":
        notice(f"VERSION {version} → 发布正式版 {detail}")
    else:
        notice(f"本次发 beta：{detail}")
    write_env({"IS_RELEASE": "1" if mode == "stable" else "0",
               "RELEASE_TAG": detail if mode == "stable" else "",
               "SKIP_PIPELINE": "1" if mode == "skip" else "0"})


def cmd_version(args):
    channel = args.channel
    if channel not in ("beta", "stable"):
        die(f"CHANNEL 必须是 beta 或 stable，收到: {channel}")

    version = read_version_file(args.version_file)

    if channel == "stable":
        if not args.tag:
            die("stable 发版必须提供 git tag")
        if not re.fullmatch(r"\d+\.\d+\.\d+\.0", args.tag):
            die(f"stable tag 必须是 X.Y.Z.0，收到: {args.tag}")
        if args.tag != version:
            die(f"tag {args.tag} 与 VERSION {version} 不一致（VERSION 是唯一真相源）")
        # 发布说明门禁必须早于构建：stable 的文案是人写的，不是 git log 倒出来的。
        read_stable_notes(version)
        name = args.tag
        current = ""
    else:
        base = version.rsplit(".", 1)[0]
        lock_path = os.path.join(tempfile.gettempdir(), f"{PROJECT}-beta-build.lock")
        with open(lock_path, "w", encoding="utf-8") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            current = fetch_version_name("beta")
            if current.startswith(base + "."):
                tail = current.rsplit(".", 1)[1]
                if not tail.isdigit():
                    die(f"服务器当前 beta 版本第四位非法: {current}")
                build = int(tail) + 1
            else:
                build = 1
        if not 1 <= build <= 99:
            die(f"BUILD 超出 1-99（当前 {build}）：请手动提升 {args.version_file} 的 PATCH 后重发")
        name = f"{base}.{build}"

    segments = name.split(".")
    if len(segments) != 4 or any(not s.isdigit() or int(s) > 99 for s in segments):
        die(f"版本号每段必须 0-99: {name}")
    code = version_code(name)

    if os.environ.get("SKIP_MONOTONIC_CHECK", "0") != "1":
        if channel == "beta" and current:
            old = version_code(current)
            if code <= old:
                die(f"versionCode 回退: {code} <= {old} ({current})")
        if channel == "stable":
            prev = fetch_version_name("stable")
            if prev and code <= version_code(prev):
                die(f"stable versionCode 回退: {code} <= {version_code(prev)} ({prev})")

    print(f"channel={channel} version_name={name} version_code={code}")
    write_env({"CHANNEL": channel, "VERSION": name, "VERSION_NAME": name, "VERSION_CODE": code})


# ---------------------------------------------------------------- changelog

CONTROL_TOKEN = re.compile(r"(?i)\[\s*(?:skip\s+(?:release|changelog|ci)|ci\s+skip)\s*\]")


def clean_text(text):
    """控制标记不进用户文案：[skip release] / [skip changelog] / [skip ci] 是给流水线看的。"""
    text = EMOJI.sub("", text)
    text = CONTROL_TOKEN.sub("", text)
    return re.sub(r"[ \t]{2,}", " ", text).strip()


def parse_commit(segment):
    """把一条提交解析成 (类型, 描述, 是否破坏性, 是否安全)，供分组与单测复用。

    revert 不是用户视角的分类，归到修复；其余非 feat/fix/perf 的类型进未分类提示。
    """
    lines = segment.splitlines()
    subject = lines[0].strip() if lines else ""
    body = "\n".join(lines[1:])
    if SKIP_SUBJECT.search(subject) or any(SKIP_TRAILER.match(line) for line in lines[1:]):
        return None
    auto = AUTO_REVERT.match(subject)
    if auto:
        # git 自动生成的 Revert "..." 标题里没有「已回滚」信号，补前缀；
        # 手写的 revert: 类型由作者自己描述，原文进修复组。
        parsed = parse_commit(auto.group(1))
        if parsed is None:
            return None
        typ, text, breaking, security = parsed
        if typ == "__unmatched__":
            return ("fix", text, False, False)
        return ("fix", REVERT_PREFIX + text, breaking, security)
    match = CONVENTIONAL.match(subject)
    if not match:
        return ("__unmatched__", subject, False, False)
    typ, scope, bang, desc = match.group(1), match.group(2) or "", match.group(3), match.group(4).strip()
    if typ in HIDDEN or (typ == "fix" and scope == "ci"):
        return None
    if typ == "revert":
        typ = "fix"
    breaking = bool(bang) or any(BREAKING_FOOTER.match(line) for line in lines[1:])
    security = typ == "fix" and (scope == "security" or re.search(r"CVE-\d+", body))
    return (typ, desc, breaking, security)


def group_changelog(segments):
    """beta 自动文案：新增 / 改进 / 修复 / 安全 四组，空组省略。纯函数，单测直测。

    破坏性变更不单独成组（在条目前加「破坏性：」），安全条目只进安全组，
    避免同一条在两处重复。返回 (输出行列表, 被跳过的未分类标题列表)。
    """
    buckets = {key: [] for key, _ in GROUPS}
    buckets["security"] = []
    unmatched = []
    for segment in segments:
        parsed = parse_commit(segment)
        if parsed is None:
            continue
        typ, text, is_breaking, is_security = parsed
        if typ == "__unmatched__":
            unmatched.append(text)
            continue
        text = clean_text(text)
        if not text:
            continue
        if typ not in buckets:
            unmatched.append(text)
            continue
        if is_breaking:
            text = BREAKING_PREFIX + text
        key = "security" if is_security else typ
        if text not in buckets[key]:
            buckets[key].append(text)

    def push(lines, label, items):
        if items:
            lines.append(HEADING + label)
            lines.extend("- " + item for item in items)

    lines = []
    for key, label in GROUPS:
        push(lines, label, buckets[key])
    push(lines, SECURITY_GROUP, buckets["security"])
    return lines, unmatched


def git_log(prev_commit, upto="HEAD"):
    if prev_commit and subprocess.run(
        ["git", "rev-parse", "-q", "--verify", f"{prev_commit}^{{commit}}"], capture_output=True
    ).returncode == 0:
        rng = f"{prev_commit}..{upto}"
    else:
        rng = upto
    raw = out(["git", "log", "--no-merges", "--pretty=format:%s%n%b%x00", rng])
    return [s.strip() for s in raw.split("\0") if s.strip()]


def notes_path(version):
    return os.path.join(NOTES_DIR, f"{version}.md")


def read_stable_notes(version):
    """stable 的发布说明只能来自 releases/<VERSION>.md；缺文件、空文件、写了标题都失败关闭。

    不允许回退到 git log：静默生成一份提交列表，等于把「人工整理」这个门禁删掉。
    首行是 Markdown 标题也会被拒——GitHub Release 的标题来自 tag，App 的首行是亮点句。
    """
    path = notes_path(version)
    if not os.path.isfile(path):
        die(f"stable 缺发布说明：{path}（按用户影响改写后与 VERSION 同一次提交）")
    with open(path, encoding="utf-8") as fh:
        text = fh.read().strip()
    if not text:
        die(f"stable 发布说明为空：{path}")
    if text.startswith("#"):
        die(f"stable 发布说明不要写标题：{path} 首行是 Markdown 标题")
    return text


def generate_beta_notes(prev_commit, upto="HEAD"):
    """beta 纯自动：只出四组，不写需要人判断的测试重点、已知问题、升级说明。"""
    lines, unmatched = group_changelog(git_log(prev_commit, upto))
    if unmatched:
        head = "；".join(unmatched[:5])
        notice(f"跳过 {len(unmatched)} 条未分类提交：{head}")
    out_lines = [BETA_HEADER, ""]
    if lines:
        out_lines.extend(lines)
    else:
        notice("区间无用户可见变更，使用统一兜底文案")
        out_lines.append(EMPTY_NOTES)
    return "\n".join(out_lines)


def write_notes(channel, version, prev_commit=None):
    """release.md 是流水线唯一的公开正文：stable 取人工文件，beta 纯自动生成。"""
    if channel == "stable":
        text = read_stable_notes(version)
    else:
        text = generate_beta_notes(fetch_prev_commit("beta") if prev_commit is None else prev_commit)
    with open("release.md", "w", encoding="utf-8") as fh:
        fh.write(text + "\n")
    print(f"release.md 就绪: channel={channel} version={version} ({len(text.splitlines())} 行)")
    return text


def replace_notes(doc, text):
    """只换 notes 字段，其余键值与顺序原样保留——清单是签名的对象，顺手改别的字段等于伪造发布。"""
    if not isinstance(doc, dict):
        die("version.json 必须是 JSON 对象")
    text = (text or "").strip()
    if not text:
        die("发布说明为空，拒绝改写线上清单")
    if doc.get("schemaVersion") != 2:
        die(f"只支持改写 schemaVersion 2，线上是 {doc.get('schemaVersion')}")
    out = dict(doc)
    out["notes"] = text
    return out


def list_dir(path):
    """列 OpenList 目录：对象不存在返回空列表，其余错误重试 3 次后失败关闭。"""
    api = f"{STORAGE}/api/fs/list?path=" + urllib.parse.quote(path, safe="/")
    for attempt in range(3):
        try:
            doc = json.loads(http_get(api))
            if "object not found" in str(doc.get("message") or ""):
                return []
            if doc.get("code") == 200:
                return [x.get("name") for x in (doc.get("data") or {}).get("content") or []]
            raise ValueError("unexpected AList response")
        except Exception:
            if attempt == 2:
                die(f"读取目录 {path} 失败（已重试 3 次）：看不清线上版本时拒绝改写")
            time.sleep((attempt + 1) * 2)
    return []


def pick_versions(names):
    """从目录名里挑四段版本名并按版本序排列；README、归档目录之类的噪音忽略。纯函数。"""
    codes = {n: version_code(n) for n in (names or []) if n and re.fullmatch(r"\d+\.\d+\.\d+\.\d+", n)}
    return sorted(codes, key=lambda n: codes[n])


def stored_versions(channel):
    base = f"/{PROJECT}/{channel}"
    return pick_versions(list_dir(base) + list_dir(f"{base}/以前的版本"))


def stored_manifest(channel, version):
    """返回 (清单, 目录路径)；当前目录与归档目录都找不到就失败关闭。"""
    for folder in (f"/{PROJECT}/{channel}/{version}", f"/{PROJECT}/{channel}/以前的版本/{version}"):
        doc = fetch_json_file(f"{folder}/version.json", f"{folder}/version.json", missing_ok=True)
        if doc:
            return doc, folder
    die(f"线上找不到 {channel}/{version} 的清单，拒绝改写")


def baseline_before(commit):
    """取该构建之前最近的 tag；拿不到返回空串，由调用方跳过而不是退回全量历史。"""
    result = subprocess.run(["git", "describe", "--tags", "--abbrev=0", f"{commit}^"],
                            capture_output=True, text=True)
    return result.stdout.strip() if result.returncode == 0 else ""


def cmd_sync_notes(args):
    """回填已发布版本的发布说明：只换 notes 文本与 README，产物、版本号、发布时刻都不动。

    version.json 是 ECDSA 签名的，改完必须用同一把私钥重签，否则客户端验签失败就当无更新——
    所以这一步只能在有 UPDATER_PRIVATE_KEY 的环境（CI 的 sync-notes workflow）里跑。
    stable 取 releases/<VERSION>.md；beta 按线上清单链推出每版的增量基线重新生成，
    基线推不出来就跳过并告警：宁可不改，也不能把全量历史写成某个 beta 的说明。
    """
    targets = stored_versions(args.channel) if args.all else [args.version]
    if not any(targets):
        die("要么给 --version，要么给 --all")
    if not targets:
        die(f"线上 {args.channel} 没有版本目录，无需回填")
    manifests = {v: stored_manifest(args.channel, v) for v in targets}
    root = fetch_json_file(f"/{PROJECT}/{args.channel}/version.json",
                           f"/{PROJECT}/{args.channel}/version.json", missing_ok=True)
    latest = (root or {}).get("versionName")
    base = os.path.join(env("OPENLIST_STORAGE_DIR"), PROJECT, args.channel)
    remote = Remote()
    done, skipped = [], []
    try:
        for index, version in enumerate(targets):
            doc, folder = manifests[version]
            if args.channel == "stable":
                text = read_stable_notes(version)
            else:
                commit = doc.get("commit") or ""
                prev = manifests[targets[index - 1]][0].get("commit", "") if index else ""
                prev = prev or baseline_before(commit)
                if not commit or not prev:
                    skipped.append((version, "缺 commit 或推不出增量基线"))
                    continue
                text = generate_beta_notes(prev, commit)
            readme = os.path.join(runner_temp(), f"sync-{version}.md")
            with open(readme, "w", encoding="utf-8") as fh:
                fh.write(text.strip() + "\n")
            dest = folder.strip("/")
            if doc.get("schemaVersion") != 2:
                # 老 schema 的清单客户端根本不读（只接受 2），重签它没有意义还有风险；
                # 但 README 是给人看的，照样修好，并明确说明清单没动。
                remote.scp(readme, f"{dest}/README.md")
                skipped.append((version, f"清单是 schemaVersion {doc.get('schemaVersion')}，只改 README"))
                continue
            local = os.path.join(runner_temp(), f"sync-{version}.json")
            with open(local, "w", encoding="utf-8") as fh:
                fh.write(json.dumps(replace_notes(doc, text), ensure_ascii=False, indent=2) + "\n")
            sign_manifest(local)
            remote.scp(local, f"{dest}/version.json")
            remote.scp(local + ".sig", f"{dest}/version.json.sig")
            remote.scp(readme, f"{dest}/README.md")
            if version == latest:
                remote.scp(local, f"{base}/version.json")
                remote.scp(local + ".sig", f"{base}/version.json.sig")
                remote.scp(readme, f"{base}/README.md")
            done.append(version)
            print(f"已回填 {args.channel}/{version}（{'含通道根' if version == latest else '仅版本目录'}）")
    finally:
        remote.close()
        for version in targets:
            for suffix in (".json", ".json.sig", ".md"):
                try:
                    os.remove(os.path.join(runner_temp(), f"sync-{version}{suffix}"))
                except FileNotFoundError:
                    pass
    for version, why in skipped:
        warning(f"{args.channel}/{version} 未改清单：{why}")
    print(f"重签清单 {len(done)} 个，未改清单 {len(skipped)} 个")


def cmd_notes(args):
    if args.channel == "stable":
        text = read_stable_notes(args.version)
    else:
        text = generate_beta_notes(args.prev_commit or fetch_prev_commit("beta"))
    with open(args.out, "w", encoding="utf-8") as fh:
        fh.write(text + "\n")
    print(f"发布说明已生成: {args.out} ({len(text.splitlines())} 行, channel={args.channel})")


# ---------------------------------------------------------------- 构建

def build_app(version, code):
    lock_path = os.path.join(tempfile.gettempdir(), f"{PROJECT}-kotlin-release.lock")
    with open(lock_path, "w", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        run([
            "./gradlew", ":shared:jvmTest", ":composeApp:assembleRelease",
            "-x", "lint", "-x", "lintVitalRelease", "-x", "lintVitalAnalyzeRelease",
            "--no-parallel", "--max-workers=1",
            f"-PVERSION_NAME={version}", f"-PVERSION_CODE={code}",
        ])
    src = "composeApp/build/outputs/apk/release/composeApp-release.apk"
    if not os.path.isfile(src) or os.path.getsize(src) == 0:
        die(f"构建产物不存在: {src}")
    dst = artifact_name(version)
    shutil.copyfile(src, dst)
    print(f"产物就绪: {dst} (versionCode={code})")


PLATFORMS = [
    ("windows-x86_64", "payload-dumper-go_*_windows_amd64.tar.gz", "payload-dumper-go.exe",
     "erofs-tools-*Cygwin_x86_64*.zip", "", ["cygwin1.dll", "extract.erofs.exe"]),
    ("linux-x86_64", "payload-dumper-go_*_linux_amd64.tar.gz", "payload-dumper-go",
     "erofs-tools-*Linux_x86_64*.zip", "", ["extract.erofs"]),
    ("linux-arm64", "payload-dumper-go_*_linux_arm64.tar.gz", "payload-dumper-go",
     "erofs-tools-*Linux_aarch64*.zip", "", ["extract.erofs"]),
    ("darwin-x86_64", "payload-dumper-go_*_darwin_amd64.tar.gz", "payload-dumper-go",
     "erofs-utils-*Darwin_x86_64*.zip", "v1.8.10-251217", ["extract.erofs"]),
    ("darwin-arm64", "payload-dumper-go_*_darwin_arm64.tar.gz", "payload-dumper-go",
     "erofs-utils-*Darwin_aarch64*.zip", "v1.8.10-251217", ["extract.erofs"]),
    ("android-arm64-v8a", "payload-dumper-go_*_linux_arm64.tar.gz", "payload-dumper-go",
     "erofs-tools-*Android_arm64*.zip", "", ["extract.erofs"]),
    ("android-x86_64", "payload-dumper-go_*_linux_amd64.tar.gz", "payload-dumper-go",
     "erofs-tools-*Android_x86_64*.zip", "", ["extract.erofs"]),
    ("linux-x86_64-wsl", "payload-dumper-go_*_linux_amd64.tar.gz", "payload-dumper-go",
     "erofs-tools-*WSL_x86_64*.zip", "", ["extract.erofs"]),
]


def pack(version):
    os.makedirs("output", exist_ok=True)
    for platform, dumper_glob, dumper_file, erofs_glob, erofs_tag, erofs_files in PLATFORMS:
        target = f"{PROJECT}-{platform}"
        shutil.rmtree(target, ignore_errors=True)
        os.makedirs(os.path.join(target, "tools"), exist_ok=True)
        for entry in glob.glob("repo/*"):
            dest = os.path.join(target, os.path.basename(entry))
            if os.path.isdir(entry):
                shutil.copytree(entry, dest, dirs_exist_ok=True)
            else:
                shutil.copy2(entry, dest)
        with tempfile.TemporaryDirectory() as tmp:
            run(["gh", "release", "download", "--repo", "ssut/payload-dumper-go",
                 "--pattern", dumper_glob, "--clobber"], cwd=tmp)
            cmd = ["gh", "release", "download"]
            if erofs_tag:
                cmd.append(erofs_tag)
            cmd += ["--repo", "sekaiacg/erofs-tools", "--pattern", erofs_glob, "--clobber"]
            run(cmd, cwd=tmp)
            tools = os.path.abspath(os.path.join(target, "tools"))
            for name in os.listdir(tmp):
                path = os.path.join(tmp, name)
                if name.endswith(".zip"):
                    run(["unzip", "-o", "-j", path, *erofs_files, "-d", tools])
                elif name.endswith(".tar.gz"):
                    run(["tar", "-xzf", path, "-C", tools, dumper_file])
        run(["7z", "a", "-y", os.path.abspath(f"{PROJECT}-{platform}.zip"), "./*"],
            cwd=target, stdout=subprocess.DEVNULL)
        shutil.move(f"{PROJECT}-{platform}.zip", f"output/{PROJECT}-{version}-{platform}.zip")
        print(f"packed: output/{PROJECT}-{version}-{platform}.zip")
    if not glob.glob(f"output/{PROJECT}-{version}-*.zip"):
        die("no platform archives produced")


def cmd_pack(args):
    pack(args.version)


def cmd_prepare(args):
    write_notes(args.channel, args.version)
    if args.kind == "app":
        build_app(args.version, args.version_code)
    else:
        pack(args.version)
        print(f"8 平台产物就绪 (channel={args.channel} versionCode={args.version_code})")


def artifact_name(version):
    return f"{PROJECT}-{version}-{APK_NAME_SUFFIX}.apk"


def cmd_artifact_name(args):
    print(artifact_name(args.version))


# ---------------------------------------------------------------- 上传

def sign_manifest(path):
    try:
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
    except ImportError:
        die("缺少 cryptography（签名需要）：pip install cryptography")
    pem = base64.b64decode(env("UPDATER_PRIVATE_KEY"))
    key = serialization.load_pem_private_key(pem, password=None)
    if not isinstance(key, ec.EllipticCurvePrivateKey) or not isinstance(key.curve, ec.SECP256R1):
        die("UPDATER_PRIVATE_KEY 必须是 ECDSA P-256 (prime256v1) 私钥")
    data = open(path, "rb").read()
    der = key.sign(data, ec.ECDSA(hashes.SHA256()))
    with open(path + ".sig", "w", encoding="utf-8") as fh:
        fh.write(base64.b64encode(der).decode() + "\n")
    print(f"signed {path} -> {path}.sig (ECDSA P-256 / DER)")


def derive_platform(filename, version):
    prefix = f"{PROJECT}-{version}-"
    if not filename.startswith(prefix) or not filename.endswith(".apk") and not filename.endswith(".zip"):
        die(f"产物名不符合 HyperApkExtractor-<version>-<platform>.<ext>: {filename}")
    tail = filename[len(prefix):].rsplit(".", 1)[0]
    if tail not in ALLOWED_PLATFORMS:
        die(f"产物名尾部不是合法 platform: {tail}（允许: {', '.join(sorted(ALLOWED_PLATFORMS))}）")
    return tail


ARCHIVE_SCRIPT = r"""
set -Eeuo pipefail
TARGET_DIR="$1"; CURRENT_VERSION="$2"; KEEP_VERSIONS="$3"
ARCHIVE_DIR="$TARGET_DIR/以前的版本"
rm -f "$TARGET_DIR"/*.apk "$TARGET_DIR"/*.zip "$TARGET_DIR"/*.txt 2>/dev/null || true
for dir in "$TARGET_DIR"/*/; do
  [ -d "$dir" ] || continue
  name=$(basename "$dir")
  if [ "$name" != "$CURRENT_VERSION" ] && [ "$name" != "以前的版本" ]; then
    mkdir -p "$ARCHIVE_DIR"; rm -rf "$ARCHIVE_DIR/$name"; mv "$dir" "$ARCHIVE_DIR/"
  fi
done
MAX_ARCHIVED=$((KEEP_VERSIONS - 1))
if [ "$MAX_ARCHIVED" -le 0 ]; then
  rm -rf "$ARCHIVE_DIR"
elif [ -d "$ARCHIVE_DIR" ]; then
  mapfile -t OLD_DIRS < <(ls -1td "$ARCHIVE_DIR"/*/ 2>/dev/null || true)
  COUNT="${#OLD_DIRS[@]}"
  if [ "$COUNT" -gt "$MAX_ARCHIVED" ]; then
    for ((i=MAX_ARCHIVED; i<COUNT; i++)); do rm -rf "${OLD_DIRS[i]}"; done
  fi
fi
"""


def build_manifest(artifacts, version, code, channel, notes, commit):
    """生成 version.json 的文档（schemaVersion 2，platform 与文件名尾部同形）。纯函数，单测直测。"""
    entries = []
    for path in artifacts:
        data = open(path, "rb").read()
        name = os.path.basename(path)
        entries.append({
            "platform": derive_platform(name, version),
            "fileName": name,
            "url": f"{STORAGE}/{PROJECT}/{channel}/{version}/{name}",
            "sha256": hashlib.sha256(data).hexdigest(),
            "size": len(data),
        })
    return {
        "schemaVersion": 2,
        "versionName": version,
        "versionCode": int(code),
        "channel": channel,
        "publishedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "commit": commit,
        "notes": notes,
        "artifacts": entries,
    }


POLICY_FIELDS = ("schemaVersion", "minSupportedVersionCode")
BETA_WINDOW = 3


def read_policy_source(path=POLICY_FILE):
    """读仓库里的 stable 策略源；beta 由发布流水线维护，不在源文件里。纯函数，单测直测。"""
    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
    except (OSError, ValueError) as exc:
        die(f"读取 {path} 失败：{exc}")
    if not isinstance(doc, dict):
        die(f"{path} 必须是 JSON 对象")
    if any(not isinstance(doc.get(name), int) or isinstance(doc.get(name), bool) for name in POLICY_FIELDS):
        die(f"{path} 的 {', '.join(POLICY_FIELDS)} 必须是整数")
    if doc["schemaVersion"] != 1:
        die(f"{path} 的 schemaVersion 必须是 1")
    if not 0 <= doc["minSupportedVersionCode"] <= 99_999_999:
        die(f"{path} 的 minSupportedVersionCode 超出范围")
    return {"schemaVersion": 1, "minSupportedVersionCode": doc["minSupportedVersionCode"]}


def validate_stable_floor(floor, stable_code):
    if stable_code <= 0:
        die("没有已发布的正式版，无法发布最低版本策略")
    if floor > stable_code:
        die(f"minSupportedVersionCode {floor} 高于最新正式版 {stable_code}")


def validate_beta_floor(floor, beta_code):
    if floor <= 0:
        die("beta floor 必须是已发布的 beta 版本号")
    if beta_code <= 0:
        die("当前没有已发布的测试版，无法写入 beta floor")
    if floor > beta_code:
        die(f"beta floor {floor} 高于最新测试版 {beta_code}")


def merge_beta_versions(new_code, previous_code, existing):
    """新 beta 在前，去重，只留最近 3 个；floor 取最旧。纯函数，单测直测。"""
    ordered = []
    for value in [int(new_code), int(previous_code)] + [int(v) for v in (existing or [])]:
        if value > 0 and value not in ordered:
            ordered.append(value)
    return ordered[:BETA_WINDOW]


def policy_floor(versions):
    return min(versions) if versions else 0


def build_policy_doc(live, stable_floor, beta_floor, beta_versions):
    """revision = 线上 + 1；beta 数组由发布方维护。纯函数，单测直测。"""
    live = live if isinstance(live, dict) else {}
    return {
        "schemaVersion": 1,
        "minSupportedVersionCode": int(stable_floor),
        "betaMinSupportedVersionCode": int(beta_floor),
        "betaVersions": [int(v) for v in (beta_versions or [])][:BETA_WINDOW],
        "revision": int(live.get("revision") or 0) + 1,
        "updatedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }


def publish_policy(doc):
    tmp = os.path.join(runner_temp(), "policy.json")
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(doc, ensure_ascii=False, indent=2) + "\n")
    sign_manifest(tmp)
    base = os.path.join(env("OPENLIST_STORAGE_DIR"), PROJECT)
    remote = Remote()
    try:
        remote.run(f"mkdir -p {sh(base)}")
        remote.scp(tmp, f"{base}/policy.json")
        remote.scp(tmp + ".sig", f"{base}/policy.json.sig")
        print(
            f"policy.json: revision={doc['revision']} stable={doc['minSupportedVersionCode']} "
            f"beta={doc['betaMinSupportedVersionCode']} versions={doc['betaVersions']}"
        )
    finally:
        remote.close()
        for leftover in (tmp, tmp + ".sig"):
            try:
                os.remove(leftover)
            except FileNotFoundError:
                pass


def cmd_policy(args):
    source = read_policy_source(args.file)
    live = fetch_json_file(f"/{PROJECT}/policy.json", f"{PROJECT}/policy.json", missing_ok=True)
    stable = fetch_version_json("stable")
    validate_stable_floor(source["minSupportedVersionCode"], int((stable or {}).get("versionCode") or 0))
    live = live if isinstance(live, dict) else {}
    publish_policy(build_policy_doc(
        live,
        source["minSupportedVersionCode"],
        int(live.get("betaMinSupportedVersionCode") or 0),
        live.get("betaVersions") or [],
    ))


def cmd_policy_beta(args):
    live = fetch_json_file(f"/{PROJECT}/policy.json", f"{PROJECT}/policy.json", missing_ok=True)
    live = live if isinstance(live, dict) else {}
    if args.previous == args.version_code:
        print("同一版本重跑，跳过 beta 策略更新")
        return
    stable_floor = int(live.get("minSupportedVersionCode") or 0)
    if stable_floor <= 0:
        stable_floor = read_policy_source(args.file)["minSupportedVersionCode"]
    beta = fetch_version_json("beta")
    beta_code = int((beta or {}).get("versionCode") or 0)
    versions = merge_beta_versions(args.version_code, args.previous, live.get("betaVersions"))
    floor = policy_floor(versions)
    validate_beta_floor(floor, beta_code)
    publish_policy(build_policy_doc(live, stable_floor, floor, versions))


def cmd_upload(args):
    code = args.version_code or version_code(args.version)
    prev_code = 0
    if args.channel == "beta":
        prev = fetch_version_json("beta")
        if prev:
            prev_code = int(prev.get("versionCode") or 0)
    write_output({
        "channel": args.channel,
        "beta_version_code": str(code),
        "beta_prev_code": str(prev_code),
    })
    base = os.path.join(env("OPENLIST_STORAGE_DIR"), PROJECT)
    version_dir = f"{base}/{args.channel}/{args.version}"
    keep = 2 if args.channel == "beta" else 3
    remote = Remote()
    try:
        print(f"== [OpenList] 准备版本目录: {version_dir} ==")
        remote.run(f"mkdir -p {sh(version_dir)}")

        artifacts = sorted(glob.glob(os.path.join(args.artifact_dir, f"{args.artifact_prefix}-{args.version}-*")))
        artifacts = [p for p in artifacts if p.endswith(".apk") or p.endswith(".zip")]
        if not artifacts:
            die(f"未找到待上传产物: {args.artifact_dir}/{args.artifact_prefix}-{args.version}-*")
        for path in artifacts:
            remote.scp(path, version_dir + "/")
        print(f"上传产物 {len(artifacts)} 个")

        print("== [OpenList] 生成并签名 version.json ==")
        if not os.path.isfile("release.md"):
            die("release.md 缺失：README、GitHub Release 与 version.json.notes 必须同源")
        with open("release.md", encoding="utf-8") as fh:
            notes = fh.read().strip()
        if not notes:
            die("release.md 为空：README、GitHub Release 与 version.json.notes 必须同源")
        remote.scp("release.md", version_dir + "/README.md")
        remote.scp("release.md", f"{base}/{args.channel}/README.md")
        manifest = build_manifest(artifacts, args.version, code, args.channel,
                                  notes, env("GITHUB_SHA", required=False))
        tmp = os.path.join(runner_temp(), "version.json")
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
        sign_manifest(tmp)
        print(f"version.json: {args.version} code={code} artifacts={len(manifest['artifacts'])}")
        remote.scp(tmp, f"{base}/{args.channel}/version.json")
        remote.scp(tmp + ".sig", f"{base}/{args.channel}/version.json.sig")
        remote.scp(tmp, version_dir + "/version.json")
        remote.scp(tmp + ".sig", version_dir + "/version.json.sig")
        for leftover in (tmp, tmp + ".sig"):
            try:
                os.remove(leftover)
            except FileNotFoundError:
                pass

        card = os.path.join(runner_temp(), "storage-card.md")
        with open(card, "w", encoding="utf-8") as fh:
            fh.write(CARD_HTML)
        remote.run(f"mkdir -p {sh(base + '/beta')} {sh(base + '/stable')}")
        remote.scp(card, f"{base}/README.md")

        print(f"== [OpenList] 归档旧版本 (通道: {args.channel}, 保留: {keep}) ==")
        remote.run_script(ARCHIVE_SCRIPT, [f"{base}/{args.channel}", args.version, keep])
        print("== [OpenList] 完成 ==")
    finally:
        remote.close()


# ---------------------------------------------------------------- 服务端

def cmd_server_build(_args):
    server = os.path.join(os.getcwd(), "server")
    stage = os.path.join("dist", "go-stage")
    out_tar = os.path.join("dist", "server.tar")
    print("== go test ==")
    run(["go", "test", "./..."], cwd=server)
    print("== go build（CGO_ENABLED=0 出静态二进制）==")
    shutil.rmtree(stage, ignore_errors=True)
    os.makedirs(os.path.join(stage, "server", "bin"))
    envp = dict(os.environ, CGO_ENABLED="0")
    run(["go", "build", "-trimpath", "-ldflags", "-s -w", "-o",
         os.path.join("..", stage, "server", "bin", "server"), "./cmd/server"], cwd=server, env=envp)
    os.makedirs(os.path.dirname(out_tar), exist_ok=True)
    run(["tar", "-cf", out_tar, "-C", stage, "server"])
    shutil.rmtree(stage, ignore_errors=True)
    listing = out(["tar", "-tf", out_tar]).splitlines()
    roots = {line.split("/")[0] for line in listing if line}
    if roots != {"server"}:
        die(f"tar 首层应只有 server/，实际是：{sorted(roots)}")
    if "server/bin/server" not in listing:
        die("tar 里缺少 server/bin/server——部署脚本 chmod +x bin/server 会失败")
    print(f"== 产物 ==\n{out_tar} ({os.path.getsize(out_tar)} bytes)")


def cmd_server_deploy(args):
    tar_file = args.tar
    if not os.path.isfile(tar_file):
        die(f"tar 不存在: {tar_file}")
    base = env("BASE_DIR")
    app_port = os.environ.get("APP_PORT", "8866")
    ctl = os.environ.get("SUPERVISORCTL", "supervisorctl")
    program = os.environ.get("PROGRAM", PROJECT)
    keep = int(os.environ.get("KEEP_RELEASES", "5"))
    release = out(["git", "rev-parse", "--short=8", "HEAD"]).strip()
    remote = Remote(key_name="deploy_key")
    current = ""
    try:
        print("== upload ==")
        remote.run(f"mkdir -p {sh(base + '/releases/' + release)}")
        remote.scp(tar_file, f"{base}/releases/{release}/server.tar")
        print("== extract ==")
        remote.run("set -e; cd " + sh(f"{base}/releases/{release}") +
                   " && tar -xf server.tar --strip-components=1 && rm server.tar && chmod +x bin/server")
        current = out(["ssh", *remote.opts, remote.target, f"readlink {sh(base + '/current')} || true"]).strip()
        print(f"current -> {current or '<none>'}  |  new: releases/{release}")

        def rollback():
            warning(f"deploy failed, rolling back to {current or 'none'}")
            if current:
                remote.run("ln -sfn " + sh(current) + " " + sh(base + "/current") +
                           " && " + ctl + " restart " + sh(program + ":*"))
                time.sleep(3)
                if subprocess.run(["ssh", *remote.opts, remote.target,
                                   f"curl -fsS http://127.0.0.1:{app_port}/health"], capture_output=True).returncode == 0:
                    print("rollback healthy")
                else:
                    warning("rollback health check failed — inspect server manually")
            else:
                remote.run(ctl + " stop " + sh(program + ":*"))
            sys.exit(1)

        try:
            print("== switch & restart ==")
            remote.run("ln -sfn " + sh(f"{base}/releases/{release}") + " " + sh(base + "/current") +
                       " && " + ctl + " restart " + sh(program + ":*"))
            remote.run(ctl + " status " + sh(program + ":*") + " || true")
            remote.run("tail -n 80 " + sh(base + "/current/logs/server.log") + " 2>/dev/null || tail -n 80 " +
                       sh(base + "/current/server.log") + " 2>/dev/null || journalctl -u " + PROJECT +
                       " -n 80 --no-pager 2>/dev/null || true")
            print("== health check ==")
            healthy = False
            for _ in range(15):
                if subprocess.run(["ssh", *remote.opts, remote.target,
                                   f"curl -fsS http://127.0.0.1:{app_port}/health"], capture_output=True).returncode == 0:
                    healthy = True
                    break
                time.sleep(2)
            if not healthy:
                print("::error::health check failed after 30s", file=sys.stderr)
                rollback()
        except subprocess.CalledProcessError:
            rollback()
        print(f"== prune (keep {keep}) ==")
        remote.run(f"cd {sh(base + '/releases')} && ls -1t | tail -n +{keep + 1} | xargs -r rm -rf")
        print(f"deployed: {release} -> {base}/current (health OK)")
    finally:
        remote.close()


# ---------------------------------------------------------------- 提交标题

def check_subject(subject):
    if AUTO_REVERT.match(subject) or subject.startswith("Merge "):
        return True
    if SKIP_SUBJECT.search(subject):
        return True
    if len(subject) > HEADER_LIMIT:
        return False
    match = re.fullmatch(rf"({TYPE_HEADER})(\([a-z0-9_.-]+\))?(!)?: \S.*", subject)
    return bool(match) and not subject.endswith((".", "。"))


def cmd_check_msg(args):
    strict = args.strict
    subjects = []
    if args.message:
        subjects = [args.message.splitlines()[0]]
    elif args.file:
        text = open(args.file, encoding="utf-8").read()
        lines = [line for line in text.splitlines() if line.strip() and not line.startswith("#")]
        subjects = [lines[0]] if lines else []
    elif args.range:
        raw = out(["git", "log", "--no-merges", "--pretty=format:%s%x00", args.range])
        subjects = [s for s in raw.split("\0") if s.strip()]
    else:
        die("check-msg 需要 --message / --file / --range 之一")

    bad = [s for s in subjects if not check_subject(s)]
    if not bad:
        print(f"commit message OK ({len(subjects)} 条)")
        return
    for subject in bad:
        message = f"标题不合规: {subject!r}（需要 type(scope)!: 描述，type 小写，ASCII 冒号，描述非空，≤{HEADER_LIMIT} 字符）"
        print(("::error::" if strict else "::warning::") + message, file=sys.stderr)
    if strict:
        sys.exit(1)


# ---------------------------------------------------------------- CLI

def main(argv=None):
    parser = argparse.ArgumentParser(prog="release.py", description="发版流水线统一入口")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("version", help="计算版本号并写 GITHUB_ENV")
    p.add_argument("--channel", required=True, choices=["beta", "stable"])
    p.add_argument("--version-file", default="VERSION")
    p.add_argument("--tag", default="")
    p.set_defaults(func=cmd_version)

    p = sub.add_parser("decide", help="判通道：VERSION 变更→stable，不变→beta，已发过→skip")
    p.add_argument("--before", default="", help="push 前的 SHA（github.event.before）")
    p.add_argument("--sha", default="", help="本次 SHA（默认 HEAD）")
    p.add_argument("--version-file", default="VERSION")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(func=cmd_decide)

    p = sub.add_parser("notes", help="生成 beta 发布说明（stable 只能取 releases/<VERSION>.md）")
    p.add_argument("--channel", default="beta", choices=["beta", "stable"])
    p.add_argument("--version", default="", help="stable 必填：用于定位 releases/<VERSION>.md")
    p.add_argument("--prev-commit", default="")
    p.add_argument("--out", default="release.md")
    p.set_defaults(func=cmd_notes)

    p = sub.add_parser("prepare", help="生成 release.md 并构建")
    p.add_argument("--kind", choices=["app", "tool"], required=True)
    p.add_argument("--channel", required=True)
    p.add_argument("--version", required=True)
    p.add_argument("--version-code", required=True, type=int)
    p.set_defaults(func=cmd_prepare)

    p = sub.add_parser("sync-notes", help="回填已发布版本的发布说明（重签清单 + 换 README）")
    p.add_argument("--channel", required=True, choices=["beta", "stable"])
    p.add_argument("--version", default="", help="单个版本；与 --all 二选一")
    p.add_argument("--all", action="store_true", help="回填线上该通道的全部在档版本")
    p.set_defaults(func=cmd_sync_notes)

    p = sub.add_parser("pack", help="工具仓 8 平台打包")
    p.add_argument("--version", required=True)
    p.set_defaults(func=cmd_pack)

    p = sub.add_parser("upload", help="上传产物并生成签名清单")
    p.add_argument("--channel", required=True, choices=["beta", "stable"])
    p.add_argument("--version", required=True)
    p.add_argument("--version-code", type=int, default=0, help="缺省时按版本号公式推导")
    p.add_argument("--artifact-dir", default=".")
    p.add_argument("--artifact-prefix", default=PROJECT)
    p.set_defaults(func=cmd_upload)

    p = sub.add_parser("policy", help="发布最低版本策略（stable）")
    p.add_argument("--file", default=POLICY_FILE)
    p.set_defaults(func=cmd_policy)

    p = sub.add_parser("policy-beta", help="beta 发布后写 beta 门槛")
    p.add_argument("--previous", type=int, required=True)
    p.add_argument("--version-code", type=int, required=True)
    p.add_argument("--file", default=POLICY_FILE)
    p.set_defaults(func=cmd_policy_beta)


    p = sub.add_parser("server-build", help="Go 服务端构建打包")
    p.set_defaults(func=cmd_server_build)

    p = sub.add_parser("server-deploy", help="部署 server.tar")
    p.add_argument("tar")
    p.set_defaults(func=cmd_server_deploy)

    p = sub.add_parser("artifact-name", help="打印客户端产物名")
    p.add_argument("--version", required=True)
    p.set_defaults(func=cmd_artifact_name)

    p = sub.add_parser("check-msg", help="校验提交/PR 标题")
    p.add_argument("--message", default="")
    p.add_argument("--file", default="")
    p.add_argument("--range", default="")
    p.add_argument("--strict", action="store_true")
    p.set_defaults(func=cmd_check_msg)

    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
