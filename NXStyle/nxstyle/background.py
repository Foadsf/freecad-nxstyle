# SPDX-License-Identifier: LGPL-2.1-or-later
"""Work that takes longer than a click, done outside FreeCAD's own thread: a small window with its progress
and a Cancel button, while the model stays usable.

The work must not touch the document or Qt: FreeCAD allows neither from another thread. Read what it needs
before, use the result in ``done``."""

import threading
import time
import traceback

import FreeCAD as App
import FreeCADGui as Gui

from .qt import QtCore, QtWidgets

running = []                            # the tasks at work now
_quit = []


class Stopped(RuntimeError):
    """Raised by the work when it notices that it was cancelled."""


class Task(QtCore.QObject):
    """``work(cancelled, progress)`` runs in a thread; ``cancelled()`` tells it to stop and ``progress(fraction or
    None, text)`` what to show. Back in FreeCAD's thread, ``done(result)`` or ``failed(message)`` follows; after a
    cancel only ``stopped()`` does."""

    def __init__(self, title, work, done, failed=None, stopped=None, quiet=()):
        super().__init__(Gui.getMainWindow())
        self.title, self.work, self.done = title, work, done
        self.failed, self.stopped, self.quiet = failed or self._report, stopped or (lambda: None), quiet
        self.cancel = threading.Event()
        self.state, self.result, self.error, self.trace = (None, "Starting"), None, None, ""
        self.started = time.monotonic()
        self.dialog = dlg = QtWidgets.QDialog(Gui.getMainWindow())
        dlg.setObjectName("NXBackgroundTask")
        dlg.setWindowTitle(title)
        dlg.setMinimumWidth(380)
        lay = QtWidgets.QVBoxLayout(dlg)
        self.text = QtWidgets.QLabel("Starting")
        self.text.setObjectName("taskText")
        self.bar = QtWidgets.QProgressBar()
        self.bar.setObjectName("taskProgress")
        self.bar.setRange(0, 0)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Cancel)
        buttons.setObjectName("taskButtons")
        for w in (self.text, self.bar, buttons):
            lay.addWidget(w)
        buttons.rejected.connect(dlg.reject)
        dlg.rejected.connect(self.stop)
        self.thread_ = threading.Thread(target=self._run, name=title, daemon=True)
        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self._look)

    def start(self):
        if not _quit:                                        # FreeCAD closing must not leave a compiler running
            app = QtWidgets.QApplication.instance()
            app.aboutToQuit.connect(stop_all)
            _quit.append(app)
        running.append(self)
        self.thread_.start()
        self.timer.start(100)
        self.dialog.show()
        return self

    def stop(self):
        self.cancel.set()
        self.text.setText("Stopping")

    def _run(self):
        def progress(fraction, text=""):
            self.state = (fraction, text)
        try:
            self.result = self.work(self.cancel.is_set, progress)
        except Exception as e:                               # shown in FreeCAD's thread
            self.error, self.trace = e, traceback.format_exc()

    def _look(self):
        if self.thread_.is_alive():
            if not self.cancel.is_set():
                fraction, text = self.state
                seconds = int(time.monotonic() - self.started)
                self.text.setText(f"{text} ({seconds} s)")
                self.bar.setRange(0, 0 if fraction is None else 100)
                if fraction is not None:
                    self.bar.setValue(int(100 * fraction))
            return
        self.timer.stop()
        running.remove(self)
        self.dialog.rejected.disconnect(self.stop)
        self.dialog.close()
        self.dialog.deleteLater()
        if self.cancel.is_set():
            App.Console.PrintMessage(f"{self.title}: cancelled\n")
            self.stopped()
        elif self.error is not None:
            if not isinstance(self.error, self.quiet):       # not one of the expected refusals: keep where it was
                App.Console.PrintLog(self.trace)
            self.failed(str(self.error) or type(self.error).__name__)
        else:
            self.done(self.result)
        Gui.Command.update()                                 # the buttons that waited for it, without a pause
        self.deleteLater()

    def _report(self, message):
        from .commands import show_information
        show_information(f"{self.title}\n\n{message}")


def busy():
    return bool(running)


def stop_all():
    for task in list(running):
        task.cancel.set()
    for task in list(running):
        task.thread_.join(20)
