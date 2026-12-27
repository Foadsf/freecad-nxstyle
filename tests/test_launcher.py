# SPDX-License-Identifier: LGPL-2.1-or-later
"""Launcher tests that need no FreeCAD: profile isolation, env, command line."""

import contextlib
import io
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import launch_nx  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent))
from vendor_guard import require_vendor  # noqa: E402


class ProfileTests(unittest.TestCase):
    def test_profile_dirs_created_before_launch(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = launch_nx.prepare_profile(Path(tmp) / "p")
            for key in ("home", "data", "temp"):
                self.assertTrue(paths[key].is_dir(), key)   # FreeCAD ignores missing dirs
            self.assertTrue((paths["data"] / "Mod").is_dir())

    def test_refuses_vanilla_profile(self):
        vanilla = launch_nx.vanilla_dirs()[0]
        with self.assertRaises(SystemExit):
            launch_nx.prepare_profile(vanilla / "nx")

    def test_refuses_parent_of_vanilla_profile(self):
        vanilla = launch_nx.vanilla_dirs()[0]
        with self.assertRaises(SystemExit):
            launch_nx.prepare_profile(vanilla.parent)

    def test_reset_removes_old_content(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "p"
            paths = launch_nx.prepare_profile(p)
            marker = paths["home"] / "user.cfg"
            marker.write_text("x")
            launch_nx.prepare_profile(p, reset=True)
            self.assertFalse(marker.exists())


class SeedTests(unittest.TestCase):
    def test_seeds_new_profile_for_each_version(self):
        import xml.etree.ElementTree as ET
        for version, sheet in (((1, 0, 2), "FreeCAD Light.qss"), ((1, 1, 4), "FreeCAD.qss")):
            with tempfile.TemporaryDirectory() as tmp:
                paths = launch_nx.prepare_profile(Path(tmp) / "p")
                self.assertTrue(launch_nx.seed_user_cfg(paths, version))
                tree = ET.parse(paths["home"] / "user.cfg")
                texts = {e.get("Name"): (e.text or "") for e in tree.iter("FCText")}
                self.assertEqual(texts["StyleSheet"], sheet)
                self.assertEqual(texts["Widgets"], "")          # no panels in overlays
                bools = {e.get("Name"): e.get("Value") for e in tree.iter("FCBool")}
                self.assertEqual(bools["ShowNaviCube"], "0")    # no view cube, as in NX (issue #7)
                self.assertEqual(tree.getroot().tag, "FCParameters")

    def test_never_overwrites_existing_user_cfg(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = launch_nx.prepare_profile(Path(tmp) / "p")
            cfg = paths["home"] / "user.cfg"
            cfg.write_text("mine")
            self.assertFalse(launch_nx.seed_user_cfg(paths, (1, 1, 4)))
            self.assertEqual(cfg.read_text(), "mine")


class EnvTests(unittest.TestCase):
    def test_env_points_freecad_at_profile_and_drops_inherited_values(self):
        os.environ["FREECAD_USER_HOME"] = "SHOULD-NOT-LEAK"
        try:
            with tempfile.TemporaryDirectory() as tmp:
                paths = launch_nx.prepare_profile(Path(tmp) / "p")
                env = launch_nx.build_env(paths)
                self.assertEqual(env["FREECAD_USER_HOME"], str(paths["home"]))
                self.assertEqual(env["FREECAD_USER_DATA"], str(paths["data"]))
                self.assertEqual(env["FREECAD_USER_TEMP"], str(paths["temp"]))
                self.assertNotIn("SHOULD-NOT-LEAK", launch_nx._clean_env().values())
        finally:
            del os.environ["FREECAD_USER_HOME"]

    def test_command_loads_module_with_M(self):
        inst = launch_nx.Install(Path("freecad"), (1, 0, 2))
        cmd = launch_nx.build_command(inst, ["a.FCStd"], [])
        self.assertEqual(cmd[1:3], ["-M", str(launch_nx.MODULE_DIR)])
        self.assertEqual(cmd[-1], "a.FCStd")
        self.assertTrue((launch_nx.MODULE_DIR / "InitGui.py").is_file())

    def test_command_adds_extra_modules_after_nxstyle(self):
        inst = launch_nx.Install(Path("freecad"), (1, 1, 4))
        cmd = launch_nx.build_command(inst, ["a.FCStd"], [], (Path("strata"),))
        self.assertEqual(cmd[1:5], ["-M", str(launch_nx.MODULE_DIR), "-M", "strata"])
        self.assertEqual(cmd[-1], "a.FCStd")


class VersionProbeTests(unittest.TestCase):
    """On Linux the GUI binary shows --version in a message box; it must never be asked."""

    def test_appimage_is_asked_through_its_bundled_freecadcmd(self):
        img = Path("/opt/FreeCAD_1.1.4-Linux-x86_64-py311.AppImage")
        self.assertEqual(launch_nx._version_command(img), [str(img), "freecadcmd", "--version"])

    def test_console_binary_next_to_gui_is_preferred(self):
        with tempfile.TemporaryDirectory() as tmp:
            gui = Path(tmp) / "freecad"
            gui.touch()
            (Path(tmp) / "freecadcmd").touch()
            self.assertEqual(launch_nx._version_command(gui), [str(Path(tmp) / "freecadcmd"), "--version"])

    def test_macos_bundle_is_asked_through_its_resources_freecadcmd(self):
        with tempfile.TemporaryDirectory() as tmp:
            contents = Path(tmp) / "FreeCAD.app" / "Contents"
            gui = contents / "MacOS" / "FreeCAD"
            cmd = contents / "Resources" / "bin" / "freecadcmd"
            for p in (gui, cmd):
                p.parent.mkdir(parents=True)
                p.touch()
            self.assertEqual(launch_nx._version_command(gui), [str(cmd), "--version"])

    @unittest.skipIf(os.name == "nt", "the GUI binary prints --version on Windows")
    def test_lone_gui_binary_is_not_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            gui = Path(tmp) / "freecad"
            gui.touch()
            self.assertIsNone(launch_nx._version_command(gui))

    def test_headless_check_runs_freecadcmd_with_nxstyle_and_addons(self):
        with tempfile.TemporaryDirectory() as tmp:
            gui = Path(tmp) / "freecad"
            gui.touch()
            (Path(tmp) / "freecadcmd").touch()
            cmd = launch_nx.headless_check_command(launch_nx.Install(gui, (1, 1, 4)), (Path("strata"),))
            self.assertEqual(cmd, [str(Path(tmp) / "freecadcmd"), "-M", str(launch_nx.MODULE_DIR), "-M", "strata",
                                   str(launch_nx.CHECK_SCRIPT)])
            self.assertTrue(launch_nx.CHECK_SCRIPT.is_file())

    def test_headless_check_through_an_appimage(self):
        img = Path("/opt/FreeCAD_1.1.4-Linux-x86_64-py311.AppImage")
        cmd = launch_nx.headless_check_command(launch_nx.Install(img, (1, 1, 4)), ())
        self.assertEqual(cmd[:2], [str(img), "freecadcmd"])

    @unittest.skipIf(os.name == "nt", "freecad.exe is never without freecadcmd.exe on Windows")
    def test_headless_check_needs_freecadcmd(self):
        with tempfile.TemporaryDirectory() as tmp:
            gui = Path(tmp) / "freecad"
            gui.touch()
            self.assertIsNone(launch_nx.headless_check_command(launch_nx.Install(gui, (1, 1, 4)), ()))

    def test_version_falls_back_to_appimage_file_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            img = Path(tmp) / "FreeCAD_1.1.4-Linux-x86_64-py311.AppImage"   # not executable: the probe fails
            img.touch()
            self.assertEqual(launch_nx.probe_version(img), (1, 1, 4))


class StrataTests(unittest.TestCase):
    """Strata is on by default, loaded once: a copy in the NX profile wins over the bundled one."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.bundled = root / "vendor" / "freecad-strata"
        self.bundled.mkdir(parents=True)
        (self.bundled / "InitGui.py").write_text("")
        self.profile = root / "profile"
        self._saved = launch_nx.STRATA_DIR
        launch_nx.STRATA_DIR = self.bundled

    def tearDown(self):
        launch_nx.STRATA_DIR = self._saved
        self.tmp.cleanup()

    def test_bundled_copy_by_default(self):
        self.assertEqual(launch_nx.find_strata(self.profile)[0], self.bundled)

    def test_profile_install_is_not_loaded_twice(self):
        pkg = self.profile / "data" / "Mod" / "freecad-strata" / "strata"
        pkg.mkdir(parents=True)
        (pkg / "__init__.py").write_text("")
        where, why = launch_nx.find_strata(self.profile)
        self.assertIsNone(where)
        self.assertIn("NX profile", why)

    def test_switched_off_by_flag_or_config(self):
        self.assertIsNone(launch_nx.find_strata(self.profile, disabled=True)[0])
        (self.profile / "config").mkdir(parents=True)
        (self.profile / "config" / "nxstyle.json").write_text('{"plm": "none"}')
        self.assertIsNone(launch_nx.find_strata(self.profile)[0])

    def test_missing_submodule_says_how_to_get_it(self):
        (self.bundled / "InitGui.py").unlink()
        where, why = launch_nx.find_strata(self.profile)
        self.assertIsNone(where)
        self.assertIn("submodule", why)


class KatydidTests(unittest.TestCase):
    """Katydid is on by default and loaded once, like Strata, and is switched off on its own."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.bundled = root / "vendor" / "Katydid"
        self.bundled.mkdir(parents=True)
        (self.bundled / "InitGui.py").write_text("")
        self.profile = root / "profile"
        self._saved = launch_nx.KATYDID_DIR
        launch_nx.KATYDID_DIR = self.bundled

    def tearDown(self):
        launch_nx.KATYDID_DIR = self._saved
        self.tmp.cleanup()

    def _config(self, text):
        (self.profile / "config").mkdir(parents=True, exist_ok=True)
        (self.profile / "config" / "nxstyle.json").write_text(text)

    def test_bundled_copy_by_default(self):
        self.assertEqual(launch_nx.find_katydid(self.profile)[0], self.bundled)

    def test_profile_install_is_not_loaded_twice(self):
        pkg = self.profile / "data" / "Mod" / "Katydid" / "katydid"
        pkg.mkdir(parents=True)
        (pkg / "__init__.py").write_text("")
        where, why = launch_nx.find_katydid(self.profile)
        self.assertIsNone(where)
        self.assertIn("NX profile", why)

    def test_switched_off_by_flag_or_config(self):
        self.assertIsNone(launch_nx.find_katydid(self.profile, disabled=True)[0])
        self._config('{"algorithmic_modeling": "none"}')
        self.assertIsNone(launch_nx.find_katydid(self.profile)[0])

    def test_switches_are_independent(self):
        # plm off leaves Katydid on, and Katydid off leaves Strata on
        self._config('{"plm": "none"}')
        self.assertEqual(launch_nx.find_katydid(self.profile)[0], self.bundled)
        self._config('{"algorithmic_modeling": "none"}')
        saved, launch_nx.STRATA_DIR = launch_nx.STRATA_DIR, self.bundled
        try:
            self.assertEqual(launch_nx.find_strata(self.profile)[0], self.bundled)
        finally:
            launch_nx.STRATA_DIR = saved

    def test_missing_submodule_says_how_to_get_it(self):
        (self.bundled / "InitGui.py").unlink()
        where, why = launch_nx.find_katydid(self.profile)
        self.assertIsNone(where)
        self.assertIn("submodule", why)

    def test_settings_in_config_win_over_an_old_root_file(self):
        (self.profile).mkdir(parents=True, exist_ok=True)
        (self.profile / "nxstyle.json").write_text('{"algorithmic_modeling": "none"}')
        self.assertIsNone(launch_nx.find_katydid(self.profile)[0])          # old place still honoured
        self._config('{"algorithmic_modeling": "katydid"}')
        self.assertEqual(launch_nx.find_katydid(self.profile)[0], self.bundled)

    def test_both_modules_on_the_command_line(self):
        inst = launch_nx.Install(Path("freecad.exe"), (1, 1, 4))
        cmd = launch_nx.build_command(inst, [], [], (Path("strata"), Path("katydid")))
        self.assertEqual(cmd[3:7], ["-M", "strata", "-M", "katydid"])


class SheetMetalTests(unittest.TestCase):
    """The SheetMetal add-on behind NX Sheet Metal: bundled, loaded once, switched off on its own."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.bundled = root / "vendor" / "FreeCAD_SheetMetal"
        self.bundled.mkdir(parents=True)
        (self.bundled / "InitGui.py").write_text("")
        self.profile = root / "profile"
        self._saved = launch_nx.SHEETMETAL_DIR
        launch_nx.SHEETMETAL_DIR = self.bundled

    def tearDown(self):
        launch_nx.SHEETMETAL_DIR = self._saved
        self.tmp.cleanup()

    def test_bundled_copy_by_default(self):
        self.assertEqual(launch_nx.find_sheetmetal(self.profile)[0], self.bundled)

    def test_profile_install_is_not_loaded_twice(self):
        mod = self.profile / "data" / "Mod" / "sheetmetal"
        mod.mkdir(parents=True)
        (mod / "SheetMetalCmd.py").write_text("")
        where, why = launch_nx.find_sheetmetal(self.profile)
        self.assertIsNone(where)
        self.assertIn("NX profile", why)

    def test_switched_off_by_flag_or_config(self):
        self.assertIsNone(launch_nx.find_sheetmetal(self.profile, disabled=True)[0])
        (self.profile / "config").mkdir(parents=True)
        (self.profile / "config" / "nxstyle.json").write_text('{"sheet_metal": "none"}')
        self.assertIsNone(launch_nx.find_sheetmetal(self.profile)[0])

    def test_missing_submodule_says_how_to_get_it(self):
        (self.bundled / "InitGui.py").unlink()
        where, why = launch_nx.find_sheetmetal(self.profile)
        self.assertIsNone(where)
        self.assertIn("submodule", why)


class LCInterlockingTests(unittest.TestCase):
    """The LCInterlocking add-on behind Laser Cut: bundled, loaded once, switched off on its own."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.bundled = root / "vendor" / "LCInterlocking"
        self.bundled.mkdir(parents=True)
        (self.bundled / "InitGui.py").write_text("")
        self.profile = root / "profile"
        self._saved = launch_nx.LCINTERLOCKING_DIR
        launch_nx.LCINTERLOCKING_DIR = self.bundled

    def tearDown(self):
        launch_nx.LCINTERLOCKING_DIR = self._saved
        self.tmp.cleanup()

    def dry_run(self, *flags):
        exe = Path(self.tmp.name) / "FreeCAD"          # never run: a lone GUI binary is not asked its version
        exe.write_text("")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            launch_nx.main(["--freecad", str(exe), "--profile", str(self.profile), "--dry-run", *flags])
        return json.loads(out.getvalue())

    def test_bundled_copy_by_default(self):
        self.assertEqual(launch_nx.find_lcinterlocking(self.profile)[0], self.bundled)

    def test_profile_install_is_not_loaded_twice(self):
        pkg = self.profile / "data" / "Mod" / "LCInterlocking" / "lasercut"
        pkg.mkdir(parents=True)
        (pkg / "join.py").write_text("")
        where, why = launch_nx.find_lcinterlocking(self.profile)
        self.assertIsNone(where)
        self.assertIn("NX profile", why)

    def test_switched_off_by_flag_or_config(self):
        self.assertIsNone(launch_nx.find_lcinterlocking(self.profile, disabled=True)[0])
        (self.profile / "config").mkdir(parents=True)
        (self.profile / "config" / "nxstyle.json").write_text('{"laser_cut": "none"}')
        where, why = launch_nx.find_lcinterlocking(self.profile)
        self.assertIsNone(where)
        self.assertIn("laser_cut", why)

    def test_missing_submodule_says_how_to_get_it(self):
        (self.bundled / "InitGui.py").unlink()
        where, why = launch_nx.find_lcinterlocking(self.profile)
        self.assertIsNone(where)
        self.assertIn("submodule", why)

    def test_loaded_with_M_after_the_others(self):
        cmd = self.dry_run("--no-dfm")["command"]          # DFM, when present, comes last
        self.assertEqual(cmd[-2:], ["-M", str(self.bundled)])

    def test_flag_keeps_it_off_the_command_line(self):
        res = self.dry_run("--no-lcinterlocking")
        self.assertNotIn(str(self.bundled), res["command"])
        self.assertIn("--no-lcinterlocking", res["lcinterlocking"])

    def test_real_submodule_is_a_freecad_workbench(self):
        real = self._saved
        require_vendor(self, real / "InitGui.py", "LCInterlocking")
        self.assertIn("LCInterlockingWorkbench", (real / "InitGui.py").read_text(encoding="utf-8"))
        self.assertTrue((real / "lasercut" / "join.py").is_file())    # what a profile copy is recognised by


class CarbonTests(unittest.TestCase):
    """Carbon is a server: nothing is loaded, the launcher says how Publish to Manufacturing connects."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.profile = Path(self.tmp.name) / "profile"
        (self.profile / "config").mkdir(parents=True)
        self.env = mock.patch.dict(os.environ, {}, clear=False)
        self.env.start()
        os.environ.pop("CARBON_API_KEY", None)
        os.environ.pop("CARBON_URL", None)

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def settings(self, data):
        (self.profile / "config" / "nxstyle.json").write_text(json.dumps(data))

    def test_not_set_up_by_default(self):
        self.assertIn("not set up", launch_nx.find_carbon(self.profile))

    def test_switched_off_by_flag_or_config(self):
        self.assertEqual(launch_nx.find_carbon(self.profile, disabled=True), "off (--no-carbon)")
        self.settings({"manufacturing": "none"})
        self.assertIn("manufacturing", launch_nx.find_carbon(self.profile))

    def test_key_source_is_named_never_the_key(self):
        self.settings({"carbon": {"url": "https://app.carbon.ms"}})
        self.assertIn("API key missing", launch_nx.find_carbon(self.profile))
        key = self.profile / "config" / "carbon.key"
        key.write_text("crbn_secretsecret1234")
        why = launch_nx.find_carbon(self.profile)
        self.assertIn(str(key), why)
        os.environ["CARBON_API_KEY"] = "crbn_fromtheenvironment"
        why = launch_nx.find_carbon(self.profile)
        self.assertIn("CARBON_API_KEY", why)
        self.assertNotIn("secret", why)
        self.assertNotIn("fromtheenvironment", why)

    def test_flag_turns_the_commands_off(self):
        exe = Path(self.tmp.name) / "FreeCAD"
        exe.write_text("")

        def dry(*flags):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                launch_nx.main(["--freecad", str(exe), "--profile", str(self.profile), "--dry-run", *flags])
            return json.loads(out.getvalue())
        res = dry("--no-carbon")
        self.assertEqual(res["carbon"], "off (--no-carbon)")
        self.assertEqual(res["command"], dry()["command"])          # a server: nothing is loaded either way
        env = launch_nx.build_env(launch_nx.prepare_profile(self.profile), {"NXSTYLE_CARBON": "0"})
        self.assertEqual(env["NXSTYLE_CARBON"], "0")


class DFMTests(unittest.TestCase):
    """The DFM add-on behind Analysis > Molded Part Validation: bundled, loaded only with its OCP, its OCP
    folder put on FreeCAD's path with -M, switched off on its own."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        # resolved, as pick_install resolves FreeCAD's path: a TEMP given in 8.3 form (RUNNER~1 on GitHub's
        # Windows runners) comes back long, and the paths compared below must be in one form
        root = Path(self.tmp.name).resolve()
        self.bundled = root / "vendor" / "FreeCAD-DFM-Workbench"
        (self.bundled / "freecad" / "DFM").mkdir(parents=True)
        (self.bundled / "freecad" / "DFM" / "init_gui.py").write_text("")
        self.bin = root / "FreeCAD" / "bin"                 # a Windows install: python311.dll and python3.dll
        self.bin.mkdir(parents=True)
        for name in ("FreeCAD.exe", "python.exe", "python3.dll", "python311.dll"):
            (self.bin / name).write_text("")
        self.install = launch_nx.Install(self.bin / "FreeCAD.exe", (1, 1, 4))
        self.root = root / "nxroot"
        self.deps = self.root / "pydeps" / "py311"
        self.profile = root / "profile"
        self._saved = launch_nx.DFM_DIR, launch_nx.default_profile_root
        launch_nx.DFM_DIR = self.bundled
        launch_nx.default_profile_root = lambda: self.root

    def tearDown(self):
        launch_nx.DFM_DIR, launch_nx.default_profile_root = self._saved
        self.tmp.cleanup()

    def give_ocp(self, folder):
        (folder / "OCP").mkdir(parents=True)
        (folder / "OCP" / "__init__.py").write_text("")

    def dry_run(self, *flags):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            launch_nx.main(["--freecad", str(self.install.exe), "--profile", str(self.profile), "--dry-run",
                            *flags])
        return json.loads(out.getvalue())

    def test_python_tag_is_not_taken_from_the_stable_abi_dll(self):
        exe, tag = launch_nx.freecad_python(self.install)
        self.assertEqual((exe, tag), (self.bin / "python.exe", "py311"))
        self.assertEqual(launch_nx.dfm_deps_dir(self.install), self.deps)

    def test_off_without_ocp_and_says_how_to_get_it(self):
        where, why = launch_nx.find_dfm(self.profile, self.install)
        self.assertEqual(where, ())
        self.assertIn("--install-dfm-deps", why)

    def test_bundled_with_its_ocp_folder_first(self):
        self.give_ocp(self.deps)
        where, why = launch_nx.find_dfm(self.profile, self.install)
        self.assertEqual(where, (self.deps, self.bundled))
        self.assertTrue(why.startswith("bundled"))

    def test_ocp_in_freecads_own_python_is_enough(self):
        self.give_ocp(self.bin / "Lib" / "site-packages")
        self.assertEqual(launch_nx.find_dfm(self.profile, self.install)[0], (self.bundled,))

    def test_profile_install_is_not_loaded_twice(self):
        self.give_ocp(self.deps)
        pkg = self.profile / "data" / "Mod" / "DFM" / "freecad" / "DFM"
        pkg.mkdir(parents=True)
        (pkg / "init_gui.py").write_text("")
        where, why = launch_nx.find_dfm(self.profile, self.install)
        self.assertEqual(where, (self.deps,))
        self.assertIn("NX profile", why)

    def test_switched_off_by_flag_or_config(self):
        self.give_ocp(self.deps)
        self.assertEqual(launch_nx.find_dfm(self.profile, self.install, disabled=True)[0], ())
        (self.profile / "config").mkdir(parents=True)
        (self.profile / "config" / "nxstyle.json").write_text('{"dfm": "none"}')
        where, why = launch_nx.find_dfm(self.profile, self.install)
        self.assertEqual(where, ())
        self.assertIn("dfm", why)

    def test_missing_submodule_says_how_to_get_it(self):
        self.give_ocp(self.deps)
        (self.bundled / "freecad" / "DFM" / "init_gui.py").unlink()
        where, why = launch_nx.find_dfm(self.profile, self.install)
        self.assertEqual(where, ())
        self.assertIn("submodule", why)

    def test_loaded_last_with_M_and_flag_keeps_it_off(self):
        self.give_ocp(self.deps)
        cmd = self.dry_run()["command"]
        self.assertEqual(cmd[-4:], ["-M", str(self.deps), "-M", str(self.bundled)])
        res = self.dry_run("--no-dfm")
        self.assertNotIn(str(self.bundled), res["command"])
        self.assertNotIn(str(self.deps), res["command"])
        self.assertIn("--no-dfm", res["dfm"])

    def test_deps_pinned_and_installed_without_their_requirements(self):
        calls = []

        def pip(cmd, env=None):  # what the vtk wheel leaves: its DLLs and its Python package
            calls.append(cmd)
            target = Path(cmd[cmd.index("--target") + 1])   # a staging folder, swapped in on success
            for d in ("vtk.libs", "vtkmodules", "OCP"):
                (target / d).mkdir(parents=True, exist_ok=True)
            (target / "OCP" / "__init__.py").write_text("")
            (target / "vtk.py").write_text("")
            return 0
        saved = launch_nx.subprocess.call
        launch_nx.subprocess.call = pip
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(launch_nx.main(["--freecad", str(self.install.exe), "--install-dfm-deps"]), 0)
        finally:
            launch_nx.subprocess.call = saved
        (cmd,) = calls
        self.assertEqual(cmd[:4], [str(self.bin / "python.exe"), "-m", "pip", "install"])
        self.assertIn("--no-deps", cmd)                    # vtk's numpy 2 would shadow FreeCAD's
        self.assertTrue(cmd[cmd.index("--target") + 1].startswith(str(self.deps)))
        self.assertTrue(all("==" in d for d in launch_nx.DFM_DEPS) and all(d in cmd for d in launch_nx.DFM_DEPS))
        # FreeCAD's own vtkmodules must stay the one imported (FEM); OCP keeps the DLLs it links to
        self.assertEqual(sorted(p.name for p in self.deps.iterdir()),
                         [".nxstyle-dfm-complete", "OCP", "vtk.libs"])

    def test_real_submodule_is_a_freecad_workbench(self):
        real = self._saved[0]
        init = real / "freecad" / "DFM" / "init_gui.py"
        require_vendor(self, init, "FreeCAD-DFM-Workbench")
        text = init.read_text(encoding="utf-8")
        self.assertIn("DFMWorkbench", text)
        self.assertIn("LGPL-2.1-or-later", (real / "package.xml").read_text(encoding="utf-8"))


class NxtTests(unittest.TestCase):
    """FreeCAD-Nxt, a trial: bundled but off by default, on with --nxt or "nxt": true, FreeCAD 1.1 or newer."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name).resolve()
        self.bundled = root / "vendor" / "FreeCAD-Nxt"
        (self.bundled / "freecad" / "nxt").mkdir(parents=True)
        (self.bundled / "freecad" / "nxt" / "init_gui.py").write_text("")
        self.profile = root / "profile"
        self.install = launch_nx.Install(root / "FreeCAD.exe", (1, 1, 4))
        self._saved = launch_nx.NXT_DIR
        launch_nx.NXT_DIR = self.bundled

    def tearDown(self):
        launch_nx.NXT_DIR = self._saved
        self.tmp.cleanup()

    def _config(self, text):
        (self.profile / "config").mkdir(parents=True, exist_ok=True)
        (self.profile / "config" / "nxstyle.json").write_text(text)

    def dry_run(self, *flags):
        exe = Path(self.tmp.name) / "FreeCAD"          # never run: a lone GUI binary is not asked its version
        exe.write_text("")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            launch_nx.main(["--freecad", str(exe), "--profile", str(self.profile), "--dry-run", *flags])
        return json.loads(out.getvalue())

    def test_off_by_default(self):
        where, why = launch_nx.find_nxt(self.profile, self.install)
        self.assertIsNone(where)
        self.assertIn("--nxt", why)

    def test_on_by_flag_or_config(self):
        self.assertEqual(launch_nx.find_nxt(self.profile, self.install, enabled=True)[0], self.bundled)
        self._config('{"nxt": true}')
        self.assertEqual(launch_nx.find_nxt(self.profile, self.install)[0], self.bundled)
        self._config('{"nxt": "yes"}')                    # only true turns it on
        self.assertIsNone(launch_nx.find_nxt(self.profile, self.install)[0])

    def test_needs_freecad_1_1(self):
        old = launch_nx.Install(self.install.exe, (1, 0, 2))
        where, why = launch_nx.find_nxt(self.profile, old, enabled=True)
        self.assertIsNone(where)
        self.assertIn("1.1", why)

    def test_profile_install_is_not_loaded_twice(self):
        pkg = self.profile / "data" / "Mod" / "FreeCAD-Nxt" / "freecad" / "nxt"
        pkg.mkdir(parents=True)
        (pkg / "init_gui.py").write_text("")
        where, why = launch_nx.find_nxt(self.profile, self.install, enabled=True)
        self.assertIsNone(where)
        self.assertIn("NX profile", why)

    def test_missing_submodule_says_how_to_get_it(self):
        (self.bundled / "freecad" / "nxt" / "init_gui.py").unlink()
        where, why = launch_nx.find_nxt(self.profile, self.install, enabled=True)
        self.assertIsNone(where)
        self.assertIn("submodule", why)

    def test_default_command_is_unchanged_and_flag_adds_it_last(self):
        off = self.dry_run()
        self.assertNotIn(str(self.bundled), off["command"])
        on = self.dry_run("--nxt")
        self.assertEqual(on["command"], off["command"] + ["-M", str(self.bundled)])
        self.assertTrue(on["nxt"].startswith("bundled"))

    def test_real_submodule_is_a_namespace_package(self):
        real = self._saved
        init = real / "freecad" / "nxt" / "init_gui.py"
        require_vendor(self, init, "FreeCAD-Nxt")
        self.assertFalse((real / "InitGui.py").exists())            # no workbench: loaded as freecad.nxt
        manifest = (real / "package.xml").read_text(encoding="utf-8")
        self.assertIn("LGPL-2.1-or-later", manifest)
        self.assertIn("<freecadmin>1.1.0</freecadmin>", manifest)
        self.assertIn('"CheckAddonUpdates"', (real / "freecad" / "nxt" / "core" / "settings.py")
                      .read_text(encoding="utf-8"))                 # the preference NXStyle sets (nxstyle/nxt.py)


@unittest.skipUnless(os.name == "nt", "job objects are Windows-only")
class MemoryCeilingTests(unittest.TestCase):
    """A runaway test run must stop at its ceiling instead of exhausting the machine."""

    def run_child(self, code, gb=0.5, stats=None):
        # hidden=False: same job limits; a console child opens no window either way
        return launch_nx.run_on_hidden_desktop([sys.executable, "-c", code], dict(os.environ), timeout_s=60,
                                               max_memory_gb=gb, hidden=False, stats=stats)

    def test_runaway_allocation_is_stopped_at_the_ceiling(self):
        stats = {}
        code = self.run_child("b = []\nwhile True: b.append(bytearray(64 << 20))", stats=stats)
        self.assertEqual(code, launch_nx.STATUS_NO_MEMORY)
        self.assertGreaterEqual(stats["peak_mb"], stats["limit_mb"] - 64)

    def test_single_huge_request_is_refused_not_granted(self):
        # FreeCAD's runaway on 2026-10-12 asked for ~15 GB at once
        with tempfile.TemporaryDirectory() as tmp:
            verdict = Path(tmp) / "verdict.txt"
            probe = ("import ctypes\nk = ctypes.WinDLL('kernel32')\nk.VirtualAlloc.restype = ctypes.c_void_p\n"
                     "k.VirtualAlloc.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint32, ctypes.c_uint32]\n"
                     "p = k.VirtualAlloc(None, 2 << 30, 0x3000, 4)\n"
                     f"open({str(verdict)!r}, 'w').write('granted' if p else 'refused')")
            self.assertEqual(self.run_child(probe, gb=0.5), launch_nx.STATUS_NO_MEMORY)
            self.assertEqual(verdict.read_text(), "refused")

    def test_modest_run_is_left_alone(self):
        stats = {}
        self.assertEqual(self.run_child("b = bytearray(50 << 20)", stats=stats), 0)
        self.assertGreater(stats["peak_mb"], 40)        # the instrument measured the child

    def test_second_concurrent_run_is_refused(self):
        import ctypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateMutexW.restype = ctypes.c_void_p
        held = k.CreateMutexW(None, True, launch_nx.HARNESS_MUTEX)
        try:
            # a different thread must hold it: a Win32 mutex is re-entrant for its owner
            import threading
            result = {}

            def other():
                try:
                    self.run_child("pass")
                except launch_nx.HarnessBusy:
                    result["busy"] = True
            t = threading.Thread(target=other)
            t.start()
            t.join(30)
            self.assertTrue(result.get("busy"))
        finally:
            k.ReleaseMutex(ctypes.c_void_p(held))
            k.CloseHandle(ctypes.c_void_p(held))


class ConsoleEncodingTests(unittest.TestCase):
    """The report prints NXStyle's own tick and star on a console that cannot encode them."""

    def _cp1252(self):
        buf = io.BytesIO()
        return buf, io.TextIOWrapper(buf, encoding="cp1252", errors="strict")

    def test_a_console_that_cannot_encode_them_replaces_instead_of_crashing(self):
        # NXStyle's labels carry these: the ribbon's done mark and the collector's empty mark
        buf, stream = self._cp1252()
        launch_nx.set_console_errors(stream)
        stream.write("✓ Select Edge (0) ✱")
        stream.flush()
        self.assertEqual(buf.getvalue().decode("cp1252"), "? Select Edge (0) ?")

    def test_judge_result_reports_a_check_that_carries_the_tick(self):
        result = {"schema": launch_nx.HARNESS_SCHEMA, "harness": "smoke", "run_id": "r", "status": "complete",
                  "planned": ["s_a"], "ran": ["s_a"],
                  "checks": [{"name": "ribbon tabs", "ok": True, "detail": "the next step is ticked ✓"},
                             {"name": "collector", "ok": False, "detail": "✱ needs an edge"}]}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "smoke.json"
            path.write_text(json.dumps(result), encoding="utf-8")
            buf, stream = self._cp1252()
            launch_nx.set_console_errors(stream)
            with contextlib.redirect_stdout(stream):
                code = launch_nx.judge_result(path, "smoke", "r", 0)
            stream.flush()
        self.assertEqual(code, 1)                    # the one failed check, not a UnicodeEncodeError
        out = buf.getvalue().decode("cp1252")
        self.assertIn("PASS  ribbon tabs", out)
        self.assertIn("FAIL  collector", out)
        self.assertIn("2 checks: 1 passed, 1 failed, 0 skipped", out)


class TimeLimitTests(unittest.TestCase):
    """A run's time limit grows with its plan; a run that hangs still ends."""


    PLAN = ("class Other:\n    def plan(self):\n        yield 1\n\n"
            "class Smoke:\n    def plan(self):\n        yield self.s_a, 100\n        yield self.s_b, 100\n"
            "        yield self.s_a, 100\n\n    def s_a(self):\n        yield 'not a step'\n")

    def test_counts_only_the_yields_of_smoke_plan(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "smoke.py"
            src.write_text(self.PLAN, encoding="utf-8")
            self.assertEqual(launch_nx.smoke_planned_steps(src), 3)
            src.write_text("class Smoke:\n    pass\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                launch_nx.smoke_planned_steps(src)

    def test_real_plan_is_counted(self):
        text = launch_nx.SMOKE_SOURCE.read_text(encoding="utf-8")
        plan = text.split("    def plan(self):", 1)[1].split("\n    def ", 1)[0]
        self.assertEqual(launch_nx.smoke_planned_steps(), plan.count("        yield self.s_"))

    def test_smoke_limit_for_a_small_and_a_large_plan(self):
        for steps in (5, launch_nx.smoke_planned_steps(), 200):   # a small plan, the real one, and a large one
            self.assertEqual(launch_nx.harness_timeout("smoke", "", steps=steps),
                             launch_nx.SMOKE_BASE_S + steps * launch_nx.SMOKE_STEP_S)
        self.assertEqual(launch_nx.harness_timeout("smoke", "", steps=11)
                         - launch_nx.harness_timeout("smoke", "", steps=10), launch_nx.SMOKE_STEP_S)

    def test_full_self_test_fits_with_room(self):
        # The measured runs of the 87-step plan (2026-11-01): 679 s on an otherwise idle machine and 1705 s
        # while other work held the machine at 80 % CPU (1478 s of step work). The old fixed 600 s ended the
        # idle run, and a per-step allowance must cover the loaded one too.
        loaded_wall_s, loaded_steps = 1705, 87
        steps = launch_nx.smoke_planned_steps()
        limit = launch_nx.harness_timeout("smoke", "")
        self.assertGreater(limit, 600)
        self.assertGreaterEqual(limit, loaded_wall_s / loaded_steps * steps)

    def test_tutorial_limit_grows_with_the_tutorials(self):
        self.assertEqual(launch_nx.harness_timeout("tutorial", "A,B,C"),
                         launch_nx.TUTORIAL_BASE_S + 3 * launch_nx.TUTORIAL_EACH_S)

    def test_override_wins_and_must_be_positive(self):
        self.assertEqual(launch_nx.harness_timeout("smoke", "", override=42), 42)
        self.assertEqual(launch_nx.harness_timeout("tutorial", "A,B", override=42), 42)
        with self.assertRaises(ValueError):
            launch_nx.harness_timeout("smoke", "", override=0)
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            launch_nx.main(["--smoke-test", "out", "--timeout", "-5"])

    @unittest.skipUnless(os.name == "nt", "the job-object runner is Windows-only")
    def test_hung_run_is_ended_at_the_limit(self):
        t0 = time.monotonic()
        try:
            code = launch_nx.run_on_hidden_desktop([sys.executable, "-c", "import time; time.sleep(120)"],
                                                   dict(os.environ), timeout_s=launch_nx.harness_timeout(
                                                       "smoke", "", override=2), hidden=False)
        except launch_nx.HarnessBusy:
            self.skipTest("another NX-style run holds the harness")   # not this test's business
        self.assertIsNone(code)                       # main() reports None as "timed out", exit 3
        self.assertLess(time.monotonic() - t0, 30)

    @unittest.skipUnless(os.name == "nt", "the job-object runner is Windows-only")
    def test_override_reaches_the_run_and_a_real_hang_returns_exit_3(self):
        # negative control: a run that really exceeds its limit is ended by the runner, and main() reports 3.
        # --timeout 2 must replace the computed limit, not sit beside it.
        with tempfile.TemporaryDirectory() as tmp:
            install = launch_nx.Install(Path(sys.executable), (1, 1, 4))
            sleeper = [sys.executable, "-c", "import time; time.sleep(120)"]
            seen = {}
            real = launch_nx.run_on_hidden_desktop

            def spy(cmd, env, timeout_s, **kw):
                seen["timeout_s"] = timeout_s
                try:
                    return real(cmd, env, timeout_s, **kw)
                except launch_nx.HarnessBusy:
                    self.skipTest("another NX-style run holds the harness")   # not this test's business

            with mock.patch.object(launch_nx, "pick_install", return_value=install), \
                 mock.patch.object(launch_nx, "build_command", return_value=sleeper), \
                 mock.patch.object(launch_nx, "run_on_hidden_desktop", side_effect=spy), \
                 contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                code = launch_nx.main(["--smoke-test", str(Path(tmp) / "out"),
                                       "--profile", str(Path(tmp) / "profile"), "--timeout", "2"])
        self.assertEqual(code, 3)                       # a run past its limit ends as timeout
        self.assertEqual(seen["timeout_s"], 2)          # --timeout, not the computed limit


if __name__ == "__main__":
    unittest.main()
