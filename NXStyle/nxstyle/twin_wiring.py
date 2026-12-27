# SPDX-License-Identifier: LGPL-2.1-or-later
"""The wires between a mechanism and a simulated controller board (standard library only).

The board is any server that speaks Board Link and can be stepped, such as PyVSM with the real firmware. A wiring file
says which of its outputs drive the motors and which sensors it reads:

    {"format": "mechanism-wiring/1", "mechanism": "axis.fmu", "board": "plant.json",
     "wires": [{"from": "board.forward", "to": "Motor.voltage", "scale": 24},
               {"from": "board.reverse", "to": "Motor.voltage", "scale": -24},
               {"from": "Pot.voltage", "to": "board.position"}]}

The names of the board's signals begin with ``board.``. The target gets the sum of ``value * scale + offset`` of all
wires to it; true counts as 1, and a target of type bool is true above 0.5. ``mechanism``, ``board`` and ``firmware``
tell the program that starts both where the files are; they are not used here."""

from __future__ import annotations

import json
import socket

FORMAT = "mechanism-wiring/1"
PREFIX = "board."


class WiringError(RuntimeError):
    """Wires that do not fit, or a board that does not answer."""


class LinkClient:
    """A client of Board Link: one request, one reply."""

    def __init__(self, host, port, timeout=30.0, name="NX-Style"):
        try:
            self._socket = socket.create_connection((host, port), timeout)
        except OSError as exc:
            raise WiringError(f"Nothing answers at {host}:{port}: {exc}") from None
        self._socket.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self._stream = self._socket.makefile("rb")
        try:
            self.hello = self.request({"op": "hello", "protocol": "board-link", "version": "1.0", "client": name})
        except BaseException:
            self.close()
            raise
        self.description = self.hello["description"]

    def send(self, message):
        try:
            self._socket.sendall((json.dumps(message) + "\n").encode("utf-8"))
        except OSError as exc:
            raise WiringError(f"The connection is lost: {exc}") from None

    def receive(self):
        try:
            line = self._stream.readline()
            reply = json.loads(line) if line else None
        except (OSError, ValueError) as exc:
            raise WiringError(f"The connection is lost: {exc}") from None
        if reply is None:
            raise WiringError("The other side has closed the connection.")
        if not reply.get("ok"):
            raise WiringError((reply.get("error") or {}).get("message") or "The request was refused.")
        return reply

    def request(self, message):
        self.send(message)
        return self.receive()

    def close(self):
        for thing in (self._stream, self._socket):
            try:
                thing.close()
            except OSError:
                pass


def read(path):
    """The wires of a wiring file."""
    try:
        with open(path, encoding="utf-8-sig") as stream:
            data = json.load(stream)
    except (OSError, ValueError) as exc:
        raise WiringError(f"{path} is not a readable wiring file: {exc}") from None
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise WiringError(f"{path} is not a wiring file with the format {FORMAT}.")
    wires = data.get("wires")
    if not isinstance(wires, list) or not wires:
        raise WiringError(f"{path} has no wires.")
    return wires


class Wiring:
    """The wires between the signals of a machine and those of a connected board."""

    def __init__(self, wires, machine_signals, client):
        self.client = client
        board = client.description["signals"]
        capable = client.description.get("capabilities", [])
        if "control" not in capable:
            raise WiringError("The board cannot be stepped, so it cannot share its clock with the mechanism.")
        self.step_s = float(client.description["step_s"])
        self._to_machine, self._to_board, wired = {}, {}, set()
        for wire in wires:
            source = self._end(wire, "from", "out", machine_signals, board)
            target = self._end(wire, "to", "in", machine_signals, board)
            if source[0] == target[0]:
                raise WiringError(f"The wire from {wire['from']} to {wire['to']} does not connect the board with the "
                                  "mechanism.")
            units = source[1].get("unit", ""), target[1].get("unit", "")
            if units[0] and units[1] and units[0] != units[1] and "scale" not in wire:
                raise WiringError(f"{wire['from']} is in {units[0]} and {wire['to']} in {units[1]}. Give the wire a scale.")
            try:
                scale, offset = float(wire.get("scale", 1.0)), float(wire.get("offset", 0.0))
            except (TypeError, ValueError):
                raise WiringError(f"The wire from {wire['from']} to {wire['to']}: scale and offset are numbers.") from None
            table = self._to_machine if source[0] == "board" else self._to_board
            table.setdefault(target[1]["name"], (target[1], []))[1].append((source[1]["name"], scale, offset))
            wired.add((target[0], target[1]["name"]))
        self.taken = {name for side, name in wired if side == "machine"}
        # what a panel may still operate, and all that the board shows. A stream of bytes goes to its reader directly
        self.signals = [{**s, "name": PREFIX + s["name"]} for s in board if s["type"] != "bytes"
                        and (s["direction"] == "out" or ("board", s["name"]) not in wired)]
        self._get = [s["name"] for s in board if s["direction"] == "out" and s["type"] != "bytes"]
        self._set, self._values = {}, {}

    @staticmethod
    def _end(wire, key, direction, machine, board):
        name = wire.get(key) if isinstance(wire, dict) else None
        if not isinstance(name, str):
            raise WiringError(f"A wire needs the names from and to: {wire}")
        side, signals = ("board", board) if name.startswith(PREFIX) else ("machine", machine)
        plain = name[len(PREFIX):] if side == "board" else name
        for s in signals:
            if s["name"] == plain and s["direction"] == direction:
                if s["type"] not in ("bool", "int", "float"):
                    raise WiringError(f"{name} is a {s['type']}, which no wire can carry.")
                if s.get("bind", {}).get("enable"):
                    raise WiringError("The drives' power is switched on the panel, not by the board: remove the wire to "
                                      f"{name}.")
                return side, s
        have = ", ".join(s["name"] for s in signals if s["direction"] == direction)
        raise WiringError(f"{'The board' if side == 'board' else 'The mechanism'} has no "
                          f"{'output' if direction == 'out' else 'input'} {plain}. It has: {have or 'none'}.")

    @staticmethod
    def _carry(table, values):
        out = {}
        for name, (signal, sources) in table.items():
            total = sum(float(values[source]) * scale + offset for source, scale, offset in sources)
            if signal["type"] == "bool":
                out[name] = total > 0.5
            else:
                total = max(signal.get("min", total), min(signal.get("max", total), total))
                out[name] = round(total) if signal["type"] == "int" else total
        return out

    def begin(self, reset=True):
        """Stop the board's own clock, and its time at 0."""
        self.client.request({"op": "control", "action": "pause"})
        if reset:
            self.client.request({"op": "control", "action": "reset"})
        self._values = self.client.request({"op": "exchange", "get": self._get})["values"]

    def operate(self, name, value):
        """A panel's value for an input of the board (its name with the prefix)."""
        self._set[name[len(PREFIX):]] = value

    def begin_step(self, sensors, size):
        """Both sides see what the other had at the end of the step before. The board starts its step; the values for
        the mechanism's inputs are returned."""
        given = self._carry(self._to_machine, self._values)
        self.client.request({"op": "exchange", "set": {**self._set, **self._carry(self._to_board, sensors)}, "get": []})
        self._set = {}
        self.client.send({"op": "control", "action": "step", "duration_s": size})
        return given

    def end_step(self):
        self.client.receive()
        self._values = self.client.request({"op": "exchange", "get": self._get})["values"]

    def outputs(self):
        return {PREFIX + name: value for name, value in self._values.items()}

    def close(self):
        self.client.close()
