/* SPDX-License-Identifier: LGPL-2.1-or-later
 *
 * Native macOS Mach-O launcher for NX-Style.app.
 * Cross-compiled with `zig cc -target <arch>-macos.<minos>` on Linux/Windows without
 * Xcode or the Apple SDK, linking only /usr/lib/libSystem.B.dylib.
 *
 * Mirrors packaging/macos/NX-Style:
 *   - resolves Contents/ from its own executable path
 *   - strips LaunchServices -psn_* arguments
 *   - execs FreeCAD's bundled Python on launch_nx.py with --freecad and --wait
 */

#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

extern int _NSGetExecutablePath(char *buf, uint32_t *bufsize);

static int join_path(char *out, size_t cap, const char *base, const char *suffix) {
    int n = snprintf(out, cap, "%s%s", base, suffix);
    return (n > 0 && (size_t)n < cap) ? 0 : -1;
}

int main(int argc, char **argv) {
    char raw_exe[PATH_MAX];
    uint32_t raw_size = (uint32_t)sizeof(raw_exe);
    if (_NSGetExecutablePath(raw_exe, &raw_size) != 0) {
        fprintf(stderr, "NX-Style: _NSGetExecutablePath failed\n");
        return 1;
    }

    char resolved[PATH_MAX];
    if (!realpath(raw_exe, resolved)) {
        fprintf(stderr, "NX-Style: realpath failed for %s\n", raw_exe);
        return 1;
    }

    /* resolved = <bundle>/Contents/MacOS/NX-Style -> strip /MacOS/NX-Style */
    char *slash = strrchr(resolved, '/');
    if (!slash) {
        fprintf(stderr, "NX-Style: unexpected executable path\n");
        return 1;
    }
    *slash = '\0';
    slash = strrchr(resolved, '/');
    if (!slash) {
        fprintf(stderr, "NX-Style: unexpected bundle layout\n");
        return 1;
    }
    *slash = '\0';

    char py_bin[PATH_MAX];
    char launch_py[PATH_MAX];
    char fc_bin[PATH_MAX];
    if (join_path(py_bin, sizeof(py_bin), resolved, "/Resources/FreeCAD.app/Contents/Resources/bin/python") != 0 ||
        join_path(launch_py, sizeof(launch_py), resolved, "/Resources/nxstyle/launch_nx.py") != 0 ||
        join_path(fc_bin, sizeof(fc_bin), resolved, "/Resources/FreeCAD.app/Contents/MacOS/FreeCAD") != 0) {
        fprintf(stderr, "NX-Style: bundle path exceeds PATH_MAX\n");
        return 1;
    }

    /* argv: python -E -s launch_nx.py --freecad <fc_bin> --wait [filtered args...] NULL */
    char **child = (char **)calloc((size_t)argc + 8, sizeof(char *));
    if (!child) {
        fprintf(stderr, "NX-Style: out of memory\n");
        return 1;
    }

    size_t n = 0;
    child[n++] = py_bin;
    child[n++] = (char *)"-E";
    child[n++] = (char *)"-s";
    child[n++] = launch_py;
    child[n++] = (char *)"--freecad";
    child[n++] = fc_bin;
    child[n++] = (char *)"--wait";

    for (int i = 1; i < argc; ++i) {
        if (strncmp(argv[i], "-psn_", 5) == 0) {
            continue;
        }
        child[n++] = argv[i];
    }
    child[n] = NULL;

    execv(py_bin, child);
    perror("NX-Style: execv failed");
    free(child);
    return 127;
}
