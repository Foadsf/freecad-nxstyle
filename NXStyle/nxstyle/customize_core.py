# SPDX-License-Identifier: LGPL-2.1-or-later
"""Quick Access, ribbon, shortcut and role customisation: the pure model.

No Qt and no FreeCAD here, so the unit tests can check it; ``customize_ui.py`` is the dialog and
``shell.py`` applies the result. Everything the user changes in the Customise dialog is kept in
``nxstyle.shell.json`` in the profile's config folder (``ShellStore``), written as soon as it
changes. The shipped ribbon JSON stays the default: customisation is a set of differences
(hidden tabs/groups/commands, orders) applied over it, so a command a later NXStyle adds to a
ribbon still appears (at the end of its group) instead of being frozen out by an old snapshot.

A *role* (NX: Roles) is a named layout: the application it opens, the tab it fronts, the tabs it
hides, the navigator it shows and optionally its own Quick Access list. Roles ship for Modeling,
Assembly, Drafting and PMI focus; the user's own roles sit beside them and export/import as one
JSON file (``export_role`` / ``import_role``).
"""

import copy
import json
import os
import re

# ---------------------------------------------------------------- Quick Access
DEFAULT_QAT = ["Std_New", "Std_Open", "Std_Save", "Std_Undo", "Std_Redo", "Std_Cut", "Std_Copy",
               "Std_Paste", "NXStyle_RepeatCommand"]


def qat_add(qat, command):
    """The QAT with command appended; already there (or empty) changes nothing. New list."""
    qat = list(qat)
    if command and command not in qat:
        qat.append(command)
    return qat


def qat_remove(qat, command):
    return [c for c in qat if c != command]


def qat_move(qat, command, delta):
    """Move command one place (delta -1/+1); at an end, or absent, the list is unchanged."""
    qat = list(qat)
    if command not in qat:
        return qat
    i = qat.index(command)
    j = min(len(qat) - 1, max(0, i + delta))
    qat.insert(j, qat.pop(i))
    return qat


def _clean_commands(value, default):
    if not isinstance(value, list):
        return list(default)
    out = []
    for c in value:
        if isinstance(c, str) and c and c not in out:
            out.append(c)
    return out


# ---------------------------------------------------------------- ribbon customisation
# A customisation for one application:
#   {"hidden_tabs": [name], "tab_order": [name],
#    "hidden_groups": ["Tab/Group"], "group_order": {tab: [group]},
#    "hidden_commands": [item key], "command_order": {"Tab/Group": [item key]}}
# An item key names a ribbon item inside its group: the command spec as written in the JSON
# (a candidate list joins with "|"), or "dropdown:<label>" for a More gallery / drop-down.


def item_key(item):
    if not isinstance(item, dict):
        return ""
    if "dropdown" in item:
        return "dropdown:" + str(item["dropdown"])
    cmd = item.get("cmd")
    if isinstance(cmd, list):
        return "|".join(str(c) for c in cmd)
    return str(cmd or "")


def _ordered(names, order):
    """names in the order `order` lists them; names the order does not mention keep their
    relative place after the mentioned ones (so new defaults appear, at the end)."""
    rank = {n: i for i, n in enumerate(order or [])}
    return sorted(names, key=lambda n: (rank.get(n, len(rank)), names.index(n)))


def apply_ribbon_customisation(tabs, custom):
    """tabs: [{"name", "groups": [{"name", "items"}...], ...}] (expanded JSON specs).
    Returns a new list with hidden tabs/groups/commands removed and orders applied.
    The Application tab can be reordered but never hidden: without it an application is a
    dead end with no ribbon way back. A tab left with no groups is dropped, unless it is
    Application (filled in by code, its groups are not in the spec)."""
    custom = custom or {}
    hidden_tabs = set(custom.get("hidden_tabs") or []) - {"Application"}
    hidden_groups = set(custom.get("hidden_groups") or [])
    hidden_commands = set(custom.get("hidden_commands") or [])
    group_order = custom.get("group_order") or {}
    command_order = custom.get("command_order") or {}
    out = []
    for tab in tabs:
        name = tab.get("name", "")
        if name in hidden_tabs:
            continue
        groups = []
        for group in tab.get("groups") or []:
            gname = group.get("name", "")
            if f"{name}/{gname}" in hidden_groups:
                continue
            items = [i for i in group.get("items") or [] if item_key(i) not in hidden_commands]
            keys = [item_key(i) for i in items]
            order = command_order.get(f"{name}/{gname}")
            if order:
                items = [items[keys.index(k)] for k in _ordered(keys, order)]
            if items:
                groups.append({**group, "items": items})
        if group_order.get(name):
            names = [g["name"] for g in groups]
            groups = [groups[names.index(n)] for n in _ordered(names, group_order[name])]
        if groups or name == "Application":
            out.append({**tab, "groups": groups})
    if custom.get("tab_order"):
        names = [t["name"] for t in out]
        out = [out[names.index(n)] for n in _ordered(names, custom["tab_order"])]
    return out


def clean_ribbon_customisation(value):
    """A customisation dict with only well-typed entries; anything else reads as no customisation,
    so a hand-edited or newer file cannot break the ribbon build."""
    if not isinstance(value, dict):
        return {}
    out = {}
    for key in ("hidden_tabs", "tab_order", "hidden_groups", "hidden_commands"):
        if isinstance(value.get(key), list):
            out[key] = [v for v in value[key] if isinstance(v, str)]
    for key in ("group_order", "command_order"):
        if isinstance(value.get(key), dict):
            out[key] = {k: [v for v in vals if isinstance(v, str)]
                        for k, vals in value[key].items() if isinstance(vals, list)}
    return out


# ---------------------------------------------------------------- shortcuts
# Overrides key on the NX entry name (shortcuts.TABLE): {"Extrude": "Ctrl+Shift+X"}. An empty
# string unbinds the entry. Conflicts are judged within a context: a sketch key and a document
# key may share a sequence (NX does this), a global key conflicts with everything.
_MODIFIERS = ("Ctrl", "Alt", "Shift", "Meta")
_MOD_ALIASES = {"control": "Ctrl", "ctrl": "Ctrl", "alt": "Alt", "option": "Alt",
                "shift": "Shift", "meta": "Meta", "cmd": "Meta", "command": "Meta", "super": "Meta"}
_KEY_RE = re.compile(r"^[A-Za-z0-9!@#$%^&*()\-_=+\[\]{};:'\",.<>/?`~\\|]+$")


def normalize_key(seq):
    """'shift+ctrl+x' -> 'Ctrl+Shift+X'; '' stays ''; None when the sequence is not one key chord
    NXStyle can bind (multi-chord sequences are not offered: FreeCAD's own chords starting with a
    bound key are the conflict the shortcut pass already has to clear)."""
    if not isinstance(seq, str):
        return None
    seq = seq.strip()
    if not seq:
        return ""
    if "," in seq:
        return None
    parts = [p.strip() for p in seq.split("+") if p.strip()]
    if not parts:
        return None
    mods, key = [], parts[-1]
    for part in parts[:-1]:
        mod = _MOD_ALIASES.get(part.lower())
        if mod is None:
            return None
        if mod not in mods:
            mods.append(mod)
    if key.lower() in _MOD_ALIASES or not _KEY_RE.match(key):
        return None
    if len(key) == 1:
        key = key.upper()
    else:                                   # F4, Home, Return, Space...: Qt's spelling, title case
        key = key[0].upper() + key[1:]
        if re.fullmatch(r"[Ff]\d{1,2}", key):
            key = key.upper()
    return "+".join([m for m in _MODIFIERS if m in mods] + [key])


def effective_keys(entries, overrides):
    """entries: [(name, default key, context)]; overrides: {name: key}.
    Returns {name: key} with overrides applied and normalised (an unbind is "")."""
    out = {}
    for name, default, _context in entries:
        if name in (overrides or {}):
            key = normalize_key(overrides[name])
            out[name] = key if key is not None else normalize_key(default) or ""
        else:
            out[name] = normalize_key(default) or ""
    return out


def key_conflicts(entries, overrides):
    """[(key, [entry names])] for sequences two entries would share in overlapping contexts.
    Unbound entries never conflict."""
    keys = effective_keys(entries, overrides)
    contexts = {name: context for name, _d, context in entries}
    by_key = {}
    for name, key in keys.items():
        if key:
            by_key.setdefault(key, []).append(name)
    out = []
    for key, names in sorted(by_key.items()):
        if len(names) < 2:
            continue
        clash = [n for n in names
                 if any(m != n and (contexts[n] == contexts[m] or "global" in (contexts[n], contexts[m]))
                        for m in names)]
        if len(clash) > 1:
            out.append((key, clash))
    return out


def clean_shortcut_overrides(value, known_names=None):
    if not isinstance(value, dict):
        return {}
    out = {}
    for name, key in value.items():
        if known_names is not None and name not in known_names:
            continue
        norm = normalize_key(key)
        if norm is not None:
            out[name] = norm
    return out


# ---------------------------------------------------------------- roles
# navigator: which Resource Bar panel the role fronts ("part", "assembly", "history", "none").
DEFAULT_ROLES = {
    "Modeling": {"application": "modeling", "first_tab": "Home", "hidden_tabs": [],
                 "navigator": "part", "qat": None},
    "Assembly": {"application": "assemblies", "first_tab": "Assemblies",
                 "hidden_tabs": ["Curve", "Surface", "Render"], "navigator": "assembly", "qat": None},
    "Drafting": {"application": "drafting", "first_tab": "Home", "hidden_tabs": [],
                 "navigator": "part", "qat": None},
    "PMI": {"application": "modeling", "first_tab": "PMI",
            "hidden_tabs": ["Curve", "Surface", "Render"], "navigator": "part", "qat": None},
    "Essentials": {"application": "modeling", "first_tab": "Home",
                   "hidden_tabs": ["Assemblies", "Curve", "Surface", "Analysis", "Render", "PLM"],
                   "navigator": "part",
                   "qat": ["Std_New", "Std_Open", "Std_Save", "Std_Undo", "Std_Redo",
                           "NXStyle_RepeatCommand"]},
}
ROLE_KIND = "nxstyle-role"
ROLE_VERSION = 1


def clean_role(value):
    """A role dict with only well-typed fields, or None when it names no application."""
    if not isinstance(value, dict) or not isinstance(value.get("application"), str) \
            or not value["application"]:
        return None
    navigator = value.get("navigator")
    return {
        "application": value["application"],
        "first_tab": value["first_tab"] if isinstance(value.get("first_tab"), str) else "",
        "hidden_tabs": [t for t in value.get("hidden_tabs") or [] if isinstance(t, str)
                        and t != "Application"],
        "navigator": navigator if navigator in ("part", "assembly", "history", "none") else "part",
        "qat": _clean_commands(value["qat"], []) if isinstance(value.get("qat"), list) else None,
    }


def export_role(name, role):
    """The role file's text: one role, self-describing, so import can refuse anything else."""
    cleaned = clean_role(role)
    if cleaned is None:
        raise ValueError("not a role")
    return json.dumps({"kind": ROLE_KIND, "version": ROLE_VERSION, "name": str(name),
                       "role": cleaned}, indent=2) + "\n"


def import_role(text):
    """(name, role) from a role file's text; ValueError naming the problem otherwise."""
    try:
        data = json.loads(text)
    except ValueError as e:
        raise ValueError(f"not a role file: {e}") from None
    if not isinstance(data, dict) or data.get("kind") != ROLE_KIND:
        raise ValueError("not a role file: missing nxstyle-role marker")
    if data.get("version") != ROLE_VERSION:
        raise ValueError(f"role file version {data.get('version')!r} is not supported "
                         f"(this NXStyle reads version {ROLE_VERSION})")
    name = data.get("name")
    role = clean_role(data.get("role"))
    if not isinstance(name, str) or not name.strip() or role is None:
        raise ValueError("not a role file: no role name or application")
    return name.strip(), role


# ---------------------------------------------------------------- the store
class ShellStore:
    """The user's shell customisation, kept in the profile's config folder
    (``nxstyle.shell.json``): QAT, per-application ribbon differences, shortcut overrides,
    user roles, the active role and the theme mode. Written as soon as it changes."""

    FILE = "nxstyle.shell.json"
    VERSION = 1

    def __init__(self, folder):
        self.path = os.path.join(folder, self.FILE) if folder else ""
        self.data = {"version": self.VERSION, "qat": None, "ribbon": {}, "shortcuts": {},
                     "roles": {}, "active_role": "", "theme_mode": ""}
        self.error = ""
        if self.path and os.path.isfile(self.path):
            try:
                with open(self.path, encoding="utf-8") as f:
                    loaded = json.load(f)
                if not isinstance(loaded, dict):
                    raise ValueError("not a shell customisation")
                if isinstance(loaded.get("qat"), list):
                    self.data["qat"] = _clean_commands(loaded["qat"], DEFAULT_QAT)
                if isinstance(loaded.get("ribbon"), dict):
                    self.data["ribbon"] = {app: clean_ribbon_customisation(c)
                                            for app, c in loaded["ribbon"].items()}
                self.data["shortcuts"] = clean_shortcut_overrides(loaded.get("shortcuts"))
                if isinstance(loaded.get("roles"), dict):
                    self.data["roles"] = {name: role for name, role in
                                          ((n, clean_role(r)) for n, r in loaded["roles"].items())
                                          if role is not None}
                if isinstance(loaded.get("active_role"), str):
                    self.data["active_role"] = loaded["active_role"]
                if loaded.get("theme_mode") in ("light", "dark", "system"):
                    self.data["theme_mode"] = loaded["theme_mode"]
            except (OSError, ValueError) as e:
                self.error = f"ignoring unreadable {self.path}: {e}"

    # QAT: None means "the shipped default", so a later default still reaches the user
    @property
    def qat(self):
        return list(self.data["qat"]) if self.data["qat"] is not None else list(DEFAULT_QAT)

    def set_qat(self, commands):
        commands = _clean_commands(commands, DEFAULT_QAT)
        self.data["qat"] = None if commands == DEFAULT_QAT else commands
        self.save()

    # An active role with its own list shows that list: editing the toolbar edits the role.
    def _qat_role(self):
        role = self.role(self.active_role) if self.active_role else None
        return role if role and role.get("qat") is not None else None

    @property
    def effective_qat(self):
        """The commands the Quick Access Toolbar shows."""
        role = self._qat_role()
        return list(role["qat"]) if role else self.qat

    def set_effective_qat(self, commands):
        role = self._qat_role()
        if role is None:
            self.set_qat(commands)
        else:
            self._set_role_qat(dict(role, qat=_clean_commands(commands, [])))

    def reset_effective_qat(self):
        """Back to the shipped list: the role's if it shipped with one, else the default."""
        role = self._qat_role()
        if role is None:
            self.reset("qat")
            return
        shipped = DEFAULT_ROLES.get(self.active_role) or {}
        self._set_role_qat(dict(role, qat=copy.deepcopy(shipped.get("qat"))))
        if shipped.get("qat") is None:
            self.reset("qat")

    def _set_role_qat(self, role):
        if role == DEFAULT_ROLES.get(self.active_role):
            self.data["roles"].pop(self.active_role, None)     # the shipped role again
            self.save()
        else:
            self.save_role(self.active_role, role)

    def ribbon_customisation(self, app):
        return copy.deepcopy(self.data["ribbon"].get(app) or {})

    def set_ribbon_customisation(self, app, custom):
        custom = clean_ribbon_customisation(custom)
        if custom:
            self.data["ribbon"][app] = custom
        else:
            self.data["ribbon"].pop(app, None)
        self.save()

    @property
    def shortcut_overrides(self):
        return dict(self.data["shortcuts"])

    def set_shortcut_overrides(self, overrides):
        self.data["shortcuts"] = clean_shortcut_overrides(overrides)
        self.save()

    def roles(self):
        """All roles by name: shipped defaults with the user's same-named role winning."""
        out = {name: copy.deepcopy(role) for name, role in DEFAULT_ROLES.items()}
        out.update(copy.deepcopy(self.data["roles"]))
        return out

    def role(self, name):
        return self.roles().get(name)

    def save_role(self, name, role):
        cleaned = clean_role(role)
        if cleaned is None or not str(name).strip():
            raise ValueError("a role needs a name and an application")
        self.data["roles"][str(name).strip()] = cleaned
        self.save()

    def delete_role(self, name):
        """Remove a user role; a shipped role of the same name comes back. True when one went."""
        if name not in self.data["roles"]:
            return False
        del self.data["roles"][name]
        if self.data["active_role"] == name and name not in DEFAULT_ROLES:
            self.data["active_role"] = ""
        self.save()
        return True

    @property
    def active_role(self):
        return self.data["active_role"]

    def set_active_role(self, name):
        self.data["active_role"] = name or ""
        self.save()

    @property
    def theme_mode(self):
        return self.data["theme_mode"]       # "" = the nxstyle.json setting decides

    def set_theme_mode(self, mode):
        self.data["theme_mode"] = mode if mode in ("light", "dark", "system") else ""
        self.save()

    def reset(self, section=None):
        """Back to shipped defaults: one section ("qat", "ribbon", "shortcuts", "roles",
        "theme") or everything. Everything keeps the saved roles (they are the user's own layouts, not a
        setting); only section "roles" deletes them. The active role is cleared either way."""
        if section in (None, "qat"):
            self.data["qat"] = None
        if section in (None, "ribbon"):
            self.data["ribbon"] = {}
        if section in (None, "shortcuts"):
            self.data["shortcuts"] = {}
        if section == "roles":
            self.data["roles"] = {}
        if section in (None, "roles"):
            self.data["active_role"] = ""
        if section in (None, "theme"):
            self.data["theme_mode"] = ""
        self.save()

    def save(self):
        if not self.path:
            return
        tmp = self.path + ".tmp"
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.data, f, indent=2, sort_keys=True)
            os.replace(tmp, self.path)
        except OSError as e:
            self.error = f"could not save {self.path}: {e}"


# ---------------------------------------------------------------- F4 Repeat policy
# NX repeats the last command generally. The exceptions are the commands that are not
# work on the model: view, file, clipboard, selection, window and NXStyle's own shell
# toggles/dialogs. Everything else — every NXStyle modelling command and every host
# command — becomes the Repeat target, and its dialog reopens with the values it
# remembers (NXStyle dialogs remember theirs; a host dialog remembers what the host does).
NOT_REPEATABLE_PREFIXES = (
    "Std_View", "Std_DrawStyle", "Std_Undo", "Std_Redo", "Std_Workbench", "Std_Toggle",
    "Std_Show", "Std_Hide", "Std_Select", "Std_Sel", "Std_Tree", "Std_Save", "Std_Open",
    "Std_New", "Std_Close", "Std_Quit", "Std_Cut", "Std_Copy", "Std_Paste", "Std_Delete",
    "Std_Activate", "Std_Main", "Std_Tile", "Std_Cascade", "Std_Refresh", "Std_Recent",
    "Std_Dlg", "Std_Python", "Std_Report", "Sketcher_LeaveSketch",
    "Std_Measure", "Std_Window", "Std_Edit", "Std_Panel", "Std_Dock", "Std_Bookmark",
    "Std_WhatsThis", "Std_AxisCross", "Std_OrthographicCamera", "Std_PerspectiveCamera",
)
NOT_REPEATABLE_NXSTYLE = frozenset("NXStyle_" + name for name in (
    "RepeatCommand", "ToggleNativeUI", "ViewCube", "TouchMode", "SnapView", "RotateMode",
    "Refresh", "ShowHide", "InvertVisibility", "ObjectInfo", "Measure", "MeasureBodies",
    "ClipSection", "Customize", "Roles", "CommandFinder", "KeyboardHelp", "SelectGeometry",
    "KeyboardPointer", "Hide", "Show", "ShowAll"))


def repeatable(name):
    """Would F4 repeat this command in NX? Shell/view/file work never replaces the
    modelling command F4 would run."""
    if not name:
        return False
    if name.startswith("NXStyle_"):
        return not (name in NOT_REPEATABLE_NXSTYLE
                    or name.startswith(("NXStyle_App_", "NXStyle_Background_",
                                        "NXStyle_ViewStyle_", "NXStyle_Theme", "NXStyle_Focus")))
    return not name.startswith(NOT_REPEATABLE_PREFIXES)
