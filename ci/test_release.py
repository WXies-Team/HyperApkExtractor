#!/usr/bin/env python3
"""release.py 的纯函数回归：分组口径、标题规则、产物名解析。

跑法：python3 ci/test_release.py（stdlib unittest，无需安装依赖）
"""
import json
import os
import tempfile
import unittest
import unittest.mock

import release


def segments(*items):
    """把 (subject, body) 组成 git log 的分段格式。"""
    return [f"{subject}\n{body}".strip() for subject, body in items]


class GroupChangelogTest(unittest.TestCase):
    """beta 纯自动文案：只有四组，破坏性用前缀，安全条目不重复出现在修复。"""

    def setUp(self):
        release.PROJECT = "CalorieDiary"

    def test_four_groups_in_order(self):
        lines, unmatched = release.group_changelog(segments(
            ("fix: 修复断点续传", ""),
            ("feat: 支持批量导入", ""),
            ("fix(security): 收紧签名校验", "CVE-2026-0001"),
            ("perf: 首页提速", ""),
        ))
        self.assertEqual(unmatched, [])
        self.assertEqual(lines, [
            "## 新增", "- 支持批量导入",
            "## 改进", "- 首页提速",
            "## 修复", "- 修复断点续传",
            "## 安全", "- 收紧签名校验",
        ])

    def test_breaking_is_prefix_not_group(self):
        lines, _ = release.group_changelog(segments(("feat!: 移除旧版导入入口", "")))
        self.assertEqual(lines, ["## 新增", "- 破坏性：移除旧版导入入口"])

    def test_breaking_footer_counts(self):
        lines, _ = release.group_changelog(segments(
            ("fix: 调整同步协议", "BREAKING CHANGE: 服务端需同步升级"),
        ))
        self.assertEqual(lines, ["## 修复", "- 破坏性：调整同步协议"])

    def test_security_fix_only_in_security_group(self):
        lines, _ = release.group_changelog(segments(
            ("fix(security): 修复 token 复用", ""),
        ))
        self.assertEqual(lines, ["## 安全", "- 修复 token 复用"])

    def test_empty_groups_omitted(self):
        lines, _ = release.group_changelog(segments(("fix: 只有一条修复", "")))
        self.assertEqual(lines, ["## 修复", "- 只有一条修复"])

    def test_revert_type_goes_to_fix(self):
        lines, _ = release.group_changelog(segments(("revert: 回滚导入入口", "")))
        self.assertEqual(lines, ["## 修复", "- 回滚导入入口"])

    def test_auto_revert_gets_prefix(self):
        lines, unmatched = release.group_changelog(segments(
            ('Revert "feat: 支持批量导入"', "This reverts commit abc."),
        ))
        self.assertEqual(unmatched, [])
        self.assertEqual(lines, ["## 修复", "- 回滚：支持批量导入"])

    def test_auto_revert_of_hidden_commit_is_hidden(self):
        lines, _ = release.group_changelog(segments(('Revert "docs: 补充说明"', "")))
        self.assertEqual(lines, [])

    def test_hidden_types_and_fix_ci(self):
        lines, unmatched = release.group_changelog(segments(
            ("docs: 补充说明", ""),
            ("chore: 依赖升级", ""),
            ("ci: 调整流水线", ""),
            ("fix(ci): 修流水线", ""),
            ("refactor: 拆分模块", ""),
            ("test: 补测试", ""),
            ("build: 改构建", ""),
            ("style: 格式化", ""),
        ))
        self.assertEqual(lines, [])
        self.assertEqual(unmatched, [])

    def test_skip_trailer_and_subject(self):
        lines, unmatched = release.group_changelog(segments(
            ("feat: 内部开关", "Changelog: skip"),
            ("feat: 另一个内部改动 [skip changelog]", ""),
        ))
        self.assertEqual(lines, [])
        self.assertEqual(unmatched, [])

    def test_unmatched_reported_not_rendered(self):
        lines, unmatched = release.group_changelog(segments(
            ("Initial commit", ""),
            ("Update README", ""),
            ("actions: 改工作流", ""),
        ))
        self.assertEqual(lines, [])
        self.assertEqual(len(unmatched), 3)

    def test_emoji_stripped_and_deduped(self):
        lines, _ = release.group_changelog(segments(
            ("feat: 支持导入 ✨ 历史数据 \U0001F680", ""),
            ("feat: 支持导入 ✨ 历史数据 \U0001F680", ""),
        ))
        self.assertEqual(lines, ["## 新增", "- 支持导入 历史数据"])

    def test_scope_dropped(self):
        lines, _ = release.group_changelog(segments(("feat(ui): 骨架屏", "")))
        self.assertEqual(lines, ["## 新增", "- 骨架屏"])


class NotesTest(unittest.TestCase):
    """stable 只能取 releases/<VERSION>.md；beta 纯自动，两者都不许留空。"""

    def setUp(self):
        release.PROJECT = "CalorieDiary"
        self.tmp = tempfile.TemporaryDirectory()
        self.cwd = os.getcwd()
        os.chdir(self.tmp.name)

    def tearDown(self):
        os.chdir(self.cwd)
        self.tmp.cleanup()

    def test_notes_path_uses_four_segment_version(self):
        self.assertEqual(release.notes_path("1.0.4.0"), os.path.join("releases", "1.0.4.0.md"))

    def test_missing_file_fails_closed(self):
        with self.assertRaises(SystemExit):
            release.read_stable_notes("1.0.4.0")

    def test_empty_file_fails_closed(self):
        os.makedirs("releases")
        with open("releases/1.0.4.0.md", "w", encoding="utf-8") as fh:
            fh.write("  \n")
        with self.assertRaises(SystemExit):
            release.read_stable_notes("1.0.4.0")

    def test_markdown_title_rejected(self):
        os.makedirs("releases")
        with open("releases/1.0.4.0.md", "w", encoding="utf-8") as fh:
            fh.write("# CalorieDiary 1.0.4.0\n\n亮点\n")
        with self.assertRaises(SystemExit):
            release.read_stable_notes("1.0.4.0")

    def test_curated_notes_pass_through_verbatim(self):
        os.makedirs("releases")
        body = "亮点一句。\n\n## 新增\n- 提醒支持云端备份。"
        with open("releases/1.0.4.0.md", "w", encoding="utf-8") as fh:
            fh.write(body + "\n")
        self.assertEqual(release.read_stable_notes("1.0.4.0"), body)

    def test_beta_notes_start_with_channel_header(self):
        with unittest.mock.patch.object(release, "git_log", return_value=segments(("feat: 支持云端备份", ""))):
            text = release.generate_beta_notes("")
        self.assertEqual(text.splitlines()[0], "测试版自动构建")
        self.assertIn("## 新增", text)
        self.assertIn("- 支持云端备份", text)

    def test_beta_notes_without_user_visible_change(self):
        with unittest.mock.patch.object(release, "git_log", return_value=segments(("docs: 只改文档", ""))):
            text = release.generate_beta_notes("")
        self.assertEqual(text, "测试版自动构建\n\n" + release.EMPTY_NOTES)

    def test_write_notes_stable_does_not_read_git(self):
        os.makedirs("releases")
        with open("releases/1.0.4.0.md", "w", encoding="utf-8") as fh:
            fh.write("亮点\n\n## 修复\n- 修复闪退。\n")
        with unittest.mock.patch.object(release, "git_log", side_effect=AssertionError("stable 不该读 git log")):
            release.write_notes("stable", "1.0.4.0")
        with open("release.md", encoding="utf-8") as fh:
            self.assertEqual(fh.read().strip(), "亮点\n\n## 修复\n- 修复闪退。")


class ReplaceNotesTest(unittest.TestCase):
    """回填只许换 notes：其余字段与签名边界不能被动到。"""

    def doc(self):
        return {
            "schemaVersion": 2,
            "versionName": "1.0.4.0",
            "versionCode": 1000400,
            "channel": "stable",
            "publishedAt": "2026-12-08T00:53:16Z",
            "commit": "ffaa95cc",
            "notes": "新增\n- 旧文案",
            "artifacts": [{"platform": "android-arm64-v8a", "sha256": "deadbeef"}],
        }

    def test_only_notes_changes(self):
        before = self.doc()
        after = release.replace_notes(before, "## 新增\n- 新文案\n")
        self.assertEqual(after["notes"], "## 新增\n- 新文案")
        self.assertEqual({k: v for k, v in after.items() if k != "notes"},
                         {k: v for k, v in before.items() if k != "notes"})
        self.assertEqual(list(after), list(before), "键顺序变了会破坏已签名字节的语义等价")
        self.assertEqual(before["notes"], "新增\n- 旧文案", "不许就地改入参")

    def test_empty_notes_rejected(self):
        with self.assertRaises(SystemExit):
            release.replace_notes(self.doc(), "  \n")

    def test_other_schema_rejected(self):
        doc = self.doc()
        doc["schemaVersion"] = 3
        with self.assertRaises(SystemExit):
            release.replace_notes(doc, "文本")

    def test_non_object_rejected(self):
        with self.assertRaises(SystemExit):
            release.replace_notes([1, 2], "文本")


class PickVersionsTest(unittest.TestCase):
    def test_only_four_segment_names_kept_and_sorted(self):
        names = ["1.0.4.0", "README.md", "以前的版本", "1.0.10.0", "1.0.4.3", "version.json",
                 "1.0.2.0", "docs", "", None]
        self.assertEqual(release.pick_versions(names),
                         ["1.0.2.0", "1.0.4.0", "1.0.4.3", "1.0.10.0"])

    def test_non_version_names_rejected(self):
        self.assertEqual(release.pick_versions(["1.0.4", "v1.0.4.0", "1.0.4.0-rc.1", "1.0.4.0.1"]), [])

    def test_empty_is_empty(self):
        self.assertEqual(release.pick_versions([]), [])
        self.assertEqual(release.pick_versions(None), [])


class CheckSubjectTest(unittest.TestCase):
    def test_valid(self):
        for subject in ("feat: 支持导入", "fix(ui): 修复闪退", "feat!: 移除入口",
                        "ci: 同步模板", 'Revert "feat: x"', "Merge branch 'main'"):
            self.assertTrue(release.check_subject(subject), subject)

    def test_invalid(self):
        for subject in ("Fix: 大写类型", "feat：全角冒号", "feat:", "feat: 结尾有句号。",
                        "update readme", "feat:  " + "x" * 120):
            self.assertFalse(release.check_subject(subject), subject)

    def test_skip_marker_is_allowed(self):
        self.assertTrue(release.check_subject("随便写的标题 [skip changelog]"))


class ArtifactNameTest(unittest.TestCase):
    def setUp(self):
        release.PROJECT = "CalorieDiary"

    def test_apk_platform(self):
        name = f"{release.PROJECT}-1.0.2.2-android-arm64-v8a.apk"
        self.assertEqual(release.derive_platform(name, "1.0.2.2"), "android-arm64-v8a")

    def test_zip_platform_with_variant(self):
        release.PROJECT = "ColorApkExtractor"
        self.assertEqual(
            release.derive_platform("ColorApkExtractor-1.0.0.11-linux-x86_64-wsl.zip", "1.0.0.11"),
            "linux-x86_64-wsl",
        )

    def test_invalid_tail_rejected(self):
        legacy = release.PROJECT + "-1.0.2.0-android-arm64-" "release.apk"
        for name in ("CalorieDiary-1.0.2.2-freebsd-apk.apk", legacy):
            with self.assertRaises(SystemExit):
                release.derive_platform(name, name.split("-")[1])

    def test_artifact_name(self):
        self.assertEqual(
            release.artifact_name("1.0.2.2"),
            f"{release.PROJECT}-1.0.2.2-android-arm64-v8a.apk",
        )


class FetchVersionJsonTest(unittest.TestCase):
    """钉住三种服务器响应语义（旧 test-determine-version.sh 的假 curl 对应用例）。"""

    def setUp(self):
        release.PROJECT = "CalorieDiary"
        self._sleep = release.time.sleep
        release.time.sleep = lambda _s: None

    def tearDown(self):
        release.time.sleep = self._sleep

    def test_object_not_found_is_first_release(self):
        body = '{"code":500,"message":"failed to get obj: object not found","data":null}'
        with unittest.mock.patch.object(release, "http_get", return_value=body):
            self.assertIsNone(release.fetch_version_json("beta"))

    def test_ok_reads_raw_url_then_manifest(self):
        api = '{"code":200,"message":"success","data":{"raw_url":"https://example.invalid/version.json"}}'
        manifest = '{"versionName":"1.0.2.2","commit":"deadbeef"}'
        responses = iter([api, manifest])
        with unittest.mock.patch.object(release, "http_get", side_effect=lambda *a, **k: next(responses)):
            doc = release.fetch_version_json("beta")
        self.assertEqual(doc["versionName"], "1.0.2.2")
        self.assertEqual(doc["commit"], "deadbeef")

    def test_network_failure_fails_closed(self):
        with unittest.mock.patch.object(release, "http_get", side_effect=OSError("boom")):
            with self.assertRaises(SystemExit):
                release.fetch_version_json("beta")

    def test_spa_html_fails_closed(self):
        with unittest.mock.patch.object(release, "http_get", return_value="<!doctype html><html>SPA</html>"):
            with self.assertRaises(SystemExit):
                release.fetch_version_json("beta")


class ManifestTest(unittest.TestCase):
    def setUp(self):
        release.PROJECT = "CalorieDiary"

    def test_manifest_shape(self):
        import tempfile, os
        with tempfile.TemporaryDirectory() as tmp:
            fname = f"{release.PROJECT}-1.0.2.2-android-arm64-v8a.apk"
            path = os.path.join(tmp, fname)
            open(path, "wb").write(b"apk-bytes")
            doc = release.build_manifest([path], "1.0.2.2", 1000202, "beta", "notes", "abc123")
        self.assertEqual(doc["schemaVersion"], 2)
        self.assertEqual(doc["versionName"], "1.0.2.2")
        self.assertEqual(doc["versionCode"], 1000202)
        self.assertEqual(doc["channel"], "beta")
        self.assertEqual(doc["commit"], "abc123")
        self.assertNotIn("minBetaVersionCode", doc)
        art = doc["artifacts"][0]
        self.assertEqual(art["platform"], "android-arm64-v8a")
        self.assertEqual(art["fileName"], fname)
        self.assertEqual(art["url"], f"https://storage.horatio.cn/{release.PROJECT}/beta/1.0.2.2/{fname}")
        self.assertEqual(art["size"], 9)
        self.assertEqual(len(art["sha256"]), 64)

    def test_manifest_has_no_beta_floor(self):
        # beta 门槛已迁到 policy.json；version.json 只留产物与校验信息
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, f"{release.PROJECT}-1.0.2.3-android-arm64-v8a.apk")
            open(path, "wb").write(b"apk-bytes")
            doc = release.build_manifest([path], "1.0.2.3", 1000203, "beta", "", "")
        self.assertNotIn("minBetaVersionCode", doc)


class PolicyTest(unittest.TestCase):
    def _write(self, doc):
        fh = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
        json.dump(doc, fh)
        fh.close()
        self.addCleanup(os.unlink, fh.name)
        return fh.name

    def test_read_policy_source(self):
        path = self._write({"schemaVersion": 1, "minSupportedVersionCode": 1000300})
        self.assertEqual(release.read_policy_source(path), {
            "schemaVersion": 1,
            "minSupportedVersionCode": 1000300,
        })

    def test_read_policy_source_ignores_extra_fields(self):
        path = self._write({
            "schemaVersion": 1,
            "minSupportedVersionCode": 1000300,
            "betaMinSupportedVersionCode": 1000402,
            "revision": 4,
        })
        self.assertEqual(release.read_policy_source(path), {
            "schemaVersion": 1,
            "minSupportedVersionCode": 1000300,
        })

    def test_read_policy_source_rejects_bad_values(self):
        base = {"schemaVersion": 1, "minSupportedVersionCode": 1000300}
        cases = [
            dict(base, schemaVersion=2),
            dict(base, minSupportedVersionCode=-1),
            dict(base, minSupportedVersionCode="1000300"),
            {"schemaVersion": True, "minSupportedVersionCode": 1000300},
        ]
        for doc in cases:
            with self.assertRaises(SystemExit):
                release.read_policy_source(self._write(doc))

    def test_merge_beta_versions_seeds_and_caps(self):
        self.assertEqual(release.merge_beta_versions(1000326, 1000325, []), [1000326, 1000325])
        self.assertEqual(
            release.merge_beta_versions(1000327, 1000326, [1000326, 1000325]),
            [1000327, 1000326, 1000325],
        )
        self.assertEqual(
            release.merge_beta_versions(1000328, 1000327, [1000327, 1000326, 1000325]),
            [1000328, 1000327, 1000326],
        )
        self.assertEqual(release.merge_beta_versions(1000328, 1000328, [1000327]), [1000328, 1000327])

    def test_policy_floor_is_oldest(self):
        self.assertEqual(release.policy_floor([1000327, 1000326, 1000325]), 1000325)
        self.assertEqual(release.policy_floor([]), 0)

    def test_build_policy_doc_increments_revision(self):
        doc = release.build_policy_doc(
            {"revision": 4}, 1000300, 1000325, [1000327, 1000326, 1000325]
        )
        self.assertEqual(doc["revision"], 5)
        self.assertEqual(doc["minSupportedVersionCode"], 1000300)
        self.assertEqual(doc["betaMinSupportedVersionCode"], 1000325)
        self.assertEqual(doc["betaVersions"], [1000327, 1000326, 1000325])
        self.assertIn("updatedAt", doc)

    def test_build_policy_doc_caps_history(self):
        doc = release.build_policy_doc({}, 1000300, 1000325, [1, 2, 3, 4])
        self.assertEqual(doc["revision"], 1)
        self.assertEqual(doc["betaVersions"], [1, 2, 3])

    def test_validate_floors(self):
        release.validate_stable_floor(1000300, 1000300)
        release.validate_beta_floor(1000325, 1000326)
        with self.assertRaises(SystemExit):
            release.validate_stable_floor(1000401, 1000400)
        for args in ((0, 1000400), (1000401, 1000400), (1000400, 0)):
            with self.assertRaises(SystemExit):
                release.validate_beta_floor(*args)


class RemoteScriptArgsTest(unittest.TestCase):
    def test_empty_arg_survives_quoting(self):
        calls = []
        remote = release.Remote.__new__(release.Remote)
        remote.opts = []
        with unittest.mock.patch.object(release.Remote, "target", new_callable=unittest.mock.PropertyMock,
                                        return_value="u@h"), \
             unittest.mock.patch.object(release, "run", side_effect=lambda cmd, **kw: calls.append(cmd)):
            remote.run_script("echo hi", ["a", "", "b c"])
        self.assertEqual(calls[0][-1], "bash -s -- a '' 'b c'")


class ControlTokenTest(unittest.TestCase):
    def test_skip_tokens_are_stripped_from_copy(self):
        self.assertEqual(release.clean_text("[skip release] 只看标题行"), "只看标题行")
        self.assertEqual(release.clean_text("修复闪退 [skip ci]"), "修复闪退")
        self.assertEqual(release.clean_text("[skip changelog] 内部改动"), "内部改动")

    def test_normal_brackets_survive(self):
        self.assertEqual(release.clean_text("支持 [实验] 功能"), "支持 [实验] 功能")


class SkipMarkerTest(unittest.TestCase):
    def test_subject_marker(self):
        for subject in ("chore(release): 1.0.3 [skip release]", "[skip release] chore: bump",
                        "chore: bump [Skip Release]"):
            self.assertTrue(release.has_skip_release(subject), subject)

    def test_plain_subject_is_not_skipped(self):
        for subject in ("chore: bump", "docs: 更新说明"):
            self.assertFalse(release.has_skip_release(subject), subject)


class DecideReleaseTest(unittest.TestCase):
    def test_version_untouched_is_beta(self):
        mode, _ = release.decide_release(False, "1.0.4.0", "", False, False)
        self.assertEqual(mode, "beta")

    def test_version_bump_is_stable(self):
        mode, tag = release.decide_release(True, "1.0.5.0", "1.0.4.0", False, False)
        self.assertEqual(mode, "stable")
        self.assertEqual(tag, "1.0.5.0")

    def test_skip_marker_wins(self):
        mode, _ = release.decide_release(True, "1.0.5.0", "1.0.4.0", False, True)
        self.assertEqual(mode, "beta")

    def test_existing_tag_skips(self):
        mode, _ = release.decide_release(True, "1.0.5.0", "1.0.4.0", True, False)
        self.assertEqual(mode, "skip")

    def test_same_version_skips(self):
        mode, _ = release.decide_release(True, "1.0.4.0", "1.0.4.0", False, False)
        self.assertEqual(mode, "skip")

    def test_lower_version_is_invalid(self):
        mode, _ = release.decide_release(True, "1.0.2.0", "1.0.4.0", False, False)
        self.assertEqual(mode, "invalid")

    def test_three_segment_version_is_invalid(self):
        mode, _ = release.decide_release(True, "1.0.5", "1.0.4.0", False, False)
        self.assertEqual(mode, "invalid")


class VersionPatternTest(unittest.TestCase):
    def test_four_segment_target_is_valid(self):
        for name in ("1.0.2.0", "1.0.2.9", "3.1.4", "1.0.0-rc.1"):
            self.assertIsNotNone(release.VERSION_RE.fullmatch(name), name)

    def test_path_traversal_rejected(self):
        for name in ("../1.0.2.0", "1.0.2.0/..", "1.0"):
            self.assertIsNone(release.VERSION_RE.fullmatch(name), name)


class VersionCodeTest(unittest.TestCase):
    def test_formula(self):
        self.assertEqual(release.version_code("1.0.2.0"), 1_000_200)
        self.assertEqual(release.version_code("1.2.34.99"), 1_020_000 + 3_400 + 99)


class ReadVersionFileTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def _write(self, body):
        path = os.path.join(self.tmp.name, "VERSION")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(body)
        return path

    def test_four_segment_zero_build_accepted(self):
        self.assertEqual(release.read_version_file(self._write("1.0.4.0\n")), "1.0.4.0")

    def test_three_segment_rejected(self):
        with self.assertRaises(SystemExit):
            release.read_version_file(self._write("1.0.4"))

    def test_nonzero_build_rejected(self):
        with self.assertRaises(SystemExit):
            release.read_version_file(self._write("1.0.4.7"))


if __name__ == "__main__":
    unittest.main(verbosity=1)
