# SPDX-License-Identifier: LGPL-2.1-or-later
"""From a mechanism with drives and sensors to a machine that runs step by step (numpy, no FreeCAD).

``build`` writes the Modelica model with inputs for the drives and the document that says which signals a panel or a
controller sees; twin_machine.py explains the document. Units are those of the drawing: degrees and mm along a joint."""

from __future__ import annotations

import copy
import hashlib
import json
import math
import re

from . import jmodelica, twin_machine
from .drive_core import DCMotor, Servo, Stepper, drives
from .motion_core import Function, JointLoad, MotionError
from .motion_modelica import generate
from .motion_run import program

DEG, MM = math.pi / 180, 1e-3
SCALE, UNIT, WHAT = {"rz": DEG, "tz": MM}, {"rz": "deg", "tz": "mm"}, {"rz": "angle", "tz": "position"}
SENSORS = ("Encoder", "Potentiometer", "Limit Switch", "Position")


class Sensor:
    """A sensor on a joint. Positions are the joint's own measure in SI units (rad, m).

    Encoder        ``counts`` per rad or m, from the position at the start, or ``absolute`` from the joint's zero
    Potentiometer  0 V at ``low`` to ``volts`` at ``high``
    Limit Switch   reached ``above`` (or below) the position ``at``; left again behind ``hysteresis``; ``closed``: a
                   normally closed contact
    Position       the true position and speed, for a check or a display: no real sensor is that good"""

    def __init__(self, name, kind, joint, row="rz", counts=0.0, absolute=False, low=0.0, high=0.0, volts=5.0, at=0.0,
                 above=True, hysteresis=0.0, closed=False):
        self.name, self.kind, self.joint, self.row = name, kind, joint, row
        self.counts, self.absolute, self.low, self.high, self.volts = counts, absolute, low, high, volts
        self.at, self.above, self.hysteresis, self.closed = at, above, hysteresis, closed
        if kind not in SENSORS:
            raise MotionError(f"{name}: {kind} is not a kind of sensor.")
        if kind == "Encoder" and not (counts and math.isfinite(counts)):
            raise MotionError(f"{name}: an encoder needs its counts per turn.")
        if kind == "Potentiometer" and (low == high or not volts > 0):
            raise MotionError(f"{name}: a potentiometer needs two different end positions and a voltage.")
        if hysteresis < 0:
            raise MotionError(f"{name}: the hysteresis cannot be negative.")


class Tool:
    """A point of a link with its axes (columns), in assembly coordinates at the drawn pose, m."""

    def __init__(self, name, link, point, axes):
        self.name, self.link, self.point, self.axes = name, link, [float(x) for x in point], axes


class Twin:
    """The model and the document of a machine."""

    def __init__(self, model, document):
        self.model, self.document = model, document

    def compile(self, installation=None, cancelled=lambda: False, exact=False):
        """The unpacked FMU. Machines that differ only in numbers share one, unless ``exact``: an FMU for other
        programs has its own numbers in it."""
        installation = installation or jmodelica.require()
        if exact:
            return jmodelica.compile_model(self.model.text, self.model.name, installation, cancelled)
        fmu, values = program(self.model, installation, cancelled)
        self.document["parameters"] = values
        return fmu

    def write(self, path, installation=None, cancelled=lambda: False, exact=True):
        """A machine file."""
        twin_machine.pack(self.compile(installation, cancelled, exact), self.document, path)
        return path


def fingerprint(model, signals):
    """What a machine file belongs to: it changes with every number of the mechanism, but not with the last digits,
    which differ when parts were moved and put back, nor with a description."""
    def short(match):
        value = float(match.group())
        return f"{value:.9g}" if abs(value) > 1e-12 else "0"
    text = re.sub(r"-?\b\d+\.?\d*(?:e[-+]?\d+)?\b", short, re.sub(r'"(?:[^"\\]|\\.)*"', "", model.text))
    plain = json.dumps([{k: v for k, v in s.items() if k != "description"} for s in signals], sort_keys=True)
    plain = re.sub(r"-?\b\d+\.?\d*(?:e[-+]?\d+)?\b", short, plain)
    return hashlib.sha256((text + plain).encode()).hexdigest()


def build(mechanism, sensors=(), tool=None, title="", step=0.005, watchdog=1.0, source="", tolerance=1e-6):
    """The Twin of ``mechanism``."""
    if not 1e-4 <= step <= 0.1:
        raise MotionError("The step of a machine must be between 0.0001 and 0.1 s.")
    if not 0.1 <= watchdog <= 60:
        raise MotionError("The time without a sign of the controller must be between 0.1 and 60 s.")
    mechanism = copy.deepcopy(mechanism)
    by_name = {j.name: j for j in mechanism.joints}
    for s in sensors:                                        # a load of zero gives the joint a coordinate in the model
        j = by_name.get(s.joint)
        if j is None or s.row not in j.free:
            raise MotionError(f"{s.name}: there is no such motion to measure.")
        if not any(load.row == s.row for load in j.loads) and s.row not in j.driver:
            j.loads.append(JointLoad(f"{s.name} contact", "torque", s.row, function=Function("0")))
    model = generate(mechanism, title or mechanism.name, source=source, live=True)
    joints = {j.name: i for i, j in enumerate(model.mechanism.joints)}
    signals, used = [], set()

    def add(name, direction, kind, bind, unit="", description="", **more):
        if (name, direction) in used:
            raise MotionError(f"There are two signals {name}. Give the drives, sensors and tools different names.")
        used.add((name, direction))
        out = {"name": name, "direction": direction, "type": kind}
        out.update({"unit": unit} if unit else {}, **{k: v for k, v in more.items() if v is not None})
        out.update({"description": description} if description else {}, bind=bind)
        signals.append(out)

    def variable(name, factor=1.0, offset=0.0):
        return {"variable": name, "factor": factor, "offset": offset}

    moved = drives(model.mechanism)
    if moved:
        add("enable", "in", "bool", {"enable": True}, initial=False, safe=False,
            description="Power for the drives. It must change from false to true; false is the emergency stop")
        add("drives_on", "out", "bool", {"drives": True}, initial=False, description="The drives have power")
        add("fault", "out", "string", {"fault": True}, initial="", description="Why the drives were switched off")
    commands = {id(entry[0]): name for name, entry in model.inputs.items() if entry}
    for i, drive in moved:
        joint, row, c = model.mechanism.joints[i], drive.row, model.drive_names[drive.name]
        given, name, unit = commands[id(drive)], drive.name, UNIT[row]
        zero, at = joint.zero.get(row, 0.0), model.joints[i][row]
        if isinstance(drive, DCMotor):
            add(f"{name}.voltage", "in", "float", variable(given), "V", "Voltage at the motor", min=-drive.supply,
                max=drive.supply, initial=0.0, safe=0.0)
            add(f"{name}.current", "out", "float", variable(f"{c}.i"), "A", "Current through the motor", initial=0.0)
        elif isinstance(drive, Stepper):
            per_step = drive.angle
            add(f"{name}.target", "in", "int", {"variable": given, "stepper": {
                "angle": per_step, "speed": drive.live_speed, "acceleration": drive.live_acceleration}}, "steps",
                f"Position to go to; {1 / (per_step / drive.ratio / SCALE[row]):.6g} steps are 1 {unit}", initial=0)
            add(f"{name}.rate", "in", "float", {"rate": f"{name}.target"}, "steps/s", "Largest speed on the way to the target",
                min=0.0, max=drive.live_speed, initial=drive.live_speed)
            add(f"{name}.steps", "out", "int", {"steps": f"{name}.target"}, "steps", "Steps the driver has made",
                initial=0)
        elif isinstance(drive, Servo):
            low, high = joint.limits.get(row, (None, None))
            shown = [None if x is None else round(x / SCALE[row], 9) for x in (low, high)]
            add(f"{name}.target", "in", "float", variable(given, SCALE[row], -zero), unit, f"{WHAT[row].capitalize()} "
                f"that {joint.label} goes to", min=shown[0], max=shown[1], initial=round(zero / SCALE[row], 9))
            add(f"{name}.{WHAT[row]}", "out", "float", variable(at, SCALE[row], -zero), unit,
                f"{WHAT[row].capitalize()} of {joint.label}", initial=round(zero / SCALE[row], 9))
        add(f"{name}.{'torque' if row == 'rz' else 'force'}", "out", "float", variable(f"{c}.load"),
            "N m" if row == "rz" else "N", f"What the drive puts on {joint.label}", initial=0.0)
    for s in sensors:
        i = joints[s.joint]
        joint = model.mechanism.joints[i]
        zero, at, unit = joint.zero.get(s.row, 0.0), model.joints[i][s.row], UNIT[s.row]
        if s.kind == "Encoder":
            per = s.counts * SCALE[s.row]
            add(f"{s.name}.counts", "out", "int", {"variable": at, "offset": -zero if s.absolute else 0.0,
                                                   "counts": s.counts}, "counts",
                f"{per:.6g} counts are 1 {unit} of {joint.label}" + ("" if s.absolute else ", from the start"))
        elif s.kind == "Potentiometer":
            low, high = s.low / SCALE[s.row], s.high / SCALE[s.row]
            add(f"{s.name}.voltage", "out", "float", {"variable": at, "low": s.low - zero, "high": s.high - zero,
                                                      "volts": s.volts}, "V",
                f"0 V at {low:.6g} {unit}, {s.volts:.6g} V at {high:.6g} {unit} of {joint.label}", min=0.0, max=s.volts)
        elif s.kind == "Limit Switch":
            add(f"{s.name}.contact", "out", "bool", {"variable": at, "at": s.at - zero, "above": s.above,
                                                     "hysteresis": s.hysteresis, "closed": s.closed},
                description=f"{'Opens' if s.closed else 'Closes'} when {joint.label} is {'above' if s.above else 'below'} "
                f"{s.at / SCALE[s.row]:.6g} {unit}")
        else:
            add(f"{s.name}.{WHAT[s.row]}", "out", "float", variable(at, SCALE[s.row], -zero), unit,
                f"True {WHAT[s.row]} of {joint.label}")
            add(f"{s.name}.speed", "out", "float", variable(model.joints[i][s.row + "_v"], SCALE[s.row]), f"{unit}/s",
                f"True speed of {joint.label}")
    links = [{"name": model.mechanism.links[k].label, "index": k, "r": names["r"], "T": names["T"],
              "origin": [float(x) for x in model.origins[k]]}
             for k, names in enumerate(model.links) if names is not None and model.mechanism.links[k].mass > 0]
    if tool is not None:
        k = next((n for n, link in enumerate(links) if link["index"] == tool.link), None)
        if k is None:
            raise MotionError(f"{tool.name} is not on a moving part.")
        bind = {"link": k, "point": tool.point, "axes": [[float(x) for x in row] for row in tool.axes]}
        for axis in "xyz":
            add(f"{tool.name}.{axis}", "out", "float", {"tool": axis, **bind}, "mm", f"Position of {tool.name}, "
                "in the assembly's coordinates")
        for axis in "xyz":
            add(f"{tool.name}.r{axis}", "out", "float", {"tool": f"r{axis}", **bind}, "deg",
                f"Turn of {tool.name} about the fixed {axis.upper()} axis; first X, then Y, then Z")
    if not any(s["name"] not in ("enable", "drives_on", "fault") for s in signals):
        raise MotionError("The machine has nothing to operate or to show yet. Put a motor or a sensor on a joint.")
    return Twin(model, {
        "format": twin_machine.FORMAT, "title": title or mechanism.name, "source": source, "step_s": step,
        "tolerance": tolerance, "watchdog_s": watchdog, "drives": bool(moved), "fingerprint": fingerprint(model, signals),
        "parameters": dict(model.parameters), "signals": signals, "links": links})
