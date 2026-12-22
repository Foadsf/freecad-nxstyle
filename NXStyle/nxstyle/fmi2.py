# SPDX-License-Identifier: LGPL-2.1-or-later
"""Read and run FMI 2.0 co-simulation FMUs (no FreeCAD, standard library only).

FreeCAD's Python has numpy and scipy but no FMU tool, and an FMU is native code
that can crash the program that loads it. So this file is two things: a module
to read an FMU's description and results, and a script that runs an FMU in a
process of its own (``python fmi2.py job.json``), which can be stopped at any
time without harm to the document.

The job file::

    {"fmu": "<unpacked FMU folder>", "stop": 2.0, "steps": 400, "tolerance": 1e-8,
     "outputs": ["joint.phi", ...], "result": "<file to write>",
     "runs": [{"length": 0.1}, {}]}

Each entry of ``runs`` sets parameters and simulates once. The result file has
the runs one after another, each ``steps + 1`` rows of time and the outputs, as
native doubles. Progress is printed as ``progress 0.25``; a failed run ends the
script with exit code 1 and the reason in ``<result>.json``, unless the job says
``"keep_going": true``, when a failed run is filled with NaN and listed.
"""

from __future__ import annotations

import array
import ctypes
import json
import math
import os
import platform
import sys
import xml.etree.ElementTree as ElementTree
import zipfile
from pathlib import Path

OK, WARNING, DISCARD, ERROR, FATAL, PENDING = range(6)
STATUS = ("OK", "warning", "discard", "error", "fatal error", "pending")
MAX_BYTES = 1 << 30


class FmuError(RuntimeError):
    """An FMU that cannot be read, loaded or simulated, and why."""


class Variable:
    __slots__ = ("name", "reference", "kind", "causality", "variability", "start", "unit", "description", "negated")

    def __init__(self, name, reference, kind, causality, variability, start, unit, description):
        self.name, self.reference, self.kind = name, reference, kind
        self.causality, self.variability = causality, variability
        self.start, self.unit, self.description = start, unit, description

    @property
    def settable(self) -> bool:
        """A parameter that may be changed before a run without compiling again."""
        return self.causality == "parameter" and self.variability in ("fixed", "tunable")


class Description:
    """What modelDescription.xml says that a co-simulation run needs."""

    def __init__(self, root: ElementTree.Element):
        cs = root.find("CoSimulation")
        if root.get("fmiVersion") != "2.0" or cs is None:
            raise FmuError("This is not an FMI 2.0 co-simulation FMU.")
        self.name = root.get("modelName", "")
        self.guid = root.get("guid", "")
        self.identifier = cs.get("modelIdentifier", "")
        self.tool = root.get("generationTool", "")
        self.variables: dict[str, Variable] = {}
        for el in root.iterfind("ModelVariables/ScalarVariable"):
            value = next((c for c in el if c.tag in ("Real", "Integer", "Boolean", "Enumeration", "String")), None)
            if value is None:
                continue
            self.variables[el.get("name", "")] = Variable(
                el.get("name", ""), int(el.get("valueReference", "0")), value.tag, el.get("causality", "local"),
                el.get("variability", "continuous"), value.get("start"), value.get("unit", ""),
                el.get("description", ""))

    @property
    def parameters(self) -> list[str]:
        """The model's own parameters that can be set before a run."""
        return [n for n, v in self.variables.items() if v.settable and not n.startswith("_")]


def read_description(fmu: str | Path) -> Description:
    """The description of an FMU file or an unpacked FMU folder."""
    fmu = Path(fmu)
    try:
        if fmu.is_dir():
            root = ElementTree.parse(fmu / "modelDescription.xml").getroot()
        else:
            with zipfile.ZipFile(fmu) as archive:
                root = ElementTree.fromstring(archive.read("modelDescription.xml"))
    except (OSError, KeyError, zipfile.BadZipFile, ElementTree.ParseError) as exc:
        raise FmuError(f"{fmu.name} is not a readable FMU: {exc}") from None
    return Description(root)


def unpack(fmu: str | Path, folder: str | Path) -> Path:
    """Unpack an FMU into ``folder`` (made if missing); refuses paths that leave it."""
    folder = Path(folder).resolve()
    try:
        with zipfile.ZipFile(fmu) as archive:
            members = archive.infolist()
            if sum(m.file_size for m in members) > MAX_BYTES:
                raise FmuError(f"{Path(fmu).name} unpacks to more than 1 GB.")
            for member in members:
                target = (folder / member.filename).resolve()
                if target != folder and folder not in target.parents:
                    raise FmuError(f"{Path(fmu).name} holds an unsafe path: {member.filename!r}")
            folder.mkdir(parents=True, exist_ok=True)
            archive.extractall(folder)
    except zipfile.BadZipFile:
        raise FmuError(f"{Path(fmu).name} is not an FMU: it is not a ZIP archive.") from None
    (folder / "resources").mkdir(exist_ok=True)
    return folder


def library_path(folder: Path, identifier: str) -> Path:
    machine = platform.machine().lower()
    arm = machine in ("arm64", "aarch64")
    if os.name == "nt":
        names, suffix = ["win64"], ".dll"
    elif sys.platform == "darwin":
        names, suffix = (["darwin64", "aarch64-darwin", "x86_64-darwin"]), ".dylib"
    else:
        names, suffix = (["linux64", "aarch64-linux"] if not arm else ["aarch64-linux", "linux64"]), ".so"
    for name in names:
        path = folder / "binaries" / name / (identifier + suffix)
        if path.is_file():
            return path
    have = sorted(p.name for p in (folder / "binaries").glob("*")) if (folder / "binaries").is_dir() else []
    raise FmuError(f"The FMU has no library for this computer (it has: {', '.join(have) or 'none'}).")


# --------------------------------------------------------------------------
# The C interface
# --------------------------------------------------------------------------
_P, _S, _R, _I, _N, _U = (ctypes.c_void_p, ctypes.c_char_p, ctypes.c_double, ctypes.c_int, ctypes.c_size_t,
                          ctypes.c_uint)
# The logger is variadic in C and JModelica passes ("%s", text). The first variable argument arrives like a sixth
# fixed one, except on Apple silicon, where it is the first one on the stack: after eight that are in registers.
_APPLE_ARM = sys.platform == "darwin" and platform.machine().lower() == "arm64"
_LOGGER = ctypes.CFUNCTYPE(None, _P, _S, _I, _S, _S, *([_P] * (4 if _APPLE_ARM else 1)))


class _Callbacks(ctypes.Structure):
    _fields_ = [("logger", _LOGGER), ("allocate", _P), ("free", _P), ("finished", _P), ("environment", _P)]


class Fmu:
    """One loaded FMU. JModelica's allow one instance at a time in a process, made again for each run."""

    def __init__(self, folder: str | Path):
        self.folder = Path(folder).resolve()
        self.description = read_description(self.folder)
        path = library_path(self.folder, self.description.identifier)
        self._directory = os.add_dll_directory(str(path.parent)) if hasattr(os, "add_dll_directory") else None
        try:
            self._lib = ctypes.CDLL(str(path))
        except OSError as exc:
            raise FmuError(f"The FMU's library cannot be loaded: {exc}") from None
        self.messages: list[str] = []
        libc = ctypes.cdll.msvcrt if os.name == "nt" else ctypes.CDLL(None)
        self._logger = _LOGGER(self._log)
        self._callbacks = _Callbacks(self._logger, ctypes.cast(libc.calloc, _P), ctypes.cast(libc.free, _P), None, None)
        self._instance = None
        self._bind("fmi2Instantiate", _P, _S, _I, _S, _S, ctypes.POINTER(_Callbacks), _I, _I)
        self._bind("fmi2SetupExperiment", _I, _P, _I, _R, _R, _I, _R)
        self._bind("fmi2DoStep", _I, _P, _R, _R, _I)
        for name in ("fmi2EnterInitializationMode", "fmi2ExitInitializationMode", "fmi2Terminate"):
            self._bind(name, _I, _P)
        self._bind("fmi2FreeInstance", None, _P)
        for kind, ctype in (("Real", _R), ("Integer", _I), ("Boolean", _I)):
            for verb in ("Get", "Set"):
                self._bind(f"fmi2{verb}{kind}", _I, _P, ctypes.POINTER(_U), _N, ctypes.POINTER(ctype))

    def _bind(self, name, result, *arguments):
        try:
            function = getattr(self._lib, name)
        except AttributeError:
            raise FmuError(f"The FMU's library has no function {name}.") from None
        function.restype, function.argtypes = result, list(arguments)

    def _log(self, _env, _name, status, category, message, *more):
        if message == b"%s":
            message = ctypes.cast(more[-1], _S).value if more[-1] else b""
        text = (message or b"").decode("utf-8", "replace").strip()
        if text and status not in (OK, PENDING):
            self.messages.append(text)
            del self.messages[:-40]

    def _check(self, status, doing):
        if status not in (OK, WARNING):
            detail = "\n".join(self.messages[-6:])
            raise FmuError(f"The solver failed while {doing} ({STATUS[status] if 0 <= status < 6 else status})."
                           + (f"\n{detail}" if detail else ""))

    def _set(self, values: dict):
        for name, value in values.items():
            variable = self.description.variables.get(name)
            if variable is None:
                raise FmuError(f"The model has no variable {name!r}.")
            if not variable.settable and variable.causality != "input":
                raise FmuError(f"{name} cannot be set: it is computed in the model or fixed when it is compiled.")
            kind = "Integer" if variable.kind == "Enumeration" else variable.kind
            if kind not in ("Real", "Integer", "Boolean"):
                raise FmuError(f"{name} is a {variable.kind} and cannot be set.")
            ctype = _R if kind == "Real" else _I
            number = float(value) if kind == "Real" else int(value)
            if not math.isfinite(number):
                raise FmuError(f"{name} cannot be set to {value}.")
            self._check(getattr(self._lib, f"fmi2Set{kind}")(self._instance, (_U * 1)(variable.reference), 1,
                                                            (ctype * 1)(number)), f"setting {name}")

    def _close(self):
        if self._instance:
            self._lib.fmi2FreeInstance(self._instance)
            self._instance = None

    def simulate(self, stop: float, steps: int, outputs: list[str], parameters: dict | None = None,
                 tolerance: float = 1e-8, progress=None) -> array.array:
        """One run from 0 to ``stop``: ``steps + 1`` rows of time and the outputs."""
        if not (stop > 0 and math.isfinite(stop) and steps >= 1):
            raise FmuError("A simulation needs an end time and a number of steps above zero.")
        description = self.description
        missing = [n for n in outputs if n not in description.variables or description.variables[n].kind != "Real"]
        if missing:
            raise FmuError(f"The model has no real variable {missing[0]!r}.")
        self.messages.clear()
        lib, count = self._lib, len(outputs)
        references = (_U * max(count, 1))(*[description.variables[n].reference for n in outputs])
        values = (_R * max(count, 1))()
        rows = array.array("d")
        self._instance = lib.fmi2Instantiate(description.identifier.encode(), 1, description.guid.encode(),
                                             (self.folder / "resources").as_uri().encode(),
                                             ctypes.byref(self._callbacks), 0, 1)
        if not self._instance:
            raise FmuError("The FMU could not be started." + ("\n" + "\n".join(self.messages[-6:])
                                                             if self.messages else ""))
        try:
            settings = {"_cs_rel_tol": tolerance} if "_cs_rel_tol" in description.variables else {}
            self._set({**settings, **(parameters or {})})
            self._check(lib.fmi2SetupExperiment(self._instance, 1, tolerance, 0.0, 1, stop), "setting up the run")
            self._check(lib.fmi2EnterInitializationMode(self._instance), "starting the initialization")
            self._check(lib.fmi2ExitInitializationMode(self._instance), "finding the starting position")
            for k in range(steps + 1):
                if k:
                    before = stop * (k - 1) / steps
                    self._check(lib.fmi2DoStep(self._instance, before, stop * k / steps - before, 1),
                                f"simulating from {before:.6g} s")
                if count:
                    self._check(lib.fmi2GetReal(self._instance, references, count, values), "reading the results")
                rows.append(stop * k / steps)
                rows.extend(values[:count])
                if progress:
                    progress(k / steps)
            lib.fmi2Terminate(self._instance)
        finally:
            self._close()
        return rows


# --------------------------------------------------------------------------
# The job, in its own process
# --------------------------------------------------------------------------
def run_job(job: dict, report=lambda fraction: None) -> dict:
    outputs, steps = list(job["outputs"]), int(job["steps"])
    runs = job.get("runs") or [{}]
    fmu = Fmu(job["fmu"])
    failed = {}
    with open(job["result"], "wb") as stream:
        for index, parameters in enumerate(runs):
            try:
                rows = fmu.simulate(float(job["stop"]), steps, outputs, parameters, float(job.get("tolerance", 1e-8)),
                                    lambda f, i=index: report((i + f) / len(runs)))
            except FmuError as exc:
                if not job.get("keep_going"):
                    raise
                failed[index] = str(exc)
                rows = array.array("d", [math.nan]) * ((steps + 1) * (len(outputs) + 1))
            rows.tofile(stream)
    return {"ok": True, "runs": len(runs), "steps": steps, "outputs": outputs, "failed": failed}


def main(argv: list[str]) -> int:
    job = json.loads(Path(argv[0]).read_text(encoding="utf-8"))
    shown = [-1]

    def report(fraction):
        percent = int(100 * fraction)
        if percent > shown[0]:
            shown[0] = percent
            print(f"progress {percent / 100:.2f}", flush=True)

    try:
        outcome, code = run_job(job, report), 0
    except (FmuError, OSError, MemoryError) as exc:
        outcome, code = {"ok": False, "error": str(exc) or type(exc).__name__}, 1
    temporary = Path(job["result"] + ".json.tmp")
    temporary.write_text(json.dumps(outcome), encoding="utf-8")
    os.replace(temporary, job["result"] + ".json")
    return code


def read_result(job: dict) -> tuple[dict, list[array.array]]:
    """The outcome of a finished job and one ``array`` of rows per run."""
    try:
        outcome = json.loads(Path(job["result"] + ".json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise FmuError("The simulation stopped without a result. The model's own code may have crashed.") from None
    if not outcome.get("ok"):
        raise FmuError(outcome.get("error") or "The simulation failed.")
    size = (outcome["steps"] + 1) * (len(outcome["outputs"]) + 1)
    data = array.array("d")
    with open(job["result"], "rb") as stream:
        data.frombytes(stream.read())
    if len(data) != size * outcome["runs"]:
        raise FmuError("The simulation's result file is incomplete.")
    return outcome, [data[i * size:(i + 1) * size] for i in range(outcome["runs"])]


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
