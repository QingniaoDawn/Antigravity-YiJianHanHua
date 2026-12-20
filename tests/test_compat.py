"""只使用临时样本。运行 python -I -B tests/test_compat.py，不启动客户端或访问网络。"""
import contextlib
import hashlib
import json
import io
import time
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import localize as app


class Compatibility(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name) / "汉化 (测试) ! & é"
        self.src = self.base / "sample"
        self.src.mkdir(parents=True)
        (self.src / "package.json").write_text(
            '{"name":"antigravity","version":"2.40.0"}', encoding="utf-8")
        self.res = self.base / "resources"
        self.res.mkdir()
        self.asar = str(self.res / "app.asar")
        self.bak = self.asar + ".bak"
        (self.src / "a.js").write_bytes(b"123")
        app.asar_pack_py(str(self.src), self.asar)
        out = contextlib.redirect_stdout(io.StringIO())
        out.__enter__()
        self.addCleanup(out.__exit__, None, None, None)

    def test_linux_app_name_and_launch_target(self):
        exe = self.base / "antigravity-app"
        exe.touch()
        exe.chmod(0o755)
        with patch.multiple(app, IS_WIN=False, IS_MAC=False, IS_LINUX=True, LINUX_PATHS=[]), \
                patch.object(shutil, "which", side_effect=lambda n: str(exe) if n == exe.name else None), \
                patch.object(app.subprocess, "Popen") as launch, patch.object(app.time, "sleep"):
            self.assertTrue(os.path.samefile(app.find_resources(), self.res))
            app.launch_app(str(self.res))
            self.assertEqual(launch.call_args[0][0], [str(exe)])
            launch.reset_mock()
            other = self.base / "other" / "resources"
            other.mkdir(parents=True)
            app.launch_app(str(other))
            launch.assert_not_called()

    def test_install_paths(self):
        exe = self.base / "Antigravity.exe"
        exe.touch()
        for p in (self.base, exe, self.res, self.asar):
            self.assertTrue(os.path.samefile(app.find_resources(str(p)), self.res))
        package = self.base / "Demo.app"
        target = package / "Contents/Resources"
        target.mkdir(parents=True)
        shutil.copyfile(self.asar, target / "app.asar")
        for p in (package, package / "Contents", target):
            self.assertTrue(os.path.samefile(app.find_resources(str(p)), target))

    def test_multiple_or_custom_windows_paths(self):
        other = self.base / "alt"
        (other / "resources").mkdir(parents=True)
        shutil.copyfile(self.asar, other / "resources/app.asar")
        for dirs, answer in [([self.base, self.base, other], "2"), ([], '"' + str(other) + '"')]:
            with patch.multiple(app, IS_WIN=True, IS_MAC=False, IS_LINUX=False, WIN_PATHS=dirs), \
                    patch("builtins.input", return_value=answer):
                self.assertTrue(os.path.samefile(app.find_resources(interactive=True), other / "resources"))

    def test_exact_external_and_executable_files(self):
        d = self.src / "lib"
        d.mkdir()
        (d / "one").write_bytes(b"x")
        (d / "two").write_bytes(b"y")
        app.asar_pack_py(str(self.src), self.asar, ["lib"], {"a.js"}, {"lib/one"})
        self.assertEqual(app.get_unpacked_set(self.asar), {"lib/one"})
        self.assertEqual(app._asar_paths_with_flag(self.asar, "executable"), {"a.js"})
        self.assertFalse(app.asar_verify_archive(self.asar, str(self.src), {"lib/one"}))
        self.assertEqual(app._app_identity(self.asar), "2.40.0")

    def test_same_length_corruption(self):
        header = app.read_asar_header(self.asar)
        offset = int(header["files"]["a.js"]["offset"])
        with open(self.asar, "r+b") as f:
            f.seek(8)
            base = int.from_bytes(f.read(4), "little") + 12
            f.seek(base + offset)
            f.write(b"321")
        with self.assertRaises(ValueError):
            app._app_identity(self.asar)

    def test_read_only_backup(self):
        with patch.multiple(app, IS_WIN=True, IS_MAC=False, IS_LINUX=False), \
                patch.object(app.shutil, "copy2", side_effect=PermissionError), \
                self.assertRaises(PermissionError):
            app.ensure_backup(self.asar)
        self.assertFalse(os.path.exists(self.bak))
        self.assertEqual(app._app_identity(self.asar), "2.40.0")

    def test_mac_permission_copy_preserves_source(self):
        def move(tmp, dst):
            self.assertNotEqual(tmp, self.asar)
            shutil.move(tmp, dst)
            return True
        with patch.multiple(app, IS_MAC=True, ISOLATED=False), \
                patch.object(app, "_mac_replace_with_admin", side_effect=move):
            self.assertTrue(app._mac_copy_with_admin(self.asar, self.bak))
            self.assertEqual(app._sha256_file(self.asar), app._sha256_file(self.bak))

    def test_mac_wildcard_ignores_other_app(self):
        other = self.base / "Other.app/Contents/Resources"
        other.mkdir(parents=True)
        (other / "app.asar").write_bytes(b"other")
        with patch.multiple(app, IS_WIN=False, IS_MAC=True, IS_LINUX=False,
                            MAC_PATHS=[], MAC_PATTERNS=["synthetic"]), \
                patch("glob.glob", return_value=[str(other), str(self.res)]):
            self.assertEqual(app.find_resources(), str(self.res))

    def test_node_selection(self):
        for found, ver, usable in [(None, None, False), ("node", None, False),
                                    ("node", "v12.0.0", False), ("node", "v18.0.0", True)]:
            with patch.multiple(app, IS_MAC=False, NODE_OK=False, NODE_PROBED=False,
                                NODE_BIN=None, NODE_INFO="", USE_NPX=False), \
                    patch.object(app.shutil, "which", return_value=found), \
                    patch.object(app, "_probe_node", return_value=ver), \
                    patch.object(app, "probe_npm_cache") as npm:
                self.assertIsNone(app.check_env())
                self.assertEqual(app.NODE_OK, usable)
                npm.assert_not_called()

    def test_isolation(self):
        with patch.multiple(app, ISOLATED=True, IS_LINUX=True), \
                patch.object(app.subprocess, "run") as run:
            self.assertEqual(app.plugin_asset_roots(), [])
            self.assertFalse(app._linux_replace_with_admin(self.asar, self.bak))
            app.kill_processes(True, str(self.res))
            run.assert_not_called()

    def test_missing_plugins(self):
        self.assertEqual(app.patch_plugin_ui({}, [], roots=[]), 0)
        self.assertEqual(app.restore_plugin_ui([], roots=[]), 0)

    def test_custom_reply_rule_is_preserved(self):
        p = self.base / app.RULE_NAME
        p.write_bytes(b"custom text")
        with patch.object(app, "rules_dir", return_value=str(self.base)):
            app.cmd_chinese_output(True)
            self.assertEqual(p.read_bytes(), b"custom text")

    def asset(self, name, tag="v9.1.2"):
        base = f"https://github.com/{app.UPDATE_REPO}/releases/download/{tag}/"
        return {"name": name, "browser_download_url": base + name, "size": 3}

    def test_update_asset_selection(self):
        assets = [self.asset(f"Antigravity-YiJianHanHua-{p}-v9.1.2.zip")
                  for p in ("linux", "windows", "mac")]
        for p in ("linux", "windows", "mac"):
            with patch.multiple(app, IS_WIN=p == "windows", IS_MAC=p == "mac", IS_LINUX=p == "linux"):
                self.assertIn("-" + p + "-", app._pick_zip(assets, "v9.1.2")["name"])
                self.assertIsNone(app._pick_zip(assets * 2, "v9.1.2"))
                self.assertIsNone(app._pick_zip(assets, "v9.1.3"))
                self.assertIsNone(app._pick_zip([dict(a, browser_download_url="invalid") for a in assets], "v9.1.2"))

    def test_update_command(self):
        name = "Antigravity-YiJianHanHua-windows-v9.1.2.zip"
        zip_asset = self.asset(name)
        sums = self.asset("SHA256SUMS.txt")
        release = {"tag_name": "v9.1.2", "assets": [zip_asset, sums]}
        line = (hashlib.sha256(b"zip").hexdigest() + "  " + name + "\n").encode()
        dest = self.base / name
        with patch.multiple(app, IS_WIN=True, IS_MAC=False, IS_LINUX=False), \
                patch.object(app, "_desktop_dir", return_value=str(self.base)), \
                patch.object(app, "_http_get") as api, patch.object(app.urllib.request, "urlopen") as net:
            for bad in (None, [], {"tag_name": "v9.1.2-rc1"}, dict(release, prerelease=True),
                        dict(release, assets=[zip_asset]), dict(release, assets=[None])):
                api.side_effect = [bad]
                app.cmd_check_update(True)
                net.assert_not_called()
            for bad in (b"", line * 2, b"wrong  " + name.encode(), TimeoutError()):
                api.side_effect = [release, bad]
                app.cmd_check_update(True)
                net.assert_not_called()
            for raw in (b"", b"ab", b"bad", b"four", KeyboardInterrupt()):
                api.side_effect = [release, line]
                net.side_effect = [raw if isinstance(raw, BaseException) else io.BytesIO(raw)]
                app.cmd_check_update(True)
                self.assertFalse(dest.exists())
                self.assertFalse(list(self.base.glob("*.part")))
            dest.write_bytes(b"user")
            api.side_effect = [release, line]
            net.side_effect = [io.BytesIO(b"zip")]
            app.cmd_check_update(True)
            self.assertEqual(dest.read_bytes(), b"user")
            self.assertEqual(dest.with_name(dest.stem + "(1).zip").read_bytes(), b"zip")

    def test_download_collision(self):
        d = self.base / "test.zip"
        d.write_bytes(b"existing")
        for i in range(1, 100):
            (self.base / f"test({i}).zip").touch()
        self.assertEqual(Path(app._unique_path(str(d))).name, "test(100).zip")
        with patch.object(app.urllib.request, "urlopen", return_value=io.BytesIO(b"zip")):
            ok, err = app._download_to(app.UPDATE_PAGE, str(d), 3, hashlib.sha256(b"zip").hexdigest())
        self.assertFalse(ok)
        self.assertEqual(d.read_bytes(), b"existing")
        self.assertFalse(list(self.base.glob("*.part")))

    def test_long_running_instance(self):
        with patch.object(app.tempfile, "gettempdir", return_value=str(self.base)):
            lock = app.acquire_lock()
            try:
                os.utime(lock, (time.time() - 900,) * 2)
                with self.assertRaises(SystemExit):
                    app.acquire_lock()
                self.assertTrue(os.path.isfile(lock))
            finally:
                app.release_lock(lock)

    def test_restore_stops_on_change(self):
        for target in (self.asar, self.bak):
            (self.src / "a.js").write_bytes(b"original")
            app.asar_pack_py(str(self.src), self.bak)
            (self.src / "a.js").write_bytes(app.MARKER_CHECK)
            app.asar_pack_py(str(self.src), self.asar)
            original = Path(self.asar).read_bytes()
            def change(**kwargs):
                Path(target).write_bytes(b"new")
            with patch.multiple(app, IS_MAC=False), patch.object(app, "kill_processes", side_effect=change), \
                    patch.object(app, "restore_plugin_ui") as plugins, self.assertRaises(SystemExit):
                app.cmd_restore(str(self.res), True)
            plugins.assert_not_called()
            self.assertEqual(Path(self.asar).read_bytes(), b"new" if target == self.asar else original)

    def test_missing_files_before_writes(self):
        with patch.multiple(app, IS_MAC=False), patch.object(app, "kill_processes") as kill, \
                patch.object(app, "ensure_backup", wraps=app.ensure_backup) as backup:
            app.asar_pack_py(str(self.src), self.asar, ["a.js"])
            Path(self.asar + ".unpacked", "a.js").unlink()
            with self.assertRaises(SystemExit):
                app.cmd_apply(str(self.res), None, True)
            backup.assert_not_called()
            (self.src / "a.js").write_bytes(app.MARKER_CHECK)
            app.asar_pack_py(str(self.src), self.asar)
            with self.assertRaises(SystemExit):
                app.cmd_apply(str(self.res), None, True)
            kill.assert_not_called()
            self.assertFalse(Path(self.bak).exists())

    def test_mac_requires_bundle_layout(self):
        root = self.base / "Renamed.app"
        res = root / "Contents" / "Resources"
        res.mkdir(parents=True)
        with patch.object(app, "IS_MAC", True):
            self.assertIsNone(app.find_app_bundle(str(res)))
            (res.parent / "Info.plist").touch()
            self.assertTrue(root.samefile(app.find_app_bundle(str(res))))
            copy = res / "copy" / "resources"
            copy.mkdir(parents=True)
            self.assertIsNone(app.find_app_bundle(str(copy)))

    def test_mac_preflight_and_signing(self):
        with patch.multiple(app, IS_MAC=True, IS_WIN=False, IS_LINUX=False), \
                patch.object(app, "_codesign_available", return_value=False), \
                patch.object(app, "kill_processes") as kill:
            self.assertFalse(app.mac_post_deploy(str(self.res), True))
            with self.assertRaises(SystemExit):
                app.cmd_apply(str(self.res), None, True)
            kill.assert_not_called()
            self.assertFalse(Path(self.bak).exists())

    def test_cleanup_respects_other_instances(self):
        foreign = self.res / "app.asar.agyzh.99999999.tmp"
        foreign.write_bytes(b"held")
        work = self.base / "empty"
        work.mkdir()
        app.cleanup_temp(str(self.res), str(work))
        self.assertTrue(foreign.exists())

    def test_log_redaction(self):
        for sample in [r"C:\Users\Example Name\test", "/Users/Example Name/test",
                       "/home/Example Name/test", "token=Example", "Bearer Example",
                       '{"token":"Example"}', 'api_key="two words Example"',
                       "https://test:Example@example.invalid", "Authorization: Basic Example"]:
            self.assertNotIn("Example", app._scrub_identity(sample))

    def test_external_same_size_and_legacy_document(self):
        app.asar_pack_py(str(self.src), self.asar, ["a.js"])
        current = {}
        version = app._app_identity(self.asar, current)
        app._verify_resources(self.asar, version, current)
        Path(self.asar + ".unpacked", "a.js").write_bytes(b"321")
        with self.assertRaises(ValueError):
            app._verify_resources(self.asar, version, current)
        missing = {"manual.md": (3, None, True)}
        app._verify_resources(self.asar, "2.28.1", {}, missing)
        with self.assertRaises(ValueError):
            app._verify_resources(self.asar, version, {}, missing)

    def test_wrong_build_same_version(self):
        (self.src / "a.js").write_bytes(app.MARKER_CHECK)
        app.asar_pack_py(str(self.src), self.asar)
        (self.src / "a.js").write_bytes(b"original")
        (self.src / "other.js").write_bytes(b"other")
        app.asar_pack_py(str(self.src), self.bak)
        original = Path(self.asar).read_bytes()
        with patch.object(app, "kill_processes") as kill, patch.object(app, "IS_MAC", False):
            with self.assertRaises(SystemExit):
                app.cmd_restore(str(self.res), True)
            with self.assertRaises(SystemExit):
                app.cmd_apply(str(self.res), None, True)
            kill.assert_not_called()
        self.assertEqual(Path(self.asar).read_bytes(), original)

    def test_backup_binding_with_same_manifest(self):
        dist = self.src / "dist"
        dist.mkdir()
        preload = dist / "preload.js"
        preload.write_text("const api = 1;", encoding="utf-8")
        app.asar_pack_py(str(self.src), self.bak)
        sha = app._sha256_file(self.bak)
        app.patch_all(str(self.src), "void 0;", {}, [], original_sha=sha)
        app.asar_pack_py(str(self.src), self.asar)
        self.assertTrue(app._backup_bound(self.asar, sha))
        preload.write_text("const api = 2;", encoding="utf-8")
        app.asar_pack_py(str(self.src), self.bak)
        self.assertEqual(app._app_identity(self.asar), app._app_identity(self.bak))
        with self.assertRaises(ValueError):
            app._backup_bound(self.asar, app._sha256_file(self.bak))
        with patch.object(app, "IS_MAC", False), patch.object(app, "kill_processes") as kill:
            with self.assertRaises(SystemExit):
                app.cmd_restore(str(self.res), True)
            kill.assert_not_called()

    def test_readback_subset_and_full_validation(self):
        dist = self.src / "dist"
        dist.mkdir()
        (dist / "menu.js").write_bytes(b"menu")
        (dist / "other.js").write_bytes(b"other")
        app.asar_pack_py(str(self.src), self.asar)
        out = self.base / "verify"
        self.assertEqual(app.asar_extract_py(self.asar, out, {"dist/menu.js"}), (1, [], []))
        self.assertEqual((out / "dist/menu.js").read_bytes(), b"menu")
        self.assertFalse((out / "dist/other.js").exists())
        self.assertFalse((out / "a.js").exists())
        with open(self.asar, "r+b") as f:
            data = f.read()
            f.seek(data.rindex(b"other"))
            f.write(b"error")
        with self.assertRaises(ValueError):
            app._app_identity(self.asar)
        self.assertTrue(app.asar_verify_archive(self.asar, self.src))

    def test_engine_and_dictionary_checked_before_backup(self):
        valid = app.load_asset_text("zh_data.json", app.DATA_PATH)
        for engine, data in [("void 0;", valid), ("/*__AGY_ZH_DATA__*/ {}", "{}"),
                             ("/*__AGY_ZH_DATA__*/ {}", "[")]:
            with patch.object(app, "load_asset_text", side_effect=[engine, data]), \
                    patch.object(app, "ensure_backup") as backup, patch.object(app, "kill_processes") as kill:
                with self.assertRaises(SystemExit):
                    app.cmd_apply(str(self.res), None, True)
                backup.assert_not_called()
                kill.assert_not_called()

    def test_invalid_translation_entries_stop_before_changes(self):
        valid = {"exact": {"Save": "保存"}, "menuMap": {"File": "文件"}, "regex": []}
        app._validate_translation_data(valid)
        for damaged in ({"exact": {"Save": None}}, {"regex": [{"pattern": "x"}]},
                        {"core": []}, {"exempt": [None]}, {"mentionCategories": 1},
                        {"staticPatches": {"x.js": [{"find": "", "replace": "x"}]}},
                        {"staticPatches": {"../other": []}}, {"pluginPatches": {"a\\b": []}},
                        {"pluginPatches": {"test.js": [{"f": "x", "r": 1}]}}):
            data = json.dumps(dict(valid, **damaged))
            with self.subTest(field=next(iter(damaged))), \
                    patch.object(app, "load_asset_text", side_effect=["/*__AGY_ZH_DATA__*/ {}", data]), \
                    patch.object(app, "ensure_backup") as backup, patch.object(app, "kill_processes") as kill:
                with self.assertRaises(SystemExit):
                    app.cmd_apply(str(self.res), None, True)
                backup.assert_not_called()
                kill.assert_not_called()

    def test_plugin_rechecks_backup_after_metadata(self):
        root = self.base
        p = root / "page.html"
        p.write_bytes(b"<b>Save</b>")
        bak = Path(str(p) + app.PLUGIN_UI_SUFFIX)
        data = {"pluginPatches": {"page.html": [{"f": "Save", "r": "保存"}]}}
        write = app._plugin_atomic_write_text

        def change(path, text, *args):
            result = write(path, text, *args)
            if str(path).endswith(".json"):
                bak.write_bytes(b"changed")
            return result

        with patch.object(app, "_plugin_atomic_write_text", side_effect=change):
            self.assertEqual(app.patch_plugin_ui(data, [], [str(root)]), 0)
        self.assertEqual(p.read_bytes(), b"<b>Save</b>")
        self.assertEqual(bak.read_bytes(), b"changed")

    def test_plugin_interrupted_upgrade(self):
        p = self.base / "test.html"
        raw = b"<b>Save</b><b>Open</b>"
        p.write_bytes(raw)
        roots = [str(self.base)]
        old = [{"f": "Save", "r": "保存"}]
        rows = {p.name: old + [{"f": "Open", "r": "打开"}]}
        write = app._plugin_atomic_write_text

        def interrupt(path, *args):
            if path == str(p):
                raise InterruptedError("模拟插件升级被打断")
            return write(path, *args)

        for retry in (False, True):
            self.assertEqual(app.patch_plugin_ui({"pluginPatches": {p.name: old}}, [], roots), 1)
            with patch.object(app, "_plugin_atomic_write_text", side_effect=interrupt):
                self.assertEqual(app.patch_plugin_ui({"pluginPatches": rows}, [], roots), 0)
            self.assertEqual(p.read_text(encoding="utf-8"), "<b>保存</b><b>Open</b>")
            if retry:
                self.assertEqual(app.patch_plugin_ui({"pluginPatches": rows}, [], roots), 1)
                self.assertEqual(p.read_text(encoding="utf-8"), "<b>保存</b><b>打开</b>")
                record = Path(str(p) + app.PLUGIN_UI_SUFFIX + ".json")
                self.assertNotIn("previousTranslated", json.loads(record.read_bytes()))
            with patch.object(app, "_plugin_patches", return_value=rows):
                self.assertEqual(app.restore_plugin_ui([], roots), 1)
            self.assertEqual(p.read_bytes(), raw)

    def test_plugin_preserves_concurrent_writes(self):
        for name, suffix in (("bak.html", ""), ("meta.html", ".json")):
            p = self.base / name
            p.write_bytes(b"<b>Save</b>")
            target = Path(str(p) + app.PLUGIN_UI_SUFFIX + suffix)
            write = app._plugin_atomic_write_text if suffix else app._plugin_atomic_backup

            def change(*args):
                target.write_bytes(b"external")
                return write(*args)

            data = {"pluginPatches": {name: [{"f": "Save", "r": "保存"}]}}
            with patch.object(app, write.__name__, side_effect=change):
                self.assertEqual(app.patch_plugin_ui(data, [], [str(self.base)]), 0)
            self.assertEqual(p.read_bytes(), b"<b>Save</b>")
            self.assertEqual(target.read_bytes(), b"external")

    def test_plugin_legacy_replay(self):
        # 老版插件没有哈希记录。只能接受整份内容与旧规则回放完全一致的文件。
        original = b"<b>Save</b><b>Open</b>"
        rows = [{"f": "Save", "r": "保存"}, {"f": "Open", "r": "打开", "since": "1.25.0"}]
        live, bak, meta = [self.base / f for f in ("live", "bak", "meta")]
        bak.write_bytes(original)
        live.write_bytes("<b>保存</b><b>Open</b>".encode())
        self.assertEqual(app._plugin_pair(live, bak, meta, rows)[:2], ("ours", original))
        live.write_bytes(live.read_bytes() + b"!")
        self.assertEqual(app._plugin_pair(live, bak, meta, rows)[0], "changed")

    def test_plugin_private_temps_and_restore_record(self):
        p = self.base / "sample.html"
        p.write_bytes(b"<b>Save</b>")
        bak = Path(str(p) + app.PLUGIN_UI_SUFFIX)
        meta = Path(str(bak) + ".json")
        roots = [str(self.base)]
        rows = {p.name: [{"f": "Save", "r": "保存"}]}
        pending = [Path(str(x) + app.PLUGIN_UI_TMP) for x in (p, bak, meta)]
        for path in pending:
            path.write_bytes(b"existing")
        self.assertEqual(app.patch_plugin_ui({"pluginPatches": rows}, [], roots), 1)
        for path in pending:
            self.assertEqual(path.read_bytes(), b"existing")
        translated = p.read_bytes()

        def change_record(src, dest):
            meta.write_bytes(b"updated")
            raise PermissionError

        with patch.object(app, "IS_WIN", True), patch.object(app.time, "sleep"), \
                patch.object(app, "_plugin_patches", return_value=rows), \
                patch.object(app.os, "replace", side_effect=change_record) as write:
            self.assertEqual(app.restore_plugin_ui([], roots), 0)
            self.assertEqual(write.call_count, 1)
        self.assertEqual(meta.read_bytes(), b"updated")
        self.assertEqual(p.read_bytes(), translated)
        self.assertEqual(bak.read_bytes(), b"<b>Save</b>")

    def test_plugin_restore_rechecks_backup(self):
        root = self.base / "plugin"
        root.mkdir()
        p = root / "file.html"
        p.write_bytes(b"<b>Save</b>")
        bak = Path(str(p) + app.PLUGIN_UI_SUFFIX)
        rows = {"file.html": [{"f": "Save", "r": "保存"}]}
        self.assertEqual(app.patch_plugin_ui({"pluginPatches": rows}, [], [str(root)]), 1)
        translated = p.read_bytes()
        def replace(src, dest):
            bak.write_bytes(b"new file")
            raise PermissionError
        with patch.object(app, "IS_WIN", True), patch.object(app.time, "sleep"), \
                patch.object(app, "_plugin_patches", return_value=rows), \
                patch.object(app.os, "replace", side_effect=replace) as write, \
                patch.object(app, "plugin_asset_roots", return_value=[str(root)]):
            self.assertEqual(app.restore_plugin_ui([]), 0)
            self.assertEqual(write.call_count, 1)
            conflicts = []
            self.assertEqual(app.plugin_ui_state(conflicts), 0)
            self.assertEqual(conflicts, ["file.html"])
        self.assertEqual(p.read_bytes(), translated)
        self.assertEqual(bak.read_bytes(), b"new file")

    def test_title_retries_preserve_updates(self):
        server = self.res / "bin" / "language_server"
        server.parent.mkdir()
        backup = Path(str(server) + app.LS_BAK_SUFFIX)
        raw = b"|".join(o for _, o, _ in app.LS_TITLE_PATCHES)
        modified = b"|".join(r for _, _, r in app.LS_TITLE_PATCHES)
        def replace(src, dest):
            server.write_bytes(b"updated")
            raise OSError("busy")
        with patch.multiple(app, IS_MAC=False, IS_WIN=False, IS_LINUX=True), \
                patch.object(app.time, "sleep"), patch.object(app.os, "replace", side_effect=replace) as write:
            backup.write_bytes(raw)
            server.write_bytes(raw)
            app.patch_language_server(str(self.res), str(self.base), [])
            self.assertEqual(server.read_bytes(), b"updated")
            server.write_bytes(modified)
            self.assertFalse(app.restore_language_server(str(self.res)))
            self.assertEqual(write.call_count, 2)
            self.assertEqual(server.read_bytes(), b"updated")

    def test_mac_title_pair_and_rollback(self):
        server = self.res / "bin" / "language_server"
        server.parent.mkdir()
        backup = Path(str(server) + app.LS_BAK_SUFFIX)
        prefix = b"\xcf\xfa\xed\xfe" + b"x" * 5000
        original = prefix + b"|".join(o for _, o, _ in app.LS_TITLE_PATCHES) + b"y"*5000
        translated = prefix + b"|".join(r for _, _, r in app.LS_TITLE_PATCHES) + b"y"*5000
        with patch.multiple(app, IS_WIN=False, IS_MAC=True, IS_LINUX=False):
            server.write_bytes(translated + b"test-only")
            backup.write_bytes(b"not original")
            self.assertFalse(app.restore_language_server(str(self.res)))
            backup.write_bytes(original)
            self.assertTrue(app.restore_language_server(str(self.res)))
            self.assertEqual(server.read_bytes(), original)
            with patch.object(app, "_codesign_available", return_value=True), \
                    patch.object(app, "_mac_sign_once", return_value=(False, "mock failure")) as sign:
                app.patch_language_server(str(self.res), str(self.base), [])
                self.assertTrue(sign.called)
                self.assertEqual(server.read_bytes(), original)
                self.assertEqual(backup.read_bytes(), original)


if __name__ == "__main__":
    unittest.main(verbosity=2)
