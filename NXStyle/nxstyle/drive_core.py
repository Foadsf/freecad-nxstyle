# SPDX-License-Identifier: LGPL-2.1-or-later
"""Motors on the joints of a mechanism, as Modelica models with the numbers of a data sheet (no FreeCAD).

A drive is a load of a joint (motion_core.JointLoad). It gets its command in one of two ways: as a function of time
for the offline solution, or as an input of the FMU for a machine that something else controls (``generate(...,
live=True)``). The equations are the same, so the one checks the other.

DCMotor    v = R i + L di/dt + k w,  k i drives the rotor; the driver stage limits the current
Stepper    holding torque times the sine of the electrical angle between the commanded and the real position, so
           that an overloaded motor loses steps
Servo      a motor with its own controller: position, then speed with a proportional and integral part, both limited

``ratio`` is motor radians per radian or metre of the joint. Without power a motor coasts, a DC motor can be braked by
its short-circuited winding, and a holding brake can take the load. The brake is a stiff spring that slips at its
torque (Dahl's model), so it holds without creeping.

Not modelled: backlash, elastic gears, temperature, saturation, the ripple of a pulsed voltage."""

from __future__ import annotations

import math

from .motion_core import JointLoad, MotionError

OFF = ("Coast", "Short Circuit", "Holding Brake")
ON = "drives_on"                                             # the FMU's input that gives all drives their power: 0 or 1

HEAD = '''
  model {name} "{text}"
    extends Modelica.Mechanics.{domain}.Interfaces.PartialCompliant;
    parameter Real ratio "Turns of the motor per turn of the joint, or rad/m";
    parameter Real inertia "Of the rotor, kg.m2", viscous = 0 "Friction of the motor, N.m.s/rad";
    parameter Real brake = 0 "Torque at which the holding brake slips, at the motor, N.m";
    parameter Real bend = 0.002 "How far the motor turns until the brake slips, rad";
    Real on "1 with power, 0 without", w = ratio * der({rel}) "Speed of the motor, rad/s";
    Real motor "Torque of the motor before friction, rotor and gear, N.m";
    Real bristle(start = 0, fixed = true) "Bending of the brake, rad", hold "Torque of the brake, N.m";
    Real load "What the joint gets, N.m or N";
{variables}  equation
    der(bristle) = noEvent(if brake > 0 then (1 - on) * (w - abs(w) * bristle / bend) - on * bristle / 0.005 else 0);
    hold = (1 - on) * brake * (bristle + 0.0005 * der(bristle)) / bend;
{equations}    {effort} = -load;
  end {name};
'''
DC_VARIABLES = '''    parameter Real k "Torque constant, N.m/A, and voltage constant, V.s/rad", R, L;
    parameter Real loss = 0 "Share of the torque lost in the gear", limit "Largest current, A";
    parameter Real short = 0 "1: the winding is short-circuited without power";
    Real v "Voltage command, V", u "Voltage at the motor, V", i(start = 0, fixed = true) "Current, A";
'''
DC_EQUATIONS = '''    u = noEvent(max(min(v, k * w + R * limit), k * w - R * limit));
    L * der(i) = on * (u - k * w) - R * i - (1 - on) * short * k * w;
    motor = k * i;
    load = ratio * (motor - loss * noEvent(abs(motor)) * tanh(w) - viscous * w - inertia * der(w) - hold);
'''
STEP_VARIABLES = '''    parameter Real holding "Holding torque, N.m", teeth "Electrical turns per turn";
    parameter Real half "Speed at which half of the torque is left, rad/s";
    Real command "Commanded position, rad";
'''
STEP_EQUATIONS = '''    motor = on * holding / (1 + noEvent(abs(w)) / half) * sin(teeth * (command - ratio * {rel}));
    load = ratio * (motor - viscous * w - inertia * der(w) - hold);
'''
SERVO_VARIABLES = '''    parameter Real speed "Largest speed, rad/s or m/s", most "Largest torque or force";
    parameter Real kp "Position loop, 1/s", kv "Speed loop, N.m.s/rad or N.s/m", integral "1/s";
    Real target "Commanded position from the drawn pose", e "Error of the speed", ask, sum(start = 0, fixed = true);
'''
SERVO_EQUATIONS = '''    e = noEvent(max(-speed, min(speed, kp * (target - {rel})))) - der({rel});
    ask = kv * e + sum;
    motor = on * noEvent(max(-most, min(most, ask)));
    der(sum) = on * integral * (kv * e + noEvent(max(-most, min(most, ask))) - ask) - (1 - on) * 100 * sum;
    load = motor - inertia * der(w) - hold;
'''


def positive(label, **values):
    for name, value in values.items():
        if not (value > 0 and math.isfinite(value)):
            raise MotionError(f"{label}: the {name.replace('_', ' ')} must be above zero.")


def not_negative(label, **values):
    for name, value in values.items():
        if not (value >= 0 and math.isfinite(value)):
            raise MotionError(f"{label}: the {name.replace('_', ' ')} cannot be negative.")


class Drive(JointLoad):
    """A motor on a joint. ``function`` is its command over time for the offline solution, in ``unit``s."""

    model, text, variables, equations = "", "", "", ""
    command = ""                                             # the model's variable that is commanded
    rate = False                                             # live, the FMU's input is the command's rate
    strongest = 0.0                                          # the largest torque or force on the joint

    def __init__(self, name, row, function, label="", ratio=1.0, inertia=0.0, viscous=0.0, off="Coast", brake=0.0):
        super().__init__(name, "drive", row, function=function, label=label)
        self.ratio, self.off = float(ratio), off
        if not self.ratio or not math.isfinite(self.ratio):
            raise MotionError(f"{self.label}: the gear ratio cannot be zero.")
        not_negative(self.label, rotor_inertia=inertia, friction=viscous)
        if off not in OFF:
            raise MotionError(f"{self.label}: {off} is not something a motor does without power.")
        if off == "Holding Brake":
            positive(self.label, brake_torque=brake)
        self.values = {"ratio": self.ratio, "inertia": float(inertia), "viscous": float(viscous),
                       "brake": float(brake) if off == "Holding Brake" else 0.0}

    def write(self, component, domain, p, live, unique):
        """What motion_modelica.generate adds for this drive: (definition key, definition, declaration, equations,
        {input's name: component's variable})."""
        slide = domain["domain"] == "Translational"
        name = self.model + ("Slide" if slide else "")
        body = {k: v.replace("{rel}", domain["rel"]) for k, v in (("variables", self.variables),
                                                                  ("equations", self.equations))}
        definition = HEAD.format(name=name, text=self.text, **domain, **body)
        numbers = ", ".join(f"{k} = {p(f'{component}.{k}', v)}" for k, v in self.values.items())
        lines = [f"  {component}.on = {ON};"]
        if not live:
            lines.append(f"  {component}.{self.command} = {self.function.modelica()};")
            return name, definition, f"{name} {component}({numbers})", lines, {}
        what = unique(f"{component}_{self.command}" + ("_rate" if self.rate else ""))
        if self.rate:
            numbers += f", {self.command}(start = 0, fixed = true)"
            lines.append(f"  der({component}.{self.command}) = {what};")
        else:
            lines.append(f"  {component}.{self.command} = {what};")
        return name, definition, f"{name} {component}({numbers})", lines, {what: self.command}


class DCMotor(Drive):
    model, text = "DCMotor", "Brushed or electronically commutated DC motor with a gear, on a limited voltage source"
    variables, equations, command = DC_VARIABLES, DC_EQUATIONS, "v"

    def __init__(self, name, row, function, constant, resistance, inductance, supply, current=0.0, efficiency=1.0, **common):
        super().__init__(name, row, function, **common)
        positive(self.label, torque_constant=constant, resistance=resistance, inductance=inductance, supply_voltage=supply)
        not_negative(self.label, largest_current=current)
        if not 0 < efficiency <= 1:
            raise MotionError(f"{self.label}: the gear's efficiency must be above 0 and at most 100 %.")
        self.supply = float(supply)
        self.current = float(current) or 10.0 * supply / resistance          # more than it can ever draw
        self.strongest = abs(self.ratio) * constant * min(self.current, supply / resistance)
        self.values.update(k=float(constant), R=float(resistance), L=float(inductance), loss=1.0 - float(efficiency),
                           limit=self.current, short=1.0 if self.off == "Short Circuit" else 0.0)


class Stepper(Drive):
    model, text = "Stepper", "Stepper motor with a gear; it loses steps when its torque is not enough"
    variables, equations, command, rate = STEP_VARIABLES, STEP_EQUATIONS, "command", True

    def __init__(self, name, row, function, steps, holding, microsteps=1, half=0.0, damping=0.1,
                 rate=1000.0, acceleration=5000.0, **common):
        super().__init__(name, row, function, **common)
        positive(self.label, holding_torque=holding, rotor_inertia=self.values["inertia"], steps_per_turn=steps,
                 microsteps=microsteps, largest_step_rate=rate, acceleration=acceleration)
        not_negative(self.label, damping=damping, speed_of_half_torque=half)
        if steps % 4 or steps != int(steps) or microsteps != int(microsteps):
            raise MotionError(f"{self.label}: a stepper has a whole number of steps per turn that is a multiple of 4.")
        if self.off == "Short Circuit":
            raise MotionError(f"{self.label}: without power a stepper coasts or has a holding brake.")
        self.angle = 2 * math.pi / (steps * microsteps)      # of the motor, per microstep
        # what the driver does with a target, in microsteps per second and per second squared
        self.live_speed, self.live_acceleration = float(rate) * microsteps, float(acceleration) * microsteps
        self.strongest = abs(self.ratio) * holding
        teeth = steps / 4
        self.values.update(holding=float(holding), teeth=teeth, half=2 * math.pi * half / steps if half else 1e9)
        self.values["viscous"] += 2 * damping * math.sqrt(holding * teeth * self.values["inertia"])


class Servo(Drive):
    model, text = "Servo", "Motor with its own position controller, with limited speed and torque"
    variables, equations, command = SERVO_VARIABLES, SERVO_EQUATIONS, "target"

    def __init__(self, name, row, function, speed, most, gain=20.0, stiffness=0.0, integral=0.1, **common):
        common.setdefault("ratio", 1.0)
        super().__init__(name, row, function, **common)
        positive(self.label, largest_speed=speed, largest_torque=most, position_gain=gain)
        not_negative(self.label, speed_gain=stiffness, integral_time=integral)
        if self.off == "Short Circuit":
            raise MotionError(f"{self.label}: without power a servo coasts or has a holding brake.")
        self.strongest = float(most)
        self.values.update(speed=float(speed), most=float(most), kp=float(gain),
                           kv=float(stiffness) or 10.0 * most / speed, integral=1.0 / integral if integral else 0.0,
                           bend=2e-4 if row == "rz" else 2e-5)               # the brake is at the joint: rad or m


def drives(mechanism):
    """[(joint index, Drive)] of a mechanism."""
    return [(i, load) for i, j in enumerate(mechanism.joints) for load in j.loads if isinstance(load, Drive)]
