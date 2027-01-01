# SPDX-License-Identifier: LGPL-2.1-or-later
"""Finding, installing and running JModelica, without having it: a stand-in archive and stand-in programs."""

import contextlib
import hashlib
import io
import json
import os
import sys
import tarfile
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "NXStyle"))
sys.path.insert(0, str(ROOT))
import launch_nx  # noqa: E402
from nxstyle import fmi2, jmodelica  # noqa: E402

KEY = "windows-x86_64" if os.name == "nt" else "linux-x86_64"


def fake_home(folder, version="2.17.2"):
    home = Path(folder)
    (home / "lib").mkdir(parents=True)
    (home / "lib" / "Compiler.jar").write_bytes(b"")
    (home / "version.txt").write_text(version + "\n", encoding="utf-8")
    if os.name == "nt":
        (home / "ucrt64" / "bin").mkdir(parents=True)
        (home / "ucrt64" / "bin" / "gcc.exe").write_bytes(b"")
    return home


class Base(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tmp = Path(folder.name).resolve()
        clean = {k: v for k, v in os.environ.items() if k not in jmodelica.VARIABLES}
        clean.update(LOCALAPPDATA=str(self.tmp / "local"), XDG_DATA_HOME=str(self.tmp / "local"), HOME=str(self.tmp),
                     PATH=str(self.tmp / "nowhere"))
        for patch in (mock.patch.dict(os.environ, clean, clear=True),
                      mock.patch.object(jmodelica, "platform_key", lambda: KEY),
                      mock.patch.object(jmodelica.sys, "platform", "win32" if os.name == "nt" else "linux")):
            patch.start()
            self.addCleanup(patch.stop)


class Discovery(Base):
    def test_not_installed_says_how_to_get_it(self):
        self.assertIsNone(jmodelica.discover())
        self.assertIn("--install-jmodelica", jmodelica.status())
        with self.assertRaises(jmodelica.JModelicaError) as caught:
            jmodelica.require()
        self.assertIn("--install-jmodelica", str(caught.exception))

    def test_order(self):
        mine, setting, variable = (fake_home(p, v) for p, v in ((jmodelica.install_dir(), "1"), (self.tmp / "b", "2"),
                                                                (self.tmp / "c", "3")))
        self.assertEqual(jmodelica.discover().home, mine.resolve())
        os.environ["JMODELICA_HOME"] = str(variable)
        self.assertEqual(jmodelica.discover().version, "3")
        os.environ["NXSTYLE_JMODELICA"] = str(mine)
        self.assertEqual(jmodelica.discover().version, "1")
        self.assertEqual(jmodelica.discover(str(setting)).version, "2")

    def test_a_wrong_folder_is_not_papered_over(self):
        fake_home(jmodelica.install_dir())
        with self.assertRaises(jmodelica.JModelicaError) as caught:
            jmodelica.discover(str(self.tmp / "gone"))
        self.assertIn("jmodelica_home", str(caught.exception))
        self.assertIn("gone", jmodelica.status(str(self.tmp / "gone")))

    def test_octalabs_installation_is_found(self):
        home = fake_home(jmodelica._octalab_dir() / "pymodelica" / "home")
        self.assertEqual(jmodelica.discover().home, home.resolve())

    def test_a_missing_c_compiler_is_named(self):
        home = fake_home(jmodelica.install_dir())
        if os.name == "nt":
            (home / "ucrt64" / "bin" / "gcc.exe").unlink()
        with self.assertRaises(jmodelica.JModelicaError) as caught:
            jmodelica.require()
        self.assertIn("compiler" if os.name == "nt" else "gcc, g++, make", str(caught.exception))


class Install(Base):
    def archive(self, names=("lib/Compiler.jar", "version.txt"), top="jmodelica-2.17.2/", evil=()):
        path = self.tmp / f"release{jmodelica.ARCHIVES[KEY][0]}"
        members = [(top + n, b"2.17.2") for n in names] + [(n, b"x") for n in evil]
        if path.suffix == ".zip":
            with zipfile.ZipFile(path, "w") as z:
                for name, data in members:
                    z.writestr(name, data)
        else:
            with tarfile.open(path, "w:gz") as t:
                for name, data in members:
                    info = tarfile.TarInfo(name)
                    info.size = len(data)
                    t.addfile(info, io.BytesIO(data))
        suffix, _sha, size = jmodelica.ARCHIVES[KEY]
        patch = mock.patch.dict(jmodelica.ARCHIVES, {KEY: (suffix, hashlib.sha256(path.read_bytes()).hexdigest(), size)})
        patch.start()
        self.addCleanup(patch.stop)
        return path

    def leftovers(self):
        return [p.name for p in jmodelica.install_dir().parent.iterdir() if p.name.startswith("jm-")]

    def test_from_a_file(self):
        said = []
        found = jmodelica.install(self.archive(), lambda f, text: said.append(text))
        self.assertEqual((found.home, found.version), (jmodelica.install_dir(), "2.17.2"))
        self.assertEqual(jmodelica.discover().home, found.home.resolve())
        self.assertEqual(said[-1], "Installed")
        self.assertEqual(self.leftovers(), [])

    def test_downloaded(self):
        data = self.archive().read_bytes()

        class Response(io.BytesIO):
            headers = {"Content-Length": str(len(data))}
        asked = []
        with mock.patch.object(jmodelica.urllib.request, "urlopen",
                               lambda request, timeout: asked.append(request.full_url) or Response(data)):
            jmodelica.install()
        self.assertEqual(asked, [jmodelica.BASE_URL + jmodelica.archive_name()])
        self.assertIsNotNone(jmodelica.discover())

    def test_no_internet(self):
        with mock.patch.object(jmodelica.urllib.request, "urlopen", side_effect=OSError("no route")):
            with self.assertRaises(jmodelica.JModelicaError) as caught:
                jmodelica.install()
        self.assertIn("no route", str(caught.exception))

    def test_a_wrong_file_replaces_nothing(self):
        path = self.archive()
        old = fake_home(jmodelica.install_dir(), "old")
        path.write_bytes(path.read_bytes() + b"changed")
        with self.assertRaises(jmodelica.JModelicaError) as caught:
            jmodelica.install(path)
        self.assertIn("SHA-256", str(caught.exception))
        self.assertEqual(jmodelica.installation(old, "").version, "old")

    def test_an_archive_cannot_write_outside(self):
        for evil in ("../outside.txt", "a/../../outside.txt"):
            with self.subTest(evil), self.assertRaises(jmodelica.JModelicaError) as caught:
                jmodelica.install(self.archive(evil=(evil,)))
            self.assertIn("unsafe", str(caught.exception))
        self.assertEqual(list(self.tmp.rglob("outside.txt")), [])
        self.assertIsNone(jmodelica.discover())

    def test_replaces_the_previous_one(self):
        fake_home(jmodelica.install_dir(), "old")
        self.assertEqual(jmodelica.install(self.archive()).version, "2.17.2")
        self.assertEqual(self.leftovers(), [])

    def test_cancelled(self):
        with self.assertRaises(jmodelica.Cancelled):
            jmodelica.install(self.archive(), cancelled=lambda: True)
        self.assertIsNone(jmodelica.discover())
        self.assertEqual(self.leftovers(), [])

    def test_every_archive_is_pinned(self):
        for key, (suffix, sha, size) in jmodelica.ARCHIVES.items():
            with self.subTest(key):
                self.assertRegex(sha, r"^[0-9a-f]{64}$")
                self.assertTrue(jmodelica.archive_name(key).endswith(suffix) and size > 10)


class Running(Base):
    def test_output_and_code(self):
        seen = []
        code, output = jmodelica.run([sys.executable, "-c", "print('one'); print('two'); raise SystemExit(3)"], self.tmp,
                                     on_line=seen.append)
        self.assertEqual((code, output.split(), seen), (3, ["one", "two"], ["one", "two"]))

    def test_cancel_and_limit_end_the_children_too(self):
        # the child of the child writes a file for as long as it lives
        child = "import time\nwhile True:\n    open('alive', 'w').write(str(time.time())); time.sleep(0.05)"
        parent = f"import subprocess, sys; subprocess.run([sys.executable, '-c', {child!r}])"
        for how in ("cancel", "limit"):
            with self.subTest(how):
                begin = time.monotonic()
                options = {"cancelled": lambda: (self.tmp / "alive").exists()} if how == "cancel" else {"limit": 2}
                with self.assertRaises(jmodelica.JModelicaError):
                    jmodelica.run([sys.executable, "-c", parent], self.tmp, **options)
                self.assertLess(time.monotonic() - begin, 20)
                (self.tmp / "alive").unlink(missing_ok=True)
                time.sleep(0.4)
                self.assertFalse((self.tmp / "alive").exists())

    def test_errors_without_noise(self):
        log = ("Warning at line 1, in file 'C:\\tmp\\M.mo':\n  something minor\n"
               "Error at line 4, column 7, in file 'C:\\tmp\\M.mo':\n  Cannot find class or component declaration for y\n")
        text = jmodelica.readable_error(log)
        self.assertEqual(text, "Error at line 4, column 7, in M.mo:\n  Cannot find class or component declaration for y")
        # only an exception: what the tools printed before it is kept
        text = jmodelica.readable_error("gcc: something\nmake: *** [all] Stop.\norg.jmodelica.CcodeCompilationException: "
                                        "Compilation of generated C code failed.")
        self.assertIn("make: ***", text)


class Compiling(Base):
    def command(self):
        """The command that would run, and its environment."""
        seen = []
        with mock.patch.object(jmodelica, "run", lambda *a, **k: seen.extend((a[0], a[2])) or (1, "stopped")), \
                self.assertRaises(jmodelica.JModelicaError):
            jmodelica.compile_model("model M end M;", "M", jmodelica.discover())
        return seen

    def options(self):
        """The compiler options of the command that would run."""
        return [o for c in self.command()[0] if c.startswith("-opt=") for o in c.removeprefix("-opt=").split(",")]

    def test_the_number_of_c_compilers_at_once(self):
        fake_home(jmodelica.install_dir())
        self.assertEqual(self.options(), [])
        os.environ["NXSTYLE_COMPILE_JOBS"] = "1"
        self.assertEqual(self.options(), ["max_n_proc:1"])
        for wrong in ("0", "-1", "many"):
            os.environ["NXSTYLE_COMPILE_JOBS"] = wrong
            self.assertEqual(self.options(), [])

    def test_only_releases_with_the_two_defects_are_worked_around(self):
        fake_home(jmodelica.install_dir())
        for version, defective in (("2.14", True), ("2.15.0-rc1", True), ("2.15.0", False), (jmodelica.RELEASE, False)):
            with self.subTest(version), mock.patch.dict(os.environ):
                os.environ.pop("MAKEFLAGS", None)
                (jmodelica.install_dir() / "version.txt").write_text(version, encoding="utf-8")
                command, env = self.command()
                self.assertEqual([c for c in command if c.startswith("-opt=")],
                                 ["-opt=" + ",".join(jmodelica.OPTIONS)] if defective else [])
                self.assertEqual(jmodelica.LENIENT[0] in env.get("MAKEFLAGS", ""), defective)


class Fmu(Base):
    def test_an_fmu_cannot_write_outside(self):
        path = self.tmp / "bad.fmu"
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("../evil.txt", "x")
        with self.assertRaises(fmi2.FmuError):
            fmi2.unpack(path, self.tmp / "out")
        self.assertFalse((self.tmp / "evil.txt").exists())

    def test_packed_again(self):
        folder = self.tmp / "fmu"
        (folder / "binaries" / "win64").mkdir(parents=True)
        (folder / "modelDescription.xml").write_text("<x/>", encoding="utf-8")
        (folder / "binaries" / "win64" / "M.dll").write_bytes(b"dll")
        jmodelica.pack(folder, self.tmp / "M.fmu")
        with zipfile.ZipFile(self.tmp / "M.fmu") as z:
            self.assertEqual(sorted(z.namelist()), ["binaries/win64/M.dll", "modelDescription.xml"])


class Launcher(Base):
    def report(self, *flags, settings=None):
        exe = self.tmp / "FreeCAD 1.1" / "bin" / ("FreeCAD.exe" if os.name == "nt" else "FreeCAD")
        exe.parent.mkdir(parents=True, exist_ok=True)
        exe.write_bytes(b"")
        exe.chmod(0o755)
        profile = self.tmp / "p"
        (profile / "config").mkdir(parents=True, exist_ok=True)
        (profile / "config" / "nxstyle.json").write_text(json.dumps(settings or {}), encoding="utf-8")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            launch_nx.main(["--freecad", str(exe), "--profile", str(profile), "--dry-run", *flags])
        return json.loads(out.getvalue())["jmodelica"]

    def test_status_and_switches(self):
        self.assertIn("not installed", self.report())
        self.assertEqual(self.report("--no-motion"), "off (--no-motion)")
        self.assertIn("off (nxstyle.json", self.report(settings={"motion": "none"}))
        home = fake_home(self.tmp / "own", "9.9")
        self.assertIn("9.9", self.report(settings={"jmodelica_home": str(home)}))

    def test_install_needs_no_freecad(self):
        path = self.tmp / "not-the-release.zip"
        path.write_bytes(b"x")
        err = io.StringIO()
        with contextlib.redirect_stderr(err), mock.patch.object(launch_nx, "pick_install", side_effect=AssertionError):
            self.assertEqual(launch_nx.main(["--install-jmodelica", str(path)]), 1)
        self.assertIn("SHA-256", err.getvalue())


if __name__ == "__main__":
    unittest.main()
