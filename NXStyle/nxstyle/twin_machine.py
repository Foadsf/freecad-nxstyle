# SPDX-License-Identifier: LGPL-2.1-or-later
"""A mechanism that runs step by step: its FMU, its motors' commands and its sensors (standard library only).

A *machine file* is an FMI 2.0 co-simulation FMU with ``resources/mechanism.json`` in it, which says what a panel or a
controller sees: signals in degrees, mm, N m, volts and counts, and how each belongs to the FMU's variables, which are
in SI units and count from the drawn pose. twin_doc.py writes it, twin_server.py runs it.

Every signal is one of Board Link's (name, direction, type, unit, min, max, initial, safe, description) with a ``bind``:

    inputs   {"variable", "factor", "offset"}                  the variable is value * factor + offset
             {"variable", "stepper": {"angle", "speed", "acceleration"}}   the driver of a stepper: it gets a target in
                                                               steps and makes them with limited speed and acceleration
             {"rate": input's name}                            the largest speed of that driver from now on, in steps/s
             {"enable": true}                                  the drives' power, see twin_server.py
    outputs  {"variable", "factor", "offset"}                  value = (variable - offset) / factor
             {"variable", "offset", "counts"}                  an encoder: whole counts, ``counts`` per rad or m
             {"variable", "low", "high", "volts"}              a potentiometer between two positions
             {"variable", "at", "above", "hysteresis", "closed"}   a limit switch; closed: opens when it is reached
             {"steps": input's name}                           the steps a stepper's driver has made
             {"tool": "x", "link", "point", "axes"}            the tool's position (x, y, z) or angles (rx, ry, rz)
             {"drives": true}, {"fault": true}"""

from __future__ import annotations

import ctypes
import json
import math
import os
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

try:
    from . import fmi2
except ImportError:
    import fmi2

FORMAT = "nxstyle-mechanism/1"
ENTRY = "resources/mechanism.json"


class MachineError(RuntimeError):
    """A machine file that cannot be used, and why."""


class LiveFmu(fmi2.Fmu):
    """An FMU that is advanced in steps; its state is kept between them."""

    def __init__(self, folder, inputs, outputs, parameters, tolerance):
        super().__init__(folder)
        known = self.description.variables
        for name in (*inputs, *outputs):
            if name not in known or known[name].kind != "Real":
                raise MachineError(f"The model has no variable {name}: the FMU and its description do not belong together.")
        self._bind("fmi2Reset", ctypes.c_int, ctypes.c_void_p)
        self.inputs, self.outputs = list(inputs), list(outputs)
        self._parameters, self._tolerance = dict(parameters), tolerance
        self._in = ((ctypes.c_uint * len(inputs))(*[known[n].reference for n in inputs]),
                    (ctypes.c_double * len(inputs))())
        self._out = ((ctypes.c_uint * len(outputs))(*[known[n].reference for n in outputs]),
                     (ctypes.c_double * len(outputs))())
        self.time = 0.0

    def start(self):
        """A new run from time 0."""
        self._close()
        self.messages.clear()
        d, lib = self.description, self._lib
        self._instance = lib.fmi2Instantiate(d.identifier.encode(), 1, d.guid.encode(),
                                             (self.folder / "resources").as_uri().encode(),
                                             ctypes.byref(self._callbacks), 0, 1)
        if not self._instance:
            raise fmi2.FmuError("The FMU could not be started." + "".join("\n" + m for m in self.messages[-6:]))
        settings = {"_cs_rel_tol": self._tolerance} if "_cs_rel_tol" in d.variables else {}
        self._set({**settings, **self._parameters})
        self._check(lib.fmi2SetupExperiment(self._instance, 1, self._tolerance, 0.0, 0, 0.0), "setting up the run")
        self._check(lib.fmi2EnterInitializationMode(self._instance), "starting the initialization")
        self._check(lib.fmi2ExitInitializationMode(self._instance), "finding the starting position")
        self.time = 0.0

    def step(self, values, size):
        """Advance by ``size`` seconds with the inputs constant."""
        references, numbers = self._in
        if len(numbers):
            numbers[:] = values
            self._check(self._lib.fmi2SetReal(self._instance, references, len(numbers), numbers), "setting the inputs")
        self._check(self._lib.fmi2DoStep(self._instance, self.time, size, 1), f"simulating from {self.time:.6g} s")
        self.time += size

    def read(self):
        """{name: value} of the outputs."""
        references, numbers = self._out
        self._check(self._lib.fmi2GetReal(self._instance, references, len(numbers), numbers), "reading the results")
        values = dict(zip(self.outputs, numbers))
        for name, value in values.items():
            if not math.isfinite(value):
                raise fmi2.FmuError(f"The solver gave no number for {name}.")
        return values

    def close(self):
        self._close()
        if os.name == "nt" and self._lib is not None:        # or its file cannot be deleted
            handle, self._lib = self._lib._handle, None
            ctypes.windll.kernel32.FreeLibrary(ctypes.c_void_p(handle))


class StepperDriver:
    """Counts a stepper towards its target like the driver of a real one: with a largest speed (steps/s) and
    acceleration (steps/s2), so that it stops where it should without passing it."""

    def __init__(self, speed, acceleration, angle):
        self.speed, self.acceleration, self.angle = speed, acceleration, angle
        self.position = self.rate = 0.0

    def advance(self, target, size, power, limit=math.inf):
        """The motor's commanded speed in rad/s during the next ``size`` seconds. ``limit``: a lower largest speed."""
        if not power:                                        # no power: no steps are counted
            self.rate = 0.0
            return 0.0
        left, a = target - self.position, self.acceleration
        # the speed from which it can still stop in the way that is left, one step of the computer later
        most = min(self.speed, limit, a * (math.sqrt(size * size + 2 * abs(left) / a) - size))
        wanted = math.copysign(most, left)
        self.rate += max(-a * size, min(a * size, wanted - self.rate))
        if abs(left) <= max(abs(self.rate) * size, 1e-9) and abs(self.rate) <= 2 * a * size:
            self.rate = left / size                          # the last bit, exactly
            self.position = float(target)
        else:
            self.position += self.rate * size
        return self.rate * self.angle


def _angles(m):
    """Turns about the fixed x, y and z axes (degrees), in this order, that give the rotation matrix ``m``."""
    y = math.atan2(-m[2][0], math.hypot(m[0][0], m[1][0]))
    if math.cos(y) > 1e-9:
        x, z = math.atan2(m[2][1], m[2][2]), math.atan2(m[1][0], m[0][0])
    else:                                                    # pointing along z: x and z do the same
        x, z = math.atan2(-m[1][2], m[1][1]), 0.0
    return [math.degrees(a) for a in (x, y, z)]


def quaternion(m):
    """(x, y, z, w) of a rotation matrix."""
    t = m[0][0] + m[1][1] + m[2][2]
    choice = max(range(4), key=lambda k: t if k == 3 else m[k][k])
    if choice == 3:
        q = [m[2][1] - m[1][2], m[0][2] - m[2][0], m[1][0] - m[0][1], 1 + t]
    else:
        i, j, k = choice, (choice + 1) % 3, (choice + 2) % 3
        q = [0.0] * 4
        q[i], q[j], q[k] = 1 + m[i][i] - m[j][j] - m[k][k], m[j][i] + m[i][j], m[k][i] + m[i][k]
        q[3] = m[k][j] - m[j][k]
    size = math.sqrt(sum(x * x for x in q))
    return [x / size for x in q]


def _product(a, b):
    return [[sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)] for i in range(3)]


def read_document(path):
    """mechanism.json of a machine file (or of its unpacked folder)."""
    path = Path(path)
    try:
        if path.is_dir():
            text = (path / ENTRY).read_text(encoding="utf-8")
        else:
            with zipfile.ZipFile(path) as archive:
                text = archive.read(ENTRY).decode("utf-8")
        document = json.loads(text)
    except KeyError:
        raise MachineError(f"{path.name} is an FMU, but not a machine file: it does not describe its signals. Export it "
                           "with Motion > Machine > Export Machine in FreeCAD NX-Style.") from None
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        raise MachineError(f"{path.name} is not a readable machine file: {exc}") from None
    if document.get("format") != FORMAT:
        raise MachineError(f"{path.name} has the format {document.get('format')!r}; this program reads {FORMAT}.")
    return document


class Machine:
    """A machine file at work. ``power`` is whether the drives have power; twin_server.py decides that."""

    def __init__(self, path, step=None):
        self.document = read_document(path)
        self.step_s = float(step or self.document["step_s"])
        self.signals = self.document["signals"]
        self.links = self.document["links"]
        self._folder, self._fmu = None, None
        folder = Path(path)
        try:
            if not folder.is_dir():
                self._folder = tempfile.mkdtemp(prefix="nxstyle-machine-")
                folder = fmi2.unpack(path, Path(self._folder) / "fmu")
            self._prepare(folder)
        except BaseException:
            self.close()
            raise

    def _prepare(self, folder):
        self._drivers, self._rates, self._writers, variables, wanted = {}, {}, [], [], {}
        for s in self.signals:
            bind = s["bind"]
            if s["direction"] == "in" and "variable" in bind:
                variables.append(bind["variable"])
                if "stepper" in bind:
                    p = bind["stepper"]
                    self._drivers[s["name"]] = StepperDriver(p["speed"], p["acceleration"], p["angle"])
                self._writers.append((s["name"], bind))
            elif s["direction"] == "in" and "rate" in bind:
                self._rates[bind["rate"]] = s["name"]
            elif s["direction"] == "out" and "variable" in bind:
                wanted[bind["variable"]] = None
        self._powered = bool(self.document.get("drives"))
        for link in self.links:
            wanted.update(dict.fromkeys((*link["r"], *link["T"])))
        self._fmu = LiveFmu(folder, variables + (["drives_on"] if self._powered else []), list(wanted),
                            self.document["parameters"], float(self.document.get("tolerance", 1e-6)))
        self.reset()

    def reset(self):
        """Back to time 0, at rest in the drawn pose."""
        self._fmu.start()
        for driver in self._drivers.values():
            driver.position = driver.rate = 0.0
        self._raw = self._fmu.read()
        self._switches = {}
        self.power = False

    @property
    def time(self):
        return self._fmu.time

    def step(self, inputs, power, size=None):
        """Advance one step with these inputs (values as in the signals)."""
        size = size or self.step_s
        values = []
        for name, bind in self._writers:
            if "stepper" in bind:
                limit = float(inputs[self._rates[name]]) if name in self._rates else math.inf    # older files have none
                values.append(self._drivers[name].advance(float(inputs[name]), size, power, limit))
            else:
                values.append(float(inputs[name]) * bind["factor"] + bind["offset"])
        self.power = bool(power)
        self._fmu.step(values + ([1.0 if power else 0.0] if self._powered else []), size)
        self._raw = self._fmu.read()

    def outputs(self, fault=""):
        """{output's name: its value now}."""
        out = {}
        for s in self.signals:
            if s["direction"] == "out":
                out[s["name"]] = self._sense(s["name"], s["bind"], fault)
        return out

    def _sense(self, name, bind, fault):
        if "variable" in bind:
            x = self._raw[bind["variable"]]
            if "counts" in bind:
                return math.floor((x - bind["offset"]) * bind["counts"] + 1e-9)
            if "volts" in bind:
                return bind["volts"] * max(0.0, min(1.0, (x - bind["low"]) / (bind["high"] - bind["low"])))
            if "at" in bind:
                # reached at its position, left again only behind the hysteresis
                beyond = (x - bind["at"]) * (1 if bind["above"] else -1)
                reached = beyond >= (-bind["hysteresis"] if self._switches.get(name) else 0.0)
                self._switches[name] = reached
                return reached != bind["closed"]
            return (x - bind["offset"]) / bind["factor"]
        if "steps" in bind:
            return round(self._drivers[bind["steps"]].position)
        if "tool" in bind:
            return self._tool(bind)
        return self.power if "drives" in bind else fault

    def _pose(self, link):
        """(Q, d) of a link: a point x of the drawn pose is at Q x + d, in m."""
        t = [self._raw[n] for n in link["T"]]
        q = [[t[3 * j + i] for j in range(3)] for i in range(3)]         # Modelica's T turns the other way
        r, o = [self._raw[n] for n in link["r"]], link["origin"]
        return q, [r[i] - sum(q[i][j] * o[j] for j in range(3)) for i in range(3)]

    def _tool(self, bind):
        q, d = self._pose(self.links[bind["link"]])
        what = bind["tool"]
        if len(what) == 1:
            i = "xyz".index(what)
            return 1000 * (d[i] + sum(q[i][j] * bind["point"][j] for j in range(3)))
        return _angles(_product(q, bind["axes"]))["xyz".index(what[1])]

    def poses(self):
        """Seven numbers for each link: where the assembly's origin has moved with it (mm), and its turn (x, y, z, w)."""
        out = []
        for link in self.links:
            q, d = self._pose(link)
            out += [1000 * x for x in d] + quaternion(q)
        return out

    def describe(self):
        """The description for Board Link."""
        d = self.document
        plain = [{k: v for k, v in s.items() if k != "bind"} for s in self.signals]
        return {
            "format": "board-link-description/1", "title": d["title"],
            "board": {"id": "nxstyle-mechanism", "name": "Mechanism"},
            "plant": d.get("source", ""), "fingerprint": d["fingerprint"],
            "execution": "virtual twin: rigid bodies in an FMU, not in real time and without hardware",
            "step_s": self.step_s, "watchdog_s": float(d.get("watchdog_s", 1.0)),
            "capabilities": ["time", "control", "safe", "auxiliary"], "signals": plain,
            "auxiliary": [{"name": "poses", "type": "float", "size": 7 * len(self.links),
                           "description": "For each moving part: position of the drawing's origin in mm, and quaternion "
                           "x, y, z, w"}],
            "links": [link["name"] for link in self.links]}

    def close(self):
        if self._fmu is not None:
            self._fmu.close()
            self._fmu = None
        if self._folder:
            shutil.rmtree(self._folder, ignore_errors=True)
            self._folder = None


def main_module():
    """The text of ``__main__.py`` in a machine file: Python runs a ZIP archive that has one."""
    return ('import os, sys\n'
            'if sys.version_info < (3, 9):\n'
            '    sys.exit("This machine needs Python 3.9 or newer.")\n'
            'here = os.path.dirname(os.path.abspath(__file__))\n'
            'sys.path.insert(0, os.path.join(here, "resources", "server"))\n'
            'import twin_server\n'
            'sys.exit(twin_server.main([here, *sys.argv[1:]]))\n')


SERVER_FILES = ("fmi2.py", "twin_machine.py", "twin_wiring.py", "twin_server.py")


def pack(fmu_folder, document, path):
    """Write a machine file from an unpacked FMU: the FMU, its signals and the server that runs it."""
    path, here = Path(path), Path(__file__).resolve().parent
    fresh = path.with_name(path.name + ".part")
    try:
        with zipfile.ZipFile(fresh, "w", zipfile.ZIP_DEFLATED) as z:
            for p in sorted(Path(fmu_folder).rglob("*")):
                if p.is_file():
                    z.write(p, p.relative_to(fmu_folder).as_posix())
            z.writestr(ENTRY, json.dumps(document, indent=1, ensure_ascii=False))
            z.writestr("__main__.py", main_module())
            for name in SERVER_FILES:
                z.write(here / name, f"resources/server/{name}")
        os.replace(fresh, path)
    finally:
        fresh.unlink(missing_ok=True)


if __name__ == "__main__":
    print(json.dumps(read_document(sys.argv[1]), indent=1))
