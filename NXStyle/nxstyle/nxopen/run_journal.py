# SPDX-License-Identifier: LGPL-2.1-or-later
"""launch_nx.py --journal: play one journal in freecadcmd, as NX's run_journal does (no window).

The launcher names the journal and its arguments in the environment, because freecadcmd takes every argument for
itself. The exit code is 0 when the journal ran to its end, 1 when it stopped, 2 when there is none.
"""

import json
import os
import sys


def main():
    path = os.environ.get("NXSTYLE_JOURNAL", "")
    if not os.path.isfile(path):
        print(f"no such journal: {path}", file=sys.stderr, flush=True)
        return 2
    from nxstyle.nxopen import play
    result = play.play(path, json.loads(os.environ.get("NXSTYLE_JOURNAL_ARGS", "[]")))
    print("\n".join(result.text()), file=sys.stdout if result.ok else sys.stderr, flush=True)
    return 0 if result.ok else 1


if __name__ in ("__main__", "run_journal") or os.environ.get("NXSTYLE_JOURNAL"):
    _code = main()
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(_code)                 # freecadcmd would go on to its own prompt, and exits with 0 whatever happened