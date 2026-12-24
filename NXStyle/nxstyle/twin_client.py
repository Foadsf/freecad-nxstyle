# SPDX-License-Identifier: LGPL-2.1-or-later
"""The server of a machine file as a child process, and a client that never waits (no FreeCAD, no Qt)."""

import json
import os
import queue
import subprocess
import threading
import time

from . import jmodelica, twin_wiring
from .motion_core import MotionError

PORT = 19110                                                 # where a machine is found when nobody says otherwise
START_S = 60


class Process:
    """The server of a machine file, started here and stopped here."""

    def __init__(self, path, port=PORT, *options):
        env = {k: v for k, v in os.environ.items() if k not in ("PYTHONHOME", "PYTHONPATH")}
        quiet = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
        command = [jmodelica.python(), "-I", str(path), "--port", str(port), "--or-free", "--exit-with-stdin", *options]
        with jmodelica._own_dlls():
            self.process = subprocess.Popen(command, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                            stderr=subprocess.PIPE, **quiet)
        self.lines, self.errors = queue.Queue(), []
        threading.Thread(target=lambda: [self.lines.put(x) for x in self.process.stdout] + [self.lines.put(b"")],
                         daemon=True).start()
        threading.Thread(target=lambda: self.errors.extend(self.process.stderr), daemon=True).start()
        self.ready = None

    def wait(self, cancelled=lambda: False):
        """The server's first line; raises a MotionError with its reason when it does not start."""
        end = time.monotonic() + START_S
        while time.monotonic() < end and not cancelled():
            try:
                line = self.lines.get(timeout=0.1)
            except queue.Empty:
                continue
            if not line:
                self.process.wait(10)
                raise MotionError("The machine does not start: " + b"".join(self.errors).decode("utf-8", "replace").strip())
            self.ready = json.loads(line)
            return self.ready
        self.stop()
        raise MotionError("The machine did not start in time.")

    def stop(self):
        try:
            self.process.stdin.close()
            self.process.wait(5)
        except (OSError, subprocess.TimeoutExpired):
            self.process.kill()


class Link:
    """A client of the server that never waits: ``ask`` sends, ``look`` returns the replies that have come."""

    def __init__(self, host, port):
        client = twin_wiring.LinkClient(host, port, 5, "FreeCAD NX-Style")
        self.port = port
        self.description, self._client = client.description, client
        self._socket, self._data = client._socket, b""
        self._socket.setblocking(False)
        self.waiting = 0

    def ask(self, message):
        self._socket.setblocking(True)                       # a line of a few hundred bytes: there is always room for it
        try:
            self._client.send(message)
        finally:
            self._socket.setblocking(False)
        self.waiting += 1

    def look(self):
        while True:
            try:
                data = self._socket.recv(1 << 16)
            except (BlockingIOError, InterruptedError):
                break
            except OSError as e:
                raise twin_wiring.WiringError(f"The connection is lost: {e}") from None
            if not data:
                raise twin_wiring.WiringError("The machine has ended.")
            self._data += data
        *lines, self._data = self._data.split(b"\n")
        self.waiting -= len(lines)
        return [json.loads(line) for line in lines]

    def close(self):
        self._client.close()
