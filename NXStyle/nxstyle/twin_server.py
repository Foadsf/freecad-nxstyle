# SPDX-License-Identifier: LGPL-2.1-or-later
"""Runs a machine file and offers its signals with Board Link (standard library only, no FreeCAD).

    python axis.fmu --port 19110
    python axis.fmu --describe
    python axis.fmu --wiring axis.wiring.json --board 127.0.0.1:19102

Board Link (https://github.com/Foadsf/pyvsm/blob/main/docs/BOARD_LINK.md) is one JSON object per line over TCP. The
server leads the time: it advances the machine in steps, not faster than real time. This is a virtual twin; it is no
real time and no hardware.

The drives' power. A machine with drives has the input ``enable``. The drives get power when it *changes* from false to
true, and lose it when it is false, after a reset, when the solver fails, or when a client that has written a value goes
away or is silent for ``watchdog_s``. After that they stay off until someone switches off and on again: a connection
that comes back must not start a machine."""

from __future__ import annotations

import argparse
import base64
import collections
import json
import math
import os
import socket
import sys
import threading
import time

try:
    from . import fmi2, twin_wiring
    from .twin_machine import Machine, MachineError
except ImportError:
    import fmi2
    import twin_wiring
    from twin_machine import Machine, MachineError

PROTOCOL, VERSION, NAME = "board-link", "1.0", "NX-Style mechanism"
MAX_LINE = 1 << 20
BEHIND_S = 0.25                                              # a delay above this is not caught up


class Refused(Exception):
    """A request that is answered with an error."""

    def __init__(self, code, message, **more):
        super().__init__(message)
        self.reply = {"ok": False, "error": {"code": code, "message": message, **more}}


def checked(signal, value):
    """``value`` for an input, limited to its range; raises Refused when it does not fit."""
    name, kind = signal["name"], signal["type"]

    def bad(expected):
        return Refused("bad_value", f"{name} expects {expected}, got {value!r}", signal=name)
    if kind == "bool":
        if not isinstance(value, bool):
            raise bad("true or false")
        return value
    if kind in ("int", "float"):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise bad("a finite number" if kind == "float" else "an integer")
        if kind == "int" and value != int(value):
            raise bad("an integer")
        value = max(signal.get("min", value), min(signal.get("max", value), value))
        return int(value) if kind == "int" else float(value)
    if not isinstance(value, str):
        raise bad("a text")
    if kind == "bytes":
        try:
            base64.b64decode(value, validate=True)
        except ValueError:
            raise bad("base64") from None
    elif signal.get("choices") and value not in signal["choices"]:
        raise bad("one of " + ", ".join(signal["choices"]))
    return value


class Simulation:
    """A machine and its clock. All that a client may do with it; every method can be called from any thread."""

    def __init__(self, machine, speed=1.0, running=True, wiring=None):
        self.machine, self.speed, self.wiring = machine, speed, wiring
        self.description = machine.describe()
        self.step_s, self.parts = machine.step_s, 1
        if wiring is not None:
            # the board's step for both, and as many steps of the machine in it as it needs
            self.step_s = wiring.step_s
            self.parts = max(1, math.ceil(wiring.step_s / machine.step_s - 1e-9))
            shown = [{**s, "direction": "out"} if s["name"] in wiring.taken and s["direction"] == "in" else s
                     for s in self.description["signals"]]
            self.description = {**self.description, "signals": shown + wiring.signals, "step_s": self.step_s,
                                "execution": "software in the loop: the board's firmware and the mechanism, both simulated"}
        taken = wiring.taken if wiring else ()
        self.inputs = {s["name"]: s for s in self.description["signals"] if s["direction"] == "in"}
        self.names = [s["name"] for s in self.description["signals"] if s["direction"] == "out"]
        self.auxiliary = [s["name"] for s in self.description.get("auxiliary", [])]
        self.safe = {n: s["safe"] for n, s in self.inputs.items() if "safe" in s}
        self.driven = {n: 0.0 for n in taken}
        self.watchdog = float(self.description.get("watchdog_s") or 0)
        self.lock = threading.Condition(threading.RLock())
        self.state, self.reason = "running" if running else "paused", ""
        self.power, self.ready, self.fault = False, set(), ""        # ready: the clients that have switched off
        self.writers = set()                                 # the clients that command something
        self.last, self.asking = {}, set()                   # client -> its last answer; who waits for one
        self.steps, self.closing = 0, False
        self._begin()
        self._thread = threading.Thread(target=self._run, name="machine", daemon=True)
        self._thread.start()

    # ---------------------------------------------------------------- state
    def _begin(self):
        self.values = {n: s.get("initial") for n, s in self.inputs.items()}
        self.power, self.ready, self.fault = False, set(), ""
        self.steps_at_reset, self.time = self.steps, 0.0
        if self.wiring:
            self.wiring.begin()
            self.driven = dict.fromkeys(self.driven, 0.0)
        self._look()
        self._anchor()

    def _anchor(self):
        self._from = (time.monotonic(), self.time)
        self._speeds = collections.deque([self._from])

    def _look(self):
        self.outputs = self.machine.outputs(self.fault)
        self.shown = {**self.outputs, **self.driven, **(self.wiring.outputs() if self.wiring else {})}

    def clock(self):
        factor = None
        if self.state == "running" and len(self._speeds) > 1:
            (t0, s0), (t1, s1) = self._speeds[0], self._speeds[-1]
            if t1 - t0 > 0.2:
                factor = round((s1 - s0) / (t1 - t0), 4)
        return {"sim_s": round(self.time, 9), "step_s": self.step_s, "state": self.state, "realtime_factor": factor}

    # ---------------------------------------------------------------- the drives' power
    def _switch(self, client, on):
        """Off and on again has to come from the same client: one that says on all the time must not undo the stop of
        another."""
        if not on:
            self.power = False
            self.ready.add(client)
        elif client in self.ready:
            self.power, self.ready, self.fault = True, set(), ""
        elif not self.power and not self.fault:
            self.fault = "enable was on already: switch it off and on again"

    def _trip(self, reason):
        """The drives off, and every input with a safe value there."""
        if self.power:
            self.fault = reason
        self.power, self.ready = False, set()
        self.values.update(self.safe)

    def leave(self, client):
        with self.lock:
            self.ready.discard(client)
            self.asking.discard(client)
            self.last.pop(client, None)
            if client in self.writers:
                self.writers.discard(client)
                self._trip("the connection to the controller was lost")

    # Without the lock, which a step holds: a simulated board can need seconds for one, and a client that waits for its
    # answer meanwhile is not silent. Each is a single operation on a set or a dictionary.
    def heard(self, client):
        self.asking.add(client)

    def answered(self, client):
        self.last[client] = time.monotonic()
        self.asking.discard(client)

    def _silent(self, client, now):
        return client not in self.asking and now - self.last.get(client, now) > self.watchdog

    def _guard(self):
        now = time.monotonic()
        silent = {c for c in self.writers if self._silent(c, now)} if self.watchdog else ()
        if silent:
            self.writers -= silent
            self._trip(f"the controller was silent for {self.watchdog:g} s")

    # ---------------------------------------------------------------- the clock
    def _advance(self):
        try:
            inputs = {**self.values, **self.driven}
            if self.wiring:
                self.driven.update(self.wiring.begin_step(self.outputs, self.step_s))
                inputs.update(self.driven)
            for _ in range(self.parts):
                self.machine.step(inputs, self.power, self.step_s / self.parts)
            if self.wiring:
                self.wiring.end_step()
            self.steps += 1
            self.time = (self.steps - self.steps_at_reset) * self.step_s
            self._look()
        except (fmi2.FmuError, twin_wiring.WiringError, MachineError) as exc:
            self.state, self.reason = "failed", str(exc)
            self._trip("the simulation failed")
            self.lock.notify_all()
            return False
        self.lock.notify_all()
        return True

    def _run(self):
        while True:
            with self.lock:
                if self.closing:
                    return
                self._guard()
                wait = 0.01
                if self.state == "running":
                    now = time.monotonic()
                    ahead = 0.0
                    if self.speed:
                        started, begin = self._from
                        ahead = self.time - begin - (now - started) * self.speed
                        if ahead < -BEHIND_S:
                            self._from = (now, self.time)
                    if ahead <= 0 and self._advance():
                        self._speeds.append((time.monotonic(), self.time))
                        while self._speeds[-1][0] - self._speeds[0][0] > 2.0:
                            self._speeds.popleft()
                    wait = min(0.01, ahead / self.speed) if ahead > 0 else 0
            time.sleep(wait)                                 # also without a wait: others want the lock

    # ---------------------------------------------------------------- requests
    def exchange(self, client, message):
        given, wanted = message.get("set", {}), message.get("get")
        if not isinstance(given, dict) or not (wanted is None or isinstance(wanted, list)):
            raise Refused("bad_request", "set is an object and get a list of names")
        with self.lock:
            if self.state == "failed":
                raise Refused("simulation_failed", self.reason)
            accepted = {}
            for name, value in given.items():
                if name not in self.inputs:
                    if name in self.names:
                        raise Refused("read_only", f"{name} is an output of the board", signal=name)
                    raise Refused("unknown_signal", f"there is no input {name!r}", signal=name)
                accepted[name] = checked(self.inputs[name], value)
            for name in wanted or ():
                if name not in self.shown and name not in self.auxiliary:
                    raise Refused("unknown_signal", f"there is no output {name!r}", signal=name)
            if accepted:
                self.writers.add(client)
            for name, value in accepted.items():
                self.values[name] = value
                if self.wiring and name.startswith(twin_wiring.PREFIX):
                    self.wiring.operate(name, value)
            if "enable" in accepted:
                self._switch(client, accepted["enable"])
            if message.get("sync") and self.state == "running":
                done = self.steps + 1
                self.lock.wait_for(lambda: self.steps >= done or self.state != "running" or self.closing, 30)
                if self.state == "failed":
                    raise Refused("simulation_failed", self.reason)
            values = {n: self.shown[n] if n in self.shown else self.machine.poses()
                      for n in (self.names if wanted is None else wanted)}
            return {"time": self.clock(), "values": values}

    def control(self, message):
        action = message.get("action")
        with self.lock:
            if action not in ("run", "pause", "reset", "step"):
                raise Refused("bad_request", f"unknown action {action!r}")
            if self.state == "failed" and action != "reset":
                raise Refused("simulation_failed", self.reason)
            if action == "run":
                if self.state != "running":
                    self.state = "running"
                    self._anchor()
            elif action == "pause":
                self.state = "paused"
            elif action == "reset":
                if self.state == "failed":
                    self.state, self.reason = "paused", ""
                try:
                    self.machine.reset()
                    self._begin()
                except (fmi2.FmuError, twin_wiring.WiringError) as exc:
                    self.state, self.reason = "failed", str(exc)
                    raise Refused("simulation_failed", self.reason) from None
            else:
                if self.state != "paused":
                    raise Refused("not_paused", "single steps need a paused simulation")
                duration = message.get("duration_s", self.step_s)
                if isinstance(duration, bool) or not isinstance(duration, (int, float)) or not 0 < duration <= 10:
                    raise Refused("bad_request", "duration_s is a number above 0 and at most 10")
                for _ in range(max(1, round(duration / self.step_s))):
                    if not self._advance():
                        raise Refused("simulation_failed", self.reason)
            return {"time": self.clock()}

    def close(self):
        with self.lock:
            self.closing = True
            self.lock.notify_all()
        self._thread.join(10)
        if self.wiring:
            self.wiring.close()
        self.machine.close()


class Server:
    """Clients of Board Link, a thread for each."""

    def __init__(self, simulation, host="127.0.0.1", port=0, or_free=False):
        self.simulation = simulation
        try:
            self._socket = socket.create_server((host, port))
        except OSError:
            if not or_free:
                raise
            self._socket = socket.create_server((host, 0))
        self.host, self.port = self._socket.getsockname()[:2]
        self._clients, self._lock = set(), threading.Lock()
        self._thread = threading.Thread(target=self._accept, name="server", daemon=True)
        self._thread.start()

    def _accept(self):
        while True:
            try:
                connection, _address = self._socket.accept()
            except OSError:
                return                                       # closed
            connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            with self._lock:
                self._clients.add(connection)
            threading.Thread(target=self._serve, args=(connection,), daemon=True).start()

    def _serve(self, connection):
        greeted = False
        try:
            with connection, connection.makefile("rb") as stream:
                while True:
                    line = stream.readline(MAX_LINE + 1)
                    if not line or len(line) > MAX_LINE:
                        return
                    if line.split(b" ")[0] in (b"GET", b"POST", b"PUT", b"HEAD", b"OPTIONS", b"DELETE", b"PATCH"):
                        return                               # a web page must not send commands
                    if not line.strip():
                        continue
                    self.simulation.heard(connection)
                    try:
                        reply, greeted, stay = self._answer(connection, line, greeted)
                    finally:
                        self.simulation.answered(connection)
                    connection.sendall((json.dumps(reply, ensure_ascii=False) + "\n").encode("utf-8"))
                    if not stay:
                        return
        except OSError:
            pass
        finally:
            self.simulation.leave(connection)
            with self._lock:
                self._clients.discard(connection)

    def _answer(self, connection, line, greeted):
        """(reply, whether hello was said, whether the connection stays open)."""
        message, stay = None, True
        try:
            try:
                message = json.loads(line)
            except ValueError:
                raise Refused("bad_request", "a request is one JSON object per line") from None
            if not isinstance(message, dict):
                raise Refused("bad_request", "a request is one JSON object per line")
            op = message.get("op")
            if op == "hello":
                stay = False
                body = self._hello(message)
                greeted = stay = True
            elif not greeted:
                raise Refused("hello_required", "the first request must be `hello`")
            elif op == "exchange":
                body = self.simulation.exchange(connection, message)
            elif op == "control":
                body = self.simulation.control(message)
            elif op in ("ping", "bye"):
                body, stay = {}, op == "ping"
            else:
                raise Refused("unknown_op", f"unknown operation {op!r}")
            reply = {"ok": True, **body}
        except Refused as refusal:
            reply = refusal.reply
        if isinstance(message, dict) and "id" in message:
            reply = {**reply, "id": message["id"]}
        return reply, greeted, stay

    def _hello(self, message):
        if message.get("protocol") != PROTOCOL:
            raise Refused("bad_request", f"protocol must be {PROTOCOL!r}")
        version = str(message.get("version"))
        if version.split(".")[0] != VERSION.split(".")[0]:
            raise Refused("version_mismatch", f"this server speaks board-link {VERSION}, the client {version}",
                          supported=VERSION)
        with self.simulation.lock:
            return {"protocol": PROTOCOL, "version": VERSION, "server": {"name": NAME, "version": "1"},
                    "description": self.simulation.description, "time": self.simulation.clock()}

    def close(self):
        self._socket.close()
        with self._lock:
            clients = list(self._clients)
        for connection in clients:
            try:
                connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python MACHINE.fmu", description="Runs a mechanism made with FreeCAD NX-Style "
                                     "and offers its signals with Board Link. A virtual twin: no hardware, no real time.")
    parser.add_argument("machine", help=argparse.SUPPRESS)
    parser.add_argument("--host", default="127.0.0.1", help="address; the protocol has no authentication, so do not open "
                        "it to a network")
    parser.add_argument("--port", type=int, default=19110, help="TCP port, 0 for a free one (default %(default)s)")
    parser.add_argument("--or-free", action="store_true", help="take a free port if this one is in use")
    parser.add_argument("--step", type=float, help="step in seconds")
    parser.add_argument("--speed", type=float, default=1.0, help="largest speed relative to real time, 0 for no limit")
    parser.add_argument("--paused", action="store_true", help="wait for the command run")
    parser.add_argument("--wiring", metavar="FILE", help="wires to a simulated board")
    parser.add_argument("--board", metavar="HOST:PORT", help="the server of that board")
    parser.add_argument("--describe", action="store_true", help="print the signals and end")
    parser.add_argument("--exit-with-stdin", action="store_true", help="end when the standard input closes")
    options = parser.parse_args(argv)
    simulation = machine = wiring = None
    try:
        if options.step is not None and not 1e-5 <= options.step <= 1:
            raise MachineError("The step must be between 0.00001 and 1 s.")
        if not options.speed >= 0:
            raise MachineError("The speed cannot be negative.")
        if bool(options.wiring) != bool(options.board):
            raise MachineError("--wiring and --board belong together.")
        machine = Machine(options.machine, options.step)
        if options.wiring:
            host, _colon, port = options.board.rpartition(":")
            if not port.isdecimal():
                raise MachineError("--board needs HOST:PORT.")
            client = twin_wiring.LinkClient(host or "127.0.0.1", int(port))
            wiring = twin_wiring.Wiring(twin_wiring.read(options.wiring), machine.signals, client)
        if options.describe:
            simulation = Simulation(machine, running=False, wiring=wiring)
            print(json.dumps(simulation.description, indent=2, ensure_ascii=False))
            simulation.close()
            return 0
        simulation = Simulation(machine, options.speed, not options.paused, wiring)
        server = Server(simulation, options.host, options.port, options.or_free)
    except (MachineError, fmi2.FmuError, twin_wiring.WiringError, OSError) as exc:
        print(exc, file=sys.stderr)
        if simulation is not None:
            simulation.close()
        elif machine is not None:
            machine.close()
        return 2
    print(json.dumps({"event": "ready", "protocol": PROTOCOL, "version": VERSION, "host": server.host,
                      "port": server.port, "uart_port": None, "http_port": None, "pid": os.getpid()}), flush=True)
    try:
        if options.exit_with_stdin:
            while sys.stdin.buffer.read(4096):
                pass
        else:
            while True:
                time.sleep(3600)
    except KeyboardInterrupt:
        pass
    server.close()
    simulation.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
