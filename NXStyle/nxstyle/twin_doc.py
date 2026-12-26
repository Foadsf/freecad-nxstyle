# SPDX-License-Identifier: LGPL-2.1-or-later
"""Motors and sensors in a document, as elements of a motion Solution (motion_doc.py), and the machine they make.

Numbers are those of a data sheet, in its units. ``ELEMENTS`` makes the dialogs; ``apply`` puts a motor on the
mechanism, for the offline solution as well as for a machine that something else controls; ``machine`` is that one."""

import math
import os

from . import motion_doc, motion_fc, twin_machine, twin_model
from .drive_core import DCMotor, Drive, Servo, Stepper
from .motion_core import MotionError
from .motion_doc import ALONG, FORMULA_TIP, SPEED, SI, TO_SI, Field

DRIVES = ("DCMotor", "Stepper", "Servo")
KINDS = (*DRIVES, "Sensor")

JOINT = [Field("Joint", "Joint", "joint"),
         Field("Along", "Motion", "choice", choices=ALONG, tip="Only a cylindrical joint has a choice")]
GEAR = [Field("Ratio", "Gear ratio", "number", 1.0, "", tip="Turns of the motor per turn of what follows: the joint, or "
              "the spindle or pinion of a sliding joint. Negative: the other way round"),
        Field("Lead", "Travel per turn", "number", 5.0, "mm", tip="Of the spindle, or the circumference of the pinion. "
              "Only a sliding joint has it")]


def off(choices, tip=""):
    return [Field("WithoutPower", "Without power", "choice", choices=choices, tip=tip),
            Field("BrakeTorque", "Brake holds", "number", 0.0, "N m", ("WithoutPower", ("Holding Brake",)),
                  tip="The torque at which the brake slips, at the motor's shaft")]


def offline(label, default, unit, tip):
    return [Field("Formula", label, "text", default, unit, tip=f"For Solve only; a running machine is commanded from "
                  f"outside. {tip}{FORMULA_TIP}")]


ELEMENTS = {
    "DCMotor": ("DC Motor", "A DC motor with a gear on a joint, commanded by its voltage. The numbers are in its data sheet", [
        *JOINT,
        Field("Supply", "Supply voltage", "number", 24.0, "V", tip="The command is limited to it, in both directions"),
        Field("TorqueConstant", "Torque constant", "number", 0.05, "N m/A", tip="Equal to the voltage constant in V s/rad"),
        Field("Resistance", "Resistance", "number", 2.0, "Ω"),
        Field("Inductance", "Inductance", "number", 1.0, "mH"),
        Field("LargestCurrent", "Largest current", "number", 0.0, "A", tip="The driver stage limits it; 0: no limit"),
        Field("RotorInertia", "Rotor inertia", "number", 100.0, "g cm²"),
        Field("Viscous", "Friction", "number", 0.0, "N m s/rad", tip="Of the motor, proportional to its speed"),
        *GEAR,
        Field("Efficiency", "Gear efficiency", "number", 100.0, "%", tip="The rest of the motor's torque is lost"),
        *off(["Coast", "Short Circuit", "Holding Brake"], "Short Circuit: the winding brakes a turning motor, but holds "
             "nothing"),
        *offline("Voltage", "24", "V", "")]),
    "Stepper": ("Stepper Motor", "A stepper motor with a gear on a joint, commanded by a position in steps. Overloaded, it "
                "loses steps", [
        *JOINT,
        Field("StepsPerTurn", "Steps per turn", "number", 200.0),
        Field("Microsteps", "Microsteps per step", "number", 16.0),
        Field("HoldingTorque", "Holding torque", "number", 0.4, "N m"),
        Field("HalfTorqueRate", "Half torque at", "number", 0.0, "steps/s", tip="The full steps per second at which half of the "
              "torque is left, from the motor's torque curve; 0: it stays the same"),
        Field("RotorInertia", "Rotor inertia", "number", 50.0, "g cm²"),
        Field("Damping", "Damping", "number", 0.2, tip="Of the rotor's own oscillation, as a fraction of the critical one"),
        *GEAR,
        Field("StepRate", "Largest step rate", "number", 1000.0, "steps/s", tip="Of the driver, in full steps"),
        Field("StepAcceleration", "Acceleration", "number", 5000.0, "steps/s²", tip="Of the driver, in full steps"),
        *off(["Coast", "Holding Brake"]),
        *offline("Position", "0", "microsteps", "")]),
    "Servo": ("Servo", "A motor with its own position controller on a joint: a servo drive or a hobby servo", [
        *JOINT,
        Field("LargestSpeed", "Largest speed", "number", 180.0, SPEED),
        Field("LargestTorque", "Largest torque", "number", 10.0, ("N m", "N"), tip="At the joint, behind the gear"),
        Field("PositionGain", "Position gain", "number", 20.0, "1/s", tip="Speed per distance to the target: 20 means that "
              "about 1/20 s is left to go"),
        Field("SpeedGain", "Speed gain", "number", 0.0, ("N m s/rad", "N s/m"), tip="Torque per error of the speed; 0: the "
              "largest torque at a tenth of the largest speed"),
        Field("IntegralTime", "Integral time", "number", 0.1, "s", tip="In this time the drive makes up for a constant load; "
              "0: never"),
        Field("Inertia", "Inertia of the motor", "number", 0.0, ("kg m²", "kg"), tip="Seen at the joint: the rotor's times the "
              "square of the gear ratio"),
        Field("WithoutPower", "Without power", "choice", choices=["Holding Brake", "Coast"], tip="The brake holds twice "
              "the largest torque"),
        *offline("Position", "0", ("deg", "mm"), "")]),
    "Sensor": ("Sensor", "What a controller learns about a joint", [
        *JOINT,
        Field("Type", "Sensor", "choice", choices=list(twin_model.SENSORS), tip="Position: the true position and speed, to "
              "check a controller. No real sensor is that good"),
        Field("Counts", "Counts per", "number", 2000.0, ("turn", "mm"), ("Type", ("Encoder",)), tip="All edges of both "
              "channels: four times the lines"),
        Field("Shaft", "Sits on", "choice", choices=["Joint", "Motor"], when=("Type", ("Encoder",)), tip="Motor: before the "
              "gear, so it counts per turn of the motor"),
        Field("Absolute", "Knows its position", "yes", False, when=("Type", ("Encoder",)), tip="An incremental encoder counts "
              "from the position at the start"),
        Field("From", "0 V at", "number", 0.0, ("deg", "mm"), ("Type", ("Potentiometer",))),
        Field("To", "Full voltage at", "number", 90.0, ("deg", "mm"), ("Type", ("Potentiometer",))),
        Field("Voltage", "Full voltage", "number", 5.0, "V", ("Type", ("Potentiometer",))),
        Field("At", "Switches at", "number", 0.0, ("deg", "mm"), ("Type", ("Limit Switch",))),
        Field("Side", "Reached when the joint is", "choice", choices=["Above", "Below"], when=("Type", ("Limit Switch",))),
        Field("Hysteresis", "Hysteresis", "number", 0.5, ("deg", "mm"), ("Type", ("Limit Switch",)), tip="It lets go this far "
              "behind the position where it switches"),
        Field("Contact", "Contact", "choice", choices=["Normally Open", "Normally Closed"], when=("Type", ("Limit Switch",)),
              tip="Normally Closed: the signal is true until the switch is reached, so that a broken wire is noticed")]),
}

SETTINGS = {
    "MachineStep": ("App::PropertyFloat", "Step of the running machine in s", 0.005),
    "MachineWatchdog": ("App::PropertyFloat", "The drives lose their power when the controller is silent for this time (s)",
                        1.0)}


def ratio(e, row):
    """Radians of the motor per radian or metre of the joint."""
    if row == "rz":
        return e.Ratio
    if e.Lead <= 0:
        raise MotionError(f"{e.Label}: a motor on a sliding joint needs the travel per turn of its spindle or pinion.")
    return e.Ratio * 2 * math.pi / (e.Lead * 1e-3)


def drive(e, joint, row, name):
    """The drive_core.Drive of an element on ``joint``."""
    kind = motion_doc.kind_of(e)
    if kind == "Servo":
        function = motion_doc._formula(e, e.Formula, f"{SI[row]} - {joint.zero.get(row, 0.0)!r}")
        return Servo(name, row, function, e.LargestSpeed * TO_SI[row], e.LargestTorque, e.PositionGain, e.SpeedGain,
                     e.IntegralTime, label=e.Label, inertia=e.Inertia, off=e.WithoutPower, brake=2 * e.LargestTorque)
    common = {"label": e.Label, "ratio": ratio(e, row), "inertia": e.RotorInertia * 1e-7, "off": e.WithoutPower,
              "brake": e.BrakeTorque}
    if kind == "DCMotor":
        return DCMotor(name, row, motion_doc._formula(e, e.Formula), e.TorqueConstant, e.Resistance, e.Inductance * 1e-3,
                       e.Supply, e.LargestCurrent, e.Efficiency / 100, viscous=e.Viscous, **common)
    motor = Stepper(name, row, None, e.StepsPerTurn, e.HoldingTorque, e.Microsteps, e.HalfTorqueRate, e.Damping,
                    e.StepRate, e.StepAcceleration, **common)
    motor.function = motion_doc._formula(e, e.Formula, f"*{motor.angle!r}")
    return motor


def apply(e, reading, name):
    """Put the element on ``reading.mechanism``: a motor on its joint; a sensor is only checked."""
    _index, joint = motion_doc.joint_of(e, reading)
    row = motion_doc._row(e, joint)
    if motion_doc.kind_of(e) == "Sensor":
        sensor(e, reading)
        return
    other = next((load for load in joint.loads if isinstance(load, Drive) and load.row == row), None)
    if other is not None:
        raise MotionError(f"{other.label} and {e.Label} are both on {joint.label}.")
    joint.loads.append(drive(e, joint, row, name))


def check(reading):
    """A joint that moves in a prescribed way leaves nothing to do for a motor."""
    for joint in reading.mechanism.joints:
        for load in joint.loads:
            if isinstance(load, Drive) and load.row in joint.driver:
                raise MotionError(f"{joint.label} has the motor {load.label} and is also moved by a Driver or a Robot Move. "
                                  "Remove or deactivate one of them.")


def _motor_ratio(e, joint, row):
    sim = motion_doc.simulation_of(e)
    for other in motion_doc.elements(sim) if sim else ():
        if other.Active and motion_doc.kind_of(other) in ("DCMotor", "Stepper") and other.Joint == e.Joint \
                and motion_doc.row_of(joint.kind, other.Along) == row:
            return abs(ratio(other, row))
    raise MotionError(f"{e.Label} sits on the motor of {joint.label}, which has none with a gear. Add the motor first, or put "
                      "the sensor on the joint.")


def sensor(e, reading):
    """The twin_model.Sensor of an element."""
    _index, joint = motion_doc.joint_of(e, reading)
    row = motion_doc._row(e, joint)
    unit = TO_SI[row]
    if e.Type == "Encoder":
        if e.Counts <= 0:
            raise MotionError(f"{e.Label}: an encoder needs its counts per turn.")
        if e.Shaft == "Motor":
            counts = e.Counts / (2 * math.pi) * _motor_ratio(e, joint, row)
        else:
            counts = e.Counts / (2 * math.pi) if row == "rz" else e.Counts * 1000
        more = {"counts": counts, "absolute": e.Absolute}
    elif e.Type == "Potentiometer":
        more = {"low": e.From * unit, "high": e.To * unit, "volts": e.Voltage}
    elif e.Type == "Limit Switch":
        more = {"at": e.At * unit, "above": e.Side == "Above", "hysteresis": e.Hysteresis * unit,
                "closed": e.Contact == "Normally Closed"}
    else:
        more = {}
    return twin_model.Sensor(e.Label, e.Type, joint.name, row, **more)


def settings(sim):
    """The Solution's own numbers for the running machine; a Solution from before gets them."""
    for name, (kind, text, value) in SETTINGS.items():
        motion_doc._prop(sim, kind, name, "Machine", text, value)
    return {"step": sim.MachineStep, "watchdog": sim.MachineWatchdog}


def machine(sim):
    """(Reading, twin_model.Twin) of a Solution: its assembly with motors and sensors, commanded from outside. Robot Moves
    are left out: they are commands too."""
    if sim.Assembly is None:
        raise MotionError(f"{sim.Label} has no assembly.")
    if sim.ModelFile:
        raise MotionError(f"{sim.Label} uses an edited model. A machine is made from the assembly: empty 'Edited model' "
                          "first.")
    motion_doc.to_design(sim)
    own = [e for e in motion_doc.elements(sim) if motion_doc.kind_of(e) != "RobotMove"]
    reading = motion_doc.apply(own, motion_fc.read(sim.Assembly, motion_doc.vector(sim.Gravity), motion_doc.overrides(own)))
    active = [e for e in own if e.Active]
    sensors = [sensor(e, reading) for e in active if motion_doc.kind_of(e) == "Sensor"]
    tool, robots = None, [e for e in active if motion_doc.kind_of(e) == "Robot"]
    if robots:
        from . import robot_fc
        e = robot_fc.tool_of(sim)
        tool = twin_model.Tool(e.Label, motion_doc.part_link(e, "Part", reading), motion_doc.vector(e.Point, 1e-3),
                               robot_fc.tool_axes(motion_doc.vector(e.Direction), motion_doc.vector(e.Side)))
    source = os.path.basename(sim.Document.FileName) or sim.Document.Label
    return reading, twin_model.build(reading.mechanism, sensors, tool, sim.Assembly.Label, source=source, **settings(sim))


def stale(path, sim):
    """Why a machine file is not that of the Solution as it is now, or an empty string."""
    document = twin_machine.read_document(path)
    if document["fingerprint"] == machine(sim)[1].document["fingerprint"]:
        return ""
    return (f"{os.path.basename(path)} is not the machine that {sim.Label} describes now: the assembly, a motor or a sensor "
            "has changed since it was exported. Export it again.")


def describe(document):
    """The signals of a machine in words."""
    lines = [f"{'Signal':<28} {'Type':<7} {'Unit':<7} Meaning"]
    for title, direction in (("From the panel or controller", "in"), ("To the panel or controller", "out")):
        lines += ["", title]
        for s in document["signals"]:
            if s["direction"] == direction:
                limits = f" ({s['min']:g} to {s['max']:g})" if "min" in s and "max" in s else ""
                lines.append(f"{s['name']:<28} {s['type']:<7} {s.get('unit', ''):<7} {s.get('description', '')}{limits}")
    return "\n".join(line.rstrip() for line in lines)
