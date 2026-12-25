# SPDX-License-Identifier: LGPL-2.1-or-later
"""The pinned-submodule tests: skipped where vendor/ is not checked out, a failure where it is
expected. CI checks the submodules out and sets NXSTYLE_REQUIRE_VENDOR=1 (mirroring
NXSTYLE_REQUIRE_QT), so a green CI run says the submodules still match what NXStyle calls."""

import os


def require_vendor(test, path, what):
    """Skip test when the vendored path is absent -- unless NXSTYLE_REQUIRE_VENDOR=1, then fail."""
    if path.exists():
        return
    message = f"vendor/{what} not checked out (git submodule update --init)"
    if os.environ.get("NXSTYLE_REQUIRE_VENDOR") == "1":
        test.fail(message + " [NXSTYLE_REQUIRE_VENDOR=1]")   # raises
        return
    test.skipTest(message)                                   # raises
