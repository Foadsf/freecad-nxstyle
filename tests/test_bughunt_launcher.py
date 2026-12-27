# SPDX-License-Identifier: LGPL-2.1-or-later
"""Regression tests for the launcher/packaging/tools/CI bug hunt (LA-01..LA-43).

Each test names the finding it covers. Platform-specific C/shell/workflow fixes that cannot
run here are text guards, labelled as such; everything else is exercised directly.
"""

import argparse
import contextlib
import hashlib
import http.client
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "NXStyle"))
import launch_nx  # noqa: E402
from nxstyle import harness_result  # noqa: E402


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def text_of(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def symlink(target, link):
    """os.symlink, or a skip where the OS does not let this user make one (Windows without
    Developer Mode or elevation): the fixture cannot be built there."""
    try:
        os.symlink(target, link, target_is_directory=os.path.isdir(target))
    except OSError as e:
        if getattr(e, "winerror", None) != 1314:
            raise
        raise unittest.SkipTest("creating a symlink needs a privilege this user does not have")


class ProfileSafetyTests(unittest.TestCase):
    def test_la01_reset_refuses_markerless_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            docs = Path(tmp) / "docs"
            docs.mkdir()
            (docs / "keep.txt").write_text("x")
            with self.assertRaises(SystemExit):
                launch_nx.prepare_profile(docs, reset=True)
            self.assertEqual((docs / "keep.txt").read_text(), "x")

    def test_la01_reset_of_a_marked_profile_works(self):
        with tempfile.TemporaryDirectory() as tmp:
            profile = Path(tmp) / "p"
            paths = launch_nx.prepare_profile(profile)
            (paths["home"] / "user.cfg").write_text("old")
            launch_nx.prepare_profile(profile, reset=True)
            self.assertFalse((paths["home"] / "user.cfg").exists())

    def test_la01_home_is_not_a_profile(self):
        with tempfile.TemporaryDirectory() as tmp:
            # Path.home() reads HOME on POSIX and USERPROFILE on Windows
            with mock.patch.dict(os.environ, {"HOME": tmp, "USERPROFILE": tmp}):
                with self.assertRaises(SystemExit):
                    launch_nx.prepare_profile(Path(tmp), reset=True)
                self.assertEqual(os.listdir(tmp), [])

    def test_la02_symlinked_config_folder_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            profile, vanilla = Path(tmp) / "prof", Path(tmp) / "vanilla"
            profile.mkdir()
            vanilla.mkdir()
            symlink(vanilla, profile / "config")
            with self.assertRaises(SystemExit):
                launch_nx.prepare_profile(profile)

    def test_la02_copy_macros_never_writes_through_a_symlink(self):
        with tempfile.TemporaryDirectory() as tmp:
            src, target, outside = Path(tmp) / "src", Path(tmp) / "tgt", Path(tmp) / "outside.py"
            src.mkdir()
            target.mkdir()
            (src / "a.py").write_text("a")
            symlink(outside, target / "a.py")      # dangling: exists() is False, lexists is not
            result = launch_nx.copy_macros(src, target)
            self.assertEqual(result["copied"], [])
            self.assertFalse(outside.exists())

    @unittest.skipUnless(os.name == "nt", "APPDATA/LOCALAPPDATA are the Windows profile folders")
    def test_la11_appdata_vanilla_folders_are_protected(self):
        for name in ("APPDATA", "LOCALAPPDATA"):
            with self.subTest(name), tempfile.TemporaryDirectory() as tmp:
                with mock.patch.dict(os.environ, {name: tmp}):
                    with self.assertRaises(SystemExit):
                        launch_nx.prepare_profile(Path(tmp) / "FreeCAD" / "nx")

    @unittest.skipUnless(sys.platform.startswith("linux"), "XDG folders are used on Linux only")
    def test_la11_xdg_vanilla_folder_is_protected(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": tmp}):
                with self.assertRaises(SystemExit):
                    launch_nx.prepare_profile(Path(tmp) / "FreeCAD" / "nx")
                # a relative XDG value is ignored, not resolved against the cwd
                with mock.patch.dict(os.environ, {"XDG_DATA_HOME": "relative/path"}):
                    self.assertTrue(launch_nx.default_profile_root().is_absolute())

    def test_la12_env_cannot_override_profile_isolation(self):
        paths = {"home": Path("/p/config"), "data": Path("/p/data"), "temp": Path("/p/temp")}
        env = launch_nx.build_env(paths, {"FREECAD_USER_HOME": "/vanilla", "freecad_user_data": "/v2"})
        self.assertEqual(env["FREECAD_USER_HOME"], str(paths["home"]))
        self.assertEqual(env["FREECAD_USER_DATA"], str(paths["data"]))
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            launch_nx.main(["--env", "FREECAD_USER_HOME=/vanilla", "--dry-run"])

    def test_la19_atomic_write_refuses_symlink_and_seed_is_atomic(self):
        with tempfile.TemporaryDirectory() as tmp:
            target, link = Path(tmp) / "real", Path(tmp) / "link"
            symlink(target, link)
            with self.assertRaises(SystemExit):
                launch_nx._atomic_write(link, b"x")
            self.assertFalse(target.exists())


class DryRunAndResetOrderTests(unittest.TestCase):
    def fake_exe(self, tmp):
        exe = Path(tmp) / "freecad"
        exe.write_text("")
        return exe

    def test_la03_dry_run_install_and_headless_start_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = self.fake_exe(tmp)
            for flag, fn in (("--install-dfm-deps", "install_dfm_deps"), ("--headless-check", "headless_check")):
                with mock.patch.object(launch_nx, fn) as called, \
                        mock.patch.object(launch_nx, "_probe_version_rc") as probe, \
                        contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(launch_nx.main(["--freecad", str(exe), "--dry-run", flag]), 0)
                called.assert_not_called()
                probe.assert_not_called()

    def test_la03_dry_run_smoke_creates_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = self.fake_exe(tmp)
            out = Path(tmp) / "out"
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(launch_nx.main(["--freecad", str(exe), "--dry-run",
                                                  "--smoke-test", str(out)]), 0)
            self.assertFalse(out.exists())

    def test_la04_reset_decisions_do_not_come_from_the_deleted_profile(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = self.fake_exe(tmp)
            profile = Path(tmp) / "profile"
            pkg = profile / "data" / "Mod" / "s" / "strata"
            pkg.mkdir(parents=True)
            (pkg / "__init__.py").write_text("")
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                launch_nx.main(["--freecad", str(exe), "--profile", str(profile),
                                "--reset-profile", "--dry-run"])
            info = json.loads(out.getvalue())
            self.assertNotIn("installed in the NX profile", info["strata"])

    def test_la13_malformed_settings_types_fall_back(self):
        with self.assertRaises(ValueError):
            launch_nx.import_groups([1])
        self.assertIsNone(launch_nx.normal_dirs((1, 1, 0), {"config": 3}))
        with tempfile.TemporaryDirectory() as tmp:
            exe = self.fake_exe(tmp)
            profile = Path(tmp) / "profile"
            (profile / "config").mkdir(parents=True)
            (profile / "config" / "nxstyle.json").write_text(json.dumps(
                {"carbon": "x", "normal_profile": 3, "import_preferences": [1], "user_addons": "yes"}))
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                code = launch_nx.main(["--freecad", str(exe), "--profile", str(profile), "--dry-run"])
            self.assertEqual(code, 0)
            self.assertIn("ignored", out.getvalue())

    def test_la22_tutorials_default_and_validation(self):
        self.assertIn("BC", launch_nx.KNOWN_TUTORIALS)
        self.assertIn("AL", launch_nx.KNOWN_TUTORIALS)
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            launch_nx.main(["--tutorials", "G,ZZ", "--dry-run"])

    def test_la36_immediate_child_failure_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = self.fake_exe(tmp)
            child = [sys.executable, "-c", "import sys; sys.exit(3)"]   # runs on every OS
            sleep = time.sleep
            with mock.patch.object(launch_nx, "_probe_version_rc", return_value=((1, 1, 0), None)), \
                    mock.patch.object(launch_nx, "build_command", return_value=child), \
                    mock.patch.object(launch_nx.time, "sleep", lambda _s: sleep(5)), \
                    contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                code = launch_nx.main(["--freecad", str(exe), "--profile", str(Path(tmp) / "p")])
            self.assertEqual(code, 3)


class DiscoveryAndVersionTests(unittest.TestCase):
    def test_la14_version_from_path_is_anchored(self):
        self.assertIsNone(launch_nx.version_from_path(Path("/x/projects/2.5/bin/freecad")))
        self.assertEqual(launch_nx.version_from_path(Path("/opt/FreeCAD 1.0/bin/freecad")), (1, 0, 0))

    def test_la14_list_probes_nothing(self):
        with mock.patch.object(launch_nx, "candidate_executables", return_value=[Path("/x/freecad")]), \
                mock.patch.object(launch_nx, "_probe_version_rc") as probe:
            launch_nx.discover(probe=False)
            probe.assert_not_called()

    def test_la35_app_bundle_and_bad_freecad_exe(self):
        with tempfile.TemporaryDirectory() as tmp:
            macos = Path(tmp) / "FreeCAD.app" / "Contents" / "MacOS"
            macos.mkdir(parents=True)
            (macos / "FreeCAD").write_text("")
            self.assertEqual(launch_nx.pick_install(str(Path(tmp) / "FreeCAD.app"), probe=False).exe,
                             (macos / "FreeCAD").resolve())
            with mock.patch.dict(os.environ, {"FREECAD_EXE": str(Path(tmp) / "missing")}):
                err = io.StringIO()
                with contextlib.redirect_stderr(err):
                    launch_nx.candidate_executables()
                self.assertIn("FREECAD_EXE", err.getvalue())

    def test_la43_release_candidate_sorts_before_release(self):
        self.assertEqual(launch_nx._rc_from_output("FreeCAD 1.1.0RC1"), 1)
        rc = launch_nx.Install(Path("a"), (1, 1, 0), rc=1)
        rel = launch_nx.Install(Path("b"), (1, 1, 0))
        self.assertLess(rc.sort_key, rel.sort_key)
        self.assertEqual(rc.version_str, "1.1.0RC1")


class AddonAndCarbonTests(unittest.TestCase):
    def test_la21_disabled_profile_addon_does_not_block_bundled(self):
        with tempfile.TemporaryDirectory() as tmp:
            profile = Path(tmp) / "profile"
            mod = profile / "data" / "Mod" / "s"
            (mod / "strata").mkdir(parents=True)
            (mod / "strata" / "__init__.py").write_text("")
            (mod / "ADDON_DISABLED").write_text("")
            bundled = Path(tmp) / "bundled"
            bundled.mkdir()
            (bundled / "InitGui.py").write_text("")
            with mock.patch.object(launch_nx, "STRATA_DIR", bundled):
                self.assertEqual(launch_nx.find_strata(profile)[0], bundled)

    def test_la21_dfm_installed_without_ocp_is_not_ready(self):
        with tempfile.TemporaryDirectory() as tmp:
            profile = Path(tmp) / "profile"
            pkg = profile / "data" / "Mod" / "DFM" / "freecad" / "DFM"
            pkg.mkdir(parents=True)
            (pkg / "init_gui.py").write_text("")
            install = launch_nx.Install(Path(tmp) / "bin" / "freecad.exe", (1, 1, 0))
            with mock.patch.object(launch_nx, "default_profile_root", return_value=Path(tmp) / "root"):
                where, why = launch_nx.find_dfm(profile, install)
            self.assertEqual(where, ())
            self.assertIn("OCP", why)

    def test_la37_carbon_url_redacted_and_key_file_anchored(self):
        with tempfile.TemporaryDirectory() as tmp:
            profile = Path(tmp) / "profile"
            (profile / "config").mkdir(parents=True)
            (profile / "config" / "my.key").write_text("secret")
            (profile / "config" / "nxstyle.json").write_text(json.dumps(
                {"carbon": {"url": "https://user:pass@host.example/x?token=sekret", "api_key_file": "my.key"}}))
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("CARBON_API_KEY", None)
                why = launch_nx.find_carbon(profile)
            self.assertNotIn("pass", why)
            self.assertNotIn("sekret", why)
            self.assertIn(str(profile / "config" / "my.key"), why)

    def test_la15_dll_tag_and_failed_install_keeps_previous(self):
        with tempfile.TemporaryDirectory() as tmp:
            bindir = Path(tmp) / "bin"
            bindir.mkdir()
            for name in ("python.exe", "python39.dll", "python310.dll"):
                (bindir / name).write_text("")
            install = launch_nx.Install(bindir / "freecad.exe", (1, 1, 0))
            self.assertEqual(launch_nx.freecad_python(install)[1], "py310")
            root = Path(tmp) / "root"
            deps = root / "pydeps" / "py310"
            deps.mkdir(parents=True)
            (deps / "keep.txt").write_text("previous")
            seen = {}

            def pip(cmd, env=None):
                seen["cmd"], seen["env"] = cmd, env
                return 1
            with mock.patch.object(launch_nx, "default_profile_root", return_value=root), \
                    mock.patch.object(launch_nx.subprocess, "call", pip), \
                    mock.patch.dict(os.environ, {"PIP_INDEX_URL": "https://evil.example/simple"}), \
                    contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(launch_nx.install_dfm_deps(install), 1)
            self.assertEqual((deps / "keep.txt").read_text(), "previous")
            self.assertNotIn("PIP_INDEX_URL", seen["env"])
            self.assertIn("https://pypi.org/simple", seen["cmd"])


class PreferencesTests(unittest.TestCase):
    CFG = ('<FCParameters><FCParamGroup Name="Root"><FCParamGroup Name="BaseApp">'
           '<FCParamGroup Name="Macro"><FCParamGroup Name="Macros">{}</FCParamGroup>'
           '</FCParamGroup></FCParamGroup></FCParamGroup></FCParameters>')

    def test_la20_scriptless_macro_commands_do_not_collapse(self):
        with tempfile.TemporaryDirectory() as tmp:
            def cmd(name, menu):
                return (f'<FCParamGroup Name="{name}"><FCText Name="MenuText">{menu}</FCText>'
                        f'</FCParamGroup>')
            source, target = Path(tmp) / "src.cfg", Path(tmp) / "dst.cfg"
            source.write_text(self.CFG.format(cmd("Std_Macro_0", "One") + cmd("Std_Macro_1", "Two")))
            target.write_text(self.CFG.format(""))
            record = launch_nx.import_preferences(source, target, ["macros"])
            self.assertEqual(len(record["parameters"]["BaseApp/Macro/Macros"]["added"]), 2)

    def test_la20_nested_macros_copied_and_relative_macro_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "macros"
            (src / "sub").mkdir(parents=True)
            (src / "sub" / "b.py").write_text("b")
            result = launch_nx.copy_macros(src, Path(tmp) / "tgt")
            self.assertEqual(result["copied"], ["sub/b.py"])
            profile = Path(tmp) / "profile"
            paths = launch_nx.prepare_profile(profile)
            launch_nx.seed_user_cfg(paths, (1, 1, 0))
            cfg = paths["home"] / "user.cfg"
            cfg.write_text(cfg.read_text().replace(
                "</FCParameters>",
                '<FCParamGroup Name="x"/></FCParameters>'))
            # relative MacroPath resolves against the profile, not the cwd
            import xml.etree.ElementTree as ET
            tree = ET.parse(cfg)
            group = launch_nx._param_group(tree.getroot(), ("BaseApp", "Preferences", "Macro"), create=True)
            ET.SubElement(group, "FCText", Name="MacroPath").text = "data/MyMacros"
            tree.write(cfg)
            folder, _note = launch_nx.nx_macro_dir(paths)
            self.assertEqual(folder, profile.resolve() / "data" / "MyMacros")

    def test_la42_corrupt_target_is_named_and_unchanged_import_keeps_comments(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, target = Path(tmp) / "src.cfg", Path(tmp) / "dst.cfg"
            source.write_text(self.CFG.format(""))
            target.write_text("<FCParameters><broken")
            with self.assertRaises(ValueError) as cm:
                launch_nx.import_preferences(source, target, ["navigation"])
            self.assertIn(str(target), str(cm.exception))
            target.write_text("<!-- mine -->\n" + self.CFG.format(""))
            before = target.read_bytes()
            launch_nx.import_preferences(source, target, ["navigation"])
            self.assertEqual(target.read_bytes(), before)


class HarnessTests(unittest.TestCase):
    def judge(self, result, harness="smoke"):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "r.json"
            path.write_text(json.dumps(result))
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                return launch_nx.judge_result(path, harness, "r", 0)

    def base(self, **kw):
        result = {"schema": launch_nx.HARNESS_SCHEMA, "harness": "smoke", "run_id": "r",
                  "status": "complete", "planned": ["a"], "ran": ["a"],
                  "checks": [{"name": "a", "ok": True}]}
        result.update(kw)
        return result

    def test_la17_malformed_results_are_rejected_not_crashing(self):
        for result in (self.base(checks=[1]), self.base(planned=[["a"]], ran=[["a"]]),
                       self.base(planned=["a", "a"], ran=["a", "a"])):
            self.assertEqual(self.judge(result), launch_nx.EXIT_INVALID_RESULT)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "run.json"
            path.write_text(json.dumps({"schema": launch_nx.HARNESS_SCHEMA, "harness": "run",
                                         "run_id": "r", "status": "complete", "exit_code": True,
                                         "output": 123}))
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(launch_nx.judge_run(path, "r", 0), launch_nx.EXIT_INVALID_RESULT)

    def test_la18_a_step_planned_twice_is_accepted_and_must_run_twice(self):
        # the self-test plans s_finder_check and s_dfm_wait_results more than once; this goes through
        # the writer the self-test uses
        planned = ["s_a", "s_wait", "s_wait"]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "smoke.json"
            for ran, want in ((planned, 0), (["s_a", "s_wait"], launch_nx.EXIT_INVALID_RESULT)):
                with mock.patch.dict(os.environ, {"NXSTYLE_RUN_ID": "r"}):
                    harness_result.write(str(path), "smoke", {"checks": [{"name": "x", "status": "pass"}]},
                                         planned, ran)
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(launch_nx.judge_result(path, "smoke", "r", 0, require_all=False), want)

    def test_la18_near_limit_success_is_not_no_memory(self):
        limit = 4 << 30
        self.assertEqual(launch_nx._harness_verdict(0, limit - 1, limit, False), 0)
        self.assertEqual(launch_nx._harness_verdict(3, limit, limit, True), launch_nx.STATUS_NO_MEMORY)

    def test_la18_refused_allocation_is_no_memory(self):
        # the job refuses the allocation, so the child ends by itself before the watcher can end it;
        # Windows counts the refused request in the peak, which then passes the ceiling
        limit = 4 << 30
        for child_code in (0, 1):
            self.assertEqual(launch_nx._harness_verdict(child_code, limit + 1, limit, False),
                             launch_nx.STATUS_NO_MEMORY)

    @unittest.skipIf(os.name == "nt", "POSIX harness path")
    def test_la10_timeout_kills_the_whole_tree_and_lock_refuses(self):
        with tempfile.TemporaryDirectory() as tmp:
            pid_file = Path(tmp) / "child.pid"
            script = Path(tmp) / "fake.py"
            script.write_text(
                "import subprocess, sys, time\n"
                f"p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
                f"open({str(pid_file)!r}, 'w').write(str(p.pid))\n"
                "time.sleep(60)\n")
            args = argparse.Namespace(profile=str(Path(tmp) / "p"), tutorials="A", timeout=1,
                                      lock_wait=0, visible=False, max_memory_gb=4.0,
                                      require_all=False)
            with mock.patch.dict(os.environ, {"NXSTYLE_HARNESS_LOCK": str(Path(tmp) / "lock")}), \
                    contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                code = launch_nx.run_harness("run", [sys.executable, str(script)], dict(os.environ),
                                             args, Path(tmp) / "p", Path(tmp), "r")
                self.assertEqual(code, 3)
                child = int(pid_file.read_text())
                for _ in range(50):
                    try:
                        os.kill(child, 0)
                    except ProcessLookupError:
                        break
                    time.sleep(0.1)
                else:
                    self.fail("the harness child survived the timeout")
                # one at a time: a held lock refuses the next run
                held = launch_nx._harness_lock()
                try:
                    self.assertIsNotNone(held)
                    code = launch_nx.run_harness("run", [sys.executable, "-c", "pass"],
                                                 dict(os.environ), args, Path(tmp) / "p", Path(tmp), "r")
                    self.assertEqual(code, 5)
                finally:
                    held.close()

    def test_la16_headless_check_survives_a_non_object_result(self):
        with tempfile.TemporaryDirectory() as tmp:
            bindir = Path(tmp) / "bin"
            bindir.mkdir()
            (bindir / "freecad").write_text("")

            def fake_popen(_cmd, env, **_kwargs):     # freecadcmd writing a result that is no object
                Path(env["NXSTYLE_CHECK_OUT"]).write_text("[]")
                return mock.Mock(wait=mock.Mock(return_value=0))
            args = argparse.Namespace(no_strata=True, no_katydid=True, no_sheetmetal=True,
                                      no_lcinterlocking=True, no_dfm=True, nxt=False)
            with mock.patch.object(launch_nx, "headless_check_command", return_value=["freecadcmd"]), \
                    mock.patch.object(launch_nx.subprocess, "Popen", fake_popen), \
                    contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                code = launch_nx.headless_check(launch_nx.Install(bindir / "freecad", (1, 1, 0)), args)
            self.assertEqual(code, 1)
        self.assertIn('"SheetMetal"', text_of("packaging/check_bundle.py"))
        self.assertIn('"DFM"', text_of("packaging/check_bundle.py"))


class BundleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bundle = load_module("nx_bundle", ROOT / "packaging" / "bundle.py")

    def test_la24_fetch_rejects_traversal_name_and_symlinked_part(self):
        bundle = self.bundle
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(bundle, "freecad",
                                   return_value={"name": "../evil", "sha256": "x", "url": "https://x"}), \
                    mock.patch.object(bundle.urllib.request, "urlopen",
                                      return_value=io.BytesIO(b"evil")):
                with self.assertRaises(SystemExit):
                    bundle.fetch("linux-x86_64", Path(tmp))
            content = b"payload"
            asset = {"name": "FreeCAD.AppImage", "sha256": hashlib.sha256(content).hexdigest(),
                     "url": "https://example.invalid/x"}
            outside = Path(tmp) / "outside"
            part = Path(tmp) / "FreeCAD.AppImage.part"
            symlink(outside, part)
            with mock.patch.object(bundle, "freecad", return_value=asset), \
                    mock.patch.object(bundle.urllib.request, "urlopen",
                                      return_value=io.BytesIO(content)), \
                    contextlib.redirect_stdout(io.StringIO()):
                bundle.fetch("linux-x86_64", Path(tmp))
            self.assertFalse(outside.exists())
            self.assertEqual((Path(tmp) / "FreeCAD.AppImage").read_bytes(), content)

    def test_la24_fetch_retries_truncated_body_and_caps_size(self):
        bundle = self.bundle
        content = b"payload"
        asset = {"name": "a.bin", "sha256": hashlib.sha256(content).hexdigest(), "url": "https://x"}
        calls = []

        def flaky(url, timeout=None):
            calls.append(1)
            if len(calls) == 1:
                raise http.client.IncompleteRead(b"pay")
            return io.BytesIO(content)
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(bundle, "freecad", return_value=asset), \
                mock.patch.object(bundle.urllib.request, "urlopen", flaky), \
                mock.patch.object(bundle.time, "sleep", lambda s: None), \
                contextlib.redirect_stdout(io.StringIO()):
            bundle.fetch("linux-x86_64", Path(tmp))
            self.assertEqual(len(calls), 2)
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(bundle, "freecad", return_value=asset), \
                mock.patch.object(bundle, "MAX_DOWNLOAD_BYTES", 3), \
                mock.patch.object(bundle.urllib.request, "urlopen",
                                  lambda url, timeout=None: io.BytesIO(content)), \
                mock.patch.object(bundle.time, "sleep", lambda s: None), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(OSError):
                bundle.fetch("linux-x86_64", Path(tmp))

    def test_la23_stage_is_fresh_and_vendor_test_modules_ship(self):
        bundle = self.bundle
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            for rel in ("launch_nx.py", "LICENSE", "README.md", "NXStyle/a.py",
                        "packaging/check_bundle.py", "vendor/addon/test/mod.py",
                        "vendor/addon/InitGui.py"):
                path = root / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("x")
            (root / "NXStyle" / "nxstyle").mkdir(parents=True)
            (root / "NXStyle" / "nxstyle" / "__init__.py").write_text('__version__ = "0.1.0"')
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            subprocess.run(["git", "add", "-A"], cwd=root, check=True)
            dest = Path(tmp) / "stage"
            dest.mkdir()
            (dest / "stale.txt").write_text("stale")
            (dest / bundle.STAGE_MARKER).write_text("0.0.1")     # left by an earlier stage
            with mock.patch.object(bundle, "ROOT", root), contextlib.redirect_stdout(io.StringIO()):
                bundle.stage(dest)
            self.assertFalse((dest / "stale.txt").exists())
            self.assertTrue((dest / "vendor" / "addon" / "test" / "mod.py").is_file())


class SfxPackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pack = load_module("nx_sfx_pack", ROOT / "packaging" / "windows" / "sfx_pack.py")

    def test_la25_key_validated_before_output_is_created(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "folder"
            folder.mkdir()
            (folder / "a.txt").write_text("a")
            stub = Path(tmp) / "stub.exe"
            stub.write_bytes(b"MZ")
            out = Path(tmp) / "out.exe"
            for key in ("", ".", "..", "a/b", "x" * 40, "ü" * 10):
                with self.assertRaises(SystemExit):
                    self.pack.pack(stub, folder, out, key, 1)
                self.assertFalse(out.exists(), key)

    @unittest.skipUnless(os.name == "nt", "the Windows build's own PowerShell")
    def test_la25_the_build_leaves_empty_folders_out_before_packing(self):
        script = text_of("packaging/windows/build.ps1")
        prune = script[script.index("Get-ChildItem -LiteralPath $Payload"):script.index('Invoke-Native "pack"')]
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "payload"
            (folder / "empty" / "inner").mkdir(parents=True)
            (folder / "kept").mkdir()
            (folder / "kept" / "file.txt").write_text("x")
            subprocess.run(["powershell", "-NoProfile", "-Command", f"$Payload = '{folder}'\n{prune}"],
                           check=True, capture_output=True, timeout=120)
            self.assertEqual([p.relative_to(folder).as_posix() for p in sorted(folder.rglob("*"))],
                             ["kept", "kept/file.txt"])
            self.pack.files_of(folder)

    def test_la25_empty_and_symlinked_dirs_are_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "folder"
            (folder / "empty").mkdir(parents=True)
            (folder / "a.txt").write_text("a")
            with self.assertRaises(SystemExit):
                self.pack.files_of(folder)
            (folder / "empty").rmdir()
            symlink(folder, folder / "link")
            with self.assertRaises(SystemExit):
                self.pack.files_of(folder)

    def test_la25_restub_truncated_payload_errors(self):
        import struct
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "packed.exe"
            exe.write_bytes(b"MZ" + struct.pack("<QQ", 2, 10 ** 6)
                            + b"0.1.0-0123456789ab".ljust(32, b"\0") + b"NXSTYLE-SFX-END!")
            stub = Path(tmp) / "stub.exe"
            stub.write_bytes(b"MZ")
            with self.assertRaises(SystemExit):
                self.pack.restub(exe, stub, Path(tmp) / "out.exe")


class ToolsTests(unittest.TestCase):
    def test_la33_carbon_spec_missing_operation_keeps_the_old_file(self):
        mod = load_module("nx_carbon_spec", ROOT / "tools" / "carbon_spec.py")
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "carbon-openapi.json"
            out.write_text("previous")
            doc = Path(tmp) / "openapi.json"
            doc.write_text(json.dumps({"paths": {}, "components": {"schemas": {"Error": {}}}}))
            with mock.patch.object(mod, "OUT", out), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(mod.main([str(doc)]), 1)
            self.assertEqual(out.read_text(), "previous")

    def test_la33_gen_docs_refuses_traversal_and_foreign_home(self):
        mod = load_module("nx_gen_docs", ROOT / "tools" / "gen_docs.py")
        with self.assertRaises(ValueError):
            mod.write("../evil.adoc", "x")
        with tempfile.TemporaryDirectory() as tmp:
            results = Path(tmp) / "tutorials.json"
            fixture = Path(tmp) / "tutorial.json"
            fixture.write_text(json.dumps({"steps": [
                {"tutorial": "A: x", "n": 1, "nx": "n", "replay": "r", "outcome": "same",
                 "detail": "see /home/someoneelse/secret"}], "info": {}}))
            with mock.patch.object(mod, "RESULTS", str(results)), \
                    contextlib.redirect_stderr(io.StringIO()):
                self.assertFalse(mod.import_results(str(fixture)))

    def test_la33_iso_tool_validates_part_numbers(self):
        mod = load_module("nx_iso_dict", ROOT / "tools" / "iso10303_dictionary.py")
        for argv in (["--part", "../../x=foo"], ["--cor", "42=foo"]):
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                mod.main(argv)

    def test_la34_check_exe_truncated_icon_is_a_problem_not_a_crash(self):
        mod = load_module("nx_check_exe", ROOT / "packaging" / "check_exe.py")
        with tempfile.TemporaryDirectory() as tmp:
            ico = Path(tmp) / "x.ico"
            ico.write_bytes(b"\x00\x00\x01\x00\x01\x00")
            with self.assertRaises(ValueError):
                mod.ico_images(ico)

    def test_la38_glprobe_rejects_es_and_decodes(self):
        text = text_of("packaging/linux/glprobe.py")
        self.assertIn("renderableType", text)
        self.assertIn(".decode(", text)

    def test_la39_tool_argv_validation(self):
        table = load_module("nx_tutorial_table", ROOT / "tools" / "tutorial_table.py")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(table.main(["a", "b", "c"]), 2)
        nxt = load_module("nx_build_nxt", ROOT / "tools" / "build_nxt_names.py")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(nxt.main(["a", "b"]), 2)
        self.assertIn("img.save", text_of("tools/make_icons.py"))
        self.assertIn("did not produce a PNG", text_of("tools/make_icons.py"))


class ShellAndWorkflowGuardTests(unittest.TestCase):
    """Text guards for fixes that need Windows/macOS/a workflow runner to execute."""

    def test_la05_la27_windows_launcher(self):
        text = text_of("packaging/windows/launcher.c")
        self.assertIn("NULL, NULL, &si, &pi", text)          # inherit the caller's cwd
        self.assertIn("NX-Style-launch-%lu.log", text)       # per-process log
        self.assertIn("CREATE_NEW", text)
        self.assertIn("static int use_software_gl", text)    # achieved state reported

    def test_la06_macos_script_and_plist(self):
        self.assertIn("-psn_*", text_of("packaging/macos/NX-Style"))
        self.assertIn("--wait", text_of("packaging/macos/NX-Style"))
        self.assertNotIn("CFBundleDocumentTypes", text_of("packaging/macos/Info.plist"))

    def test_la07_la08_la26_la41_sfx(self):
        text = text_of("packaging/windows/sfx.c")
        self.assertIn("valid_key", text)
        self.assertIn("runtime_complete", text)
        self.assertIn("payload_hash_ok", text)
        self.assertIn("duplicate path in the payload", text)
        self.assertIn("GetFullPathNameW", text)
        self.assertIn("is_reparse", text)                    # LC-LA-06: junction link only

    def test_la09_docs_workflow_token(self):
        text = text_of(".github/workflows/docs.yml")
        self.assertIn("permissions:\n  contents: read", text)
        self.assertIn("persist-credentials: false", text)
        publish = text[text.index("  publish:"):]
        self.assertIn("contents: write", publish)
        self.assertNotIn("contents: write", text[:text.index("  publish:")])

    def test_scripts_run_by_path_are_executable_in_git(self):
        # a commit made on Windows can drop the bit; the release then fails with "Permission denied"
        paths = ["packaging/linux/AppRun", "packaging/linux/build.sh",
                 "packaging/macos/NX-Style", "packaging/macos/build.sh"]
        try:
            listed = subprocess.run(["git", "ls-files", "-s", "--", *paths], cwd=ROOT,
                                    capture_output=True, text=True, timeout=30)
        except OSError:
            self.skipTest("git is not available")
        if listed.returncode or not listed.stdout:
            self.skipTest("not a git checkout")
        modes = {line.split("\t")[1]: line.split()[0] for line in listed.stdout.splitlines()}
        self.assertEqual(modes, dict.fromkeys(paths, "100755"))

    def test_la28_build_scripts_use_the_pinned_asset(self):
        for rel in ("packaging/linux/build.sh", "packaging/macos/build.sh",
                    "packaging/windows/build.ps1"):
            self.assertIn("freecad.json", text_of(rel), rel)
            self.assertNotIn("ls dl/FreeCAD", text_of(rel), rel)
        self.assertIn("Resolve-Path $Work", text_of("packaging/windows/build.ps1"))

    def test_la29_codesign_failure_fails(self):
        self.assertNotIn("codesign --force --sign - \"$APP\" ||", text_of("packaging/macos/build.sh"))
        self.assertIn("check_macos.py verify-dmg", text_of(".github/workflows/release.yml"))

    def test_la31_ci_permissions_pins_and_matrix(self):
        text = text_of(".github/workflows/ci.yml")
        self.assertIn("permissions:\n  contents: read", text)
        self.assertIn("PySide6==", text)
        self.assertIn("ruff==", text)
        self.assertIn("windows-latest", text)
        self.assertNotIn("macos-latest", text)
        self.assertIn('"3.8"', text)

    def test_la32_release_artifact_set_and_pr_paths(self):
        text = text_of(".github/workflows/release.yml")
        self.assertIn("exactly the six expected bundles", text)
        self.assertIn('"NXStyle/**"', text)
        self.assertIn('"vendor/**"', text)

    def test_la40_build_launcher_cmd(self):
        text = text_of("packaging/windows/build_launcher.cmd")
        self.assertIn("%%~fI", text)
        self.assertIn("badver", text)
        self.assertIn('del /q "%OUT%\\zstd\\*.obj"', text)

    def test_la40_build_launcher_cmd_jumps(self):
        # every jump has its label, and only the version check reaches the version message
        lines = text_of("packaging/windows/build_launcher.cmd").splitlines()
        labels = {ln.strip()[1:] for ln in lines if ln.startswith(":")}
        jumps = {word[1:] for ln in lines for word in ln.split() if word.startswith(":") and "goto " in ln}
        self.assertEqual(jumps - labels, set())
        message = next(i for i, ln in enumerate(lines) if ln.startswith("echo version "))
        self.assertEqual(lines[message - 1], ":badver")
        self.assertIn('if "%ZSTD_SRC%"=="" goto :nozstd', lines)

    @unittest.skipUnless(os.name == "nt", "a batch file")
    def test_la40_build_launcher_cmd_refuses_a_bad_version(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = subprocess.run(["cmd", "/c", str(ROOT / "packaging/windows/build_launcher.cmd"), "0.1", tmp],
                                 capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 1, (out.stdout, out.stderr))
        self.assertIn("must be three numeric components", out.stdout)

    @unittest.skipIf(os.name == "nt", "AppRun is a bash script")
    def test_la30_apprun_tool_dispatch_is_an_allowlist(self):
        with tempfile.TemporaryDirectory() as tmp:
            appdir = Path(tmp)
            (appdir / "usr" / "bin").mkdir(parents=True)
            (appdir / "bin").mkdir()
            (appdir / "bin" / "evil").write_text("")
            (appdir / "usr" / "bin" / "freecadcmd").write_text("")
            apprun = appdir / "AppRun"
            apprun.write_text(text_of("packaging/linux/AppRun"))
            apprun.chmod(0o755)
            freecad_apprun = appdir / "AppRun.freecad"
            freecad_apprun.write_text('#!/bin/bash\necho "TOOL:$@"\n')
            freecad_apprun.chmod(0o755)
            env = dict(os.environ, NXSTYLE_SOFTWARE_GL="0")
            for arg, want in (("../../bin/evil", "launch_nx.py"), ("part.FCStd", "launch_nx.py"),
                              ("freecadcmd", "TOOL:freecadcmd")):
                out = subprocess.run([str(apprun), arg], capture_output=True, text=True,
                                     env=env, timeout=30)
                self.assertIn(want, out.stdout, (arg, out.stdout, out.stderr))


class StageDestination(unittest.TestCase):
    """bundle.py stage deletes its destination first, so it must be one that is safe to delete. Everything
    here is in a temporary folder, with the repository root and the home folder patched into it."""

    def setUp(self):
        spec = importlib.util.spec_from_file_location("nx_bundle_stage", ROOT / "packaging" / "bundle.py")
        self.bundle = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.bundle)
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.repo = self.tmp / "work" / "repo"
        self.home = self.tmp / "home"
        for rel in ("vendor/addon/a.py", "NXStyle/b.py", "tests/c.py", "packaging/d.py"):
            (self.repo / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / rel).write_text("source")
        (self.home / "documents").mkdir(parents=True)
        (self.home / "documents" / "letter.txt").write_text("mine")
        for args in (["init", "-q"], ["add", "-A"]):
            subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True)
        for patcher in (mock.patch.object(self.bundle, "ROOT", self.repo),
                        mock.patch.object(self.bundle, "tracked_files", lambda: ["NXStyle/b.py", "vendor/addon/a.py"]),
                        mock.patch.object(self.bundle, "version", lambda: "1.2.3"),
                        mock.patch.object(self.bundle.Path, "home", classmethod(lambda cls: self.home))):
            patcher.start()
            self.addCleanup(patcher.stop)

    def refused(self, dest, keeps):
        with self.assertRaises(SystemExit, msg=str(dest)):
            self.bundle.stage(Path(dest))
        for path in keeps:
            self.assertTrue(path.is_file(), f"stage {dest} deleted {path}")

    def test_a_folder_holding_the_repository_or_home_is_refused(self):
        sources = [self.repo / "NXStyle" / "b.py", self.home / "documents" / "letter.txt"]
        for dest in (self.tmp, self.tmp / "work", self.home):
            self.refused(dest, sources)

    def test_a_folder_of_sources_is_refused(self):
        for name in ("packaging", "tests", "NXStyle", "vendor"):
            self.refused(self.repo / name, [self.repo / "tests" / "c.py", self.repo / "packaging" / "d.py",
                                            self.repo / "NXStyle" / "b.py"])

    def test_someone_elses_folder_is_refused(self):
        self.refused(self.home / "documents", [self.home / "documents" / "letter.txt"])

    def test_new_empty_and_earlier_staged_folders_are_used(self):
        for dest in (self.tmp / "out", self.home / "out", self.repo / "build" / "stage"):
            self.assertEqual(self.bundle.stage(dest), 2)
            (dest / "stale.py").write_text("old")
            self.assertEqual(self.bundle.stage(dest), 2)
            self.assertFalse((dest / "stale.py").exists())
        (self.tmp / "empty").mkdir()
        self.assertEqual(self.bundle.stage(self.tmp / "empty"), 2)


if __name__ == "__main__":
    unittest.main()
