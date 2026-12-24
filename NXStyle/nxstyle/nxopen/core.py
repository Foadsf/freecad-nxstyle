# SPDX-License-Identifier: LGPL-2.1-or-later
"""What every NXOpen object here shares (no FreeCAD needed): errors, enums, structs, tags, strict attributes.

Two rules hold everywhere, because a journal that quietly does something else is worse than one that stops:

- a name NX-Style does not implement raises NotSupported, which is both an NXException (journals catch that) and
  an AttributeError (hasattr() and getattr() with a default work as usual);
- an attribute NX does not have cannot be set by accident: NX's own classes refuse it, so these do too.
"""

import itertools


class NXException(Exception):
    """NXOpen.NXException: an error of the modeller, with NX's error code where one is known."""

    def __init__(self, message="", code=0):
        super().__init__(message)
        self.Message = str(message)
        self.ErrorCode = int(code)

    def AssertErrorCode(self, code):
        """Recorded journals call this in an except block: it raises again unless this is the error expected."""
        if self.ErrorCode != int(code):
            raise self

    @staticmethod
    def Create(code):
        return NXException(f"NX error {int(code)}", code)


class NotSupported(NXException, AttributeError):
    """A part of NXOpen that NX-Style does not implement. The message names it."""

    def __init__(self, what, hint=""):
        text = f"{what} is not available in NX-Style's NXOpen" + (f": {hint}" if hint else "")
        super().__init__(text)
        self.what = what


ERR_OBJECT_NOT_ALIVE = 1010001
ERR_EXPRESSION_IN_USE = 1050029       # the code recorded journals expect from Expressions.Delete
ERR_NOT_FOUND = 3520016


# ---------------------------------------------------------------------------- enums
class EnumMember(int):
    """An int that knows its name, as NXOpen's enum members are."""

    def __new__(cls, value, name, owner):
        self = super().__new__(cls, value)
        self._name, self._owner = name, owner
        return self

    @property
    def name(self):
        return self._name

    def __repr__(self):
        return f"{self._owner}.{self._name}"

    __str__ = __repr__

    def __reduce__(self):
        return (int, (int(self),))


class _EnumMeta(type):
    def __new__(mcs, name, bases, ns):
        members = {}
        for key, value in list(ns.items()):
            if not key.startswith("_") and isinstance(value, int) and not isinstance(value, bool):
                members[key] = ns[key] = EnumMember(value, key, name)
        cls = super().__new__(mcs, name, bases, ns)
        cls._members = members
        return cls

    def __iter__(cls):
        return iter(cls._members.values())

    def __len__(cls):
        return len(cls._members)

    def __getattr__(cls, name):
        if name.startswith("_"):
            raise AttributeError(name)
        raise NotSupported(f"{cls.__qualname__}.{name}")


class NXEnum(metaclass=_EnumMeta):
    """Base of the enums: ``class State(NXEnum): Hidden = 3``."""

    @classmethod
    def ValueOf(cls, value):
        for member in cls._members.values():
            if int(member) == int(value):
                return member
        raise NXException(f"{value} is not a member of {cls.__qualname__}")


# ---------------------------------------------------------------------------- structs
def real(value, what="argument"):
    """A float, refusing an int as NX does: journals run in NX too, and NX answers an int with a TypeError."""
    if isinstance(value, bool) or not isinstance(value, float):
        try:
            import numbers
            if isinstance(value, numbers.Real) and not isinstance(value, int):
                return float(value)                 # numpy's floats
        except TypeError:
            pass
        raise TypeError(f"{what}: expecting a float, got {type(value).__name__} {value!r} (NX refuses an int here: "
                        f"write {value}.0)" if isinstance(value, int) and not isinstance(value, bool)
                        else f"{what}: expecting a float, got {type(value).__name__}")
    return value


class _Struct:
    __slots__ = ()

    def __init__(self, *args):
        if not args:
            args = (0.0,) * len(self.__slots__)
        if len(args) != len(self.__slots__):
            raise TypeError(f"{type(self).__name__} takes {len(self.__slots__)} floats, got {len(args)}")
        for name, value in zip(self.__slots__, args):
            setattr(self, name, value)

    def __setattr__(self, name, value):
        object.__setattr__(self, name, real(value, f"{type(self).__name__}.{name}"))

    def __iter__(self):
        return (getattr(self, n) for n in self.__slots__)

    def __eq__(self, other):
        return type(self) is type(other) and tuple(self) == tuple(other)

    __hash__ = None

    def __repr__(self):
        return "[" + ",".join(f"{n}={getattr(self, n):g}" for n in self.__slots__) + "]"

    __str__ = __repr__

    def __copy__(self):
        return type(self)(*self)


class Point3d(_Struct):
    __slots__ = ("X", "Y", "Z")


class Vector3d(_Struct):
    __slots__ = ("X", "Y", "Z")


class Point2d(_Struct):
    __slots__ = ("X", "Y")


class Point4d(_Struct):
    __slots__ = ("X", "Y", "Z", "W")


class Matrix3x3(_Struct):
    """Rows are the X, Y and Z axes: (Xx, Xy, Xz) is the X axis."""
    __slots__ = ("Xx", "Xy", "Xz", "Yx", "Yy", "Yz", "Zx", "Zy", "Zz")

    @property
    def rows(self):
        v = tuple(self)
        return v[0:3], v[3:6], v[6:9]


class Matrix4x4(_Struct):
    __slots__ = tuple(f"R{a}{b}" for a in "xyzs" for b in "xyzt")


def xyz(p):
    """(x, y, z) of a Point3d, a Vector3d or a sequence of three numbers (UF functions take lists)."""
    if hasattr(p, "X"):
        return (p.X, p.Y, p.Z)
    x, y, z = p
    return (float(x), float(y), float(z))


# ---------------------------------------------------------------------------- tags and tagged objects
_next_tag = itertools.count(33554433)               # NX's tags are large integers too; the value means nothing
_by_tag = {}


def object_of(tag):
    """The object of a tag; objects themselves pass through (UF functions here take either)."""
    if isinstance(tag, TaggedObject):
        return tag
    try:
        return _by_tag[int(tag)]
    except (KeyError, TypeError, ValueError):
        raise NXException(f"no object has the tag {tag!r}", ERR_OBJECT_NOT_ALIVE) from None


def forget_all():
    _by_tag.clear()


class Prop:
    """A stored property: ``Tolerance = Prop(0.0)``. ``choices`` is the enum it takes; ``check`` may refuse."""

    def __init__(self, default=None, choices=None, note=""):
        self.default, self.choices, self.note = default, choices, note

    def __set_name__(self, owner, name):
        self.name = name

    def __get__(self, obj, owner=None):
        if obj is None:
            return self
        return obj.__dict__.get("_p_" + self.name, self.default)

    def __set__(self, obj, value):
        if self.choices is not None and not isinstance(value, EnumMember):
            value = self.choices.ValueOf(value)
        if isinstance(self.default, float):
            value = real(value, f"{type(obj).__name__}.{self.name}")
        obj.__dict__["_p_" + self.name] = value

    def is_set(self, obj):
        return "_p_" + self.name in obj.__dict__


class Child:
    """A component object made on first use: ``Limits = Child(Limits)``."""

    def __init__(self, make, *args, settable=False):
        self.make, self.args, self.settable = make, args, settable

    def __set_name__(self, owner, name):
        self.name = name

    def __get__(self, obj, owner=None):
        if obj is None:
            return self
        key = "_c_" + self.name
        if key not in obj.__dict__:
            made = obj.__dict__[key] = self.make(obj, *self.args)
            made.__dict__["_path"] = ".".join(filter(None, (obj.__dict__.get("_path"), self.name)))
        return obj.__dict__[key]

    def __set__(self, obj, value):
        if not self.settable:
            raise AttributeError(f"{type(obj).__name__}.{self.name} is read-only (NX: change the object it returns)")
        obj.__dict__["_c_" + self.name] = value


class _TaggedMeta(type):
    """Gives every class its own Null (``Feature.Null``) and names what is missing on the class itself."""

    def __init__(cls, name, bases, ns):
        super().__init__(name, bases, ns)
        cls.Null = None

    def __getattr__(cls, name):
        if name.startswith("_"):
            raise AttributeError(name)
        raise NotSupported(f"{cls.__name__}.{name}")


class TaggedObject(metaclass=_TaggedMeta):
    """An object with a Tag. X.Null is None, as in NX's Python binding."""

    @property
    def Tag(self):
        tag = self.__dict__.get("_tag")
        if tag is None:
            tag = self.__dict__["_tag"] = next(_next_tag)
            _by_tag[tag] = self
        return tag

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        attr = next((c.__dict__[name] for c in type(self).__mro__ if name in c.__dict__), None)
        if isinstance(attr, property):                      # it raised NotSupported: let its own words through
            return attr.__get__(self, type(self))
        raise NotSupported(f"{type(self).__name__}.{name}")

    def __setattr__(self, name, value):
        if name.startswith("_"):
            object.__setattr__(self, name, value)
            return
        attr = next((c.__dict__[name] for c in type(self).__mro__ if name in c.__dict__), None)
        if attr is None:
            raise NotSupported(f"{type(self).__name__}.{name}")
        if not hasattr(attr, "__set__"):
            raise AttributeError(f"{type(self).__name__}.{name} is a method and cannot be set")
        object.__setattr__(self, name, value)

    def __repr__(self):
        return f"<{type(self).__name__} {self.__dict__.get('_tag', '')}>".replace(" >", ">")


class Ignored(TaggedObject):
    """Preferences, load options and the like, which have no counterpart here. Recorded journals set dozens of
    them; they are taken, they change nothing, and the end of the journal says so once."""

    def __init__(self, owner=None, what=""):
        self._what, self._values = what, {}

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        if name not in self._values:
            self._values[name] = Ignored(None, f"{self._what}.{name}")
        return self._values[name]

    def __setattr__(self, name, value):
        if name.startswith("_"):
            object.__setattr__(self, name, value)
            return
        notes.add(f"{self._what} has no effect here")
        self._values[name] = value

    def __call__(self, *args):
        notes.add(f"{self._what} has no effect here")
        return None


class TaggedObjectCollection(TaggedObject):
    """An iterable collection of a part. Subclasses give _items()."""

    def __init__(self, owner):
        self._owner = owner

    def _items(self):
        return []

    def __iter__(self):
        return iter(self._items())

    def ToArray(self):
        return list(self._items())


class SelectList(TaggedObject):
    """The Select...List objects of the builders: SetArray, Add, GetArray, Clear, Size."""

    def __init__(self, owner=None):
        self._list = []

    @property
    def Size(self):
        return len(self._list)

    def SetArray(self, objects):
        self._list = [o for o in objects if o is not None]

    def Add(self, objects, *_view_and_point):
        """One object or a list of them; True when something was added."""
        items = objects if isinstance(objects, (list, tuple)) else [objects]
        new = [o for o in items if o is not None and o not in self._list]
        self._list.extend(new)
        return bool(new)

    def Remove(self, obj):
        self._list.remove(obj)

    def Clear(self):
        self._list = []

    def GetArray(self):
        return list(self._list)

    def Contains(self, obj):
        return obj in self._list


class SelectSingle(TaggedObject):
    """The Select... objects that hold one object: Value, SetValue."""
    Value = Prop(None)

    def __init__(self, owner=None):
        pass

    def SetValue(self, obj, *_view_and_point):
        self.Value = obj

    def GetValue(self):
        return self.Value


class ObjectList(SelectList):
    """Append and friends: the lists of rows in a dialog (Draft's angle sets, Shell's thicknesses)."""
    Length = property(lambda self: len(self._list))

    def Append(self, obj):
        self._list.append(obj)

    def FindItem(self, index):
        return self._list[index]

    def GetContents(self):
        return list(self._list)


# ---------------------------------------------------------------------------- notes to the user
class Notes:
    """Things a journal asked for that make no difference here, each said once when the journal ends."""

    def __init__(self):
        self.lines = []

    def add(self, text):
        if text not in self.lines:
            self.lines.append(text)

    def take(self):
        lines, self.lines = self.lines, []
        return lines


notes = Notes()
