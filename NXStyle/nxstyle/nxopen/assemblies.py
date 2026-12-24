# SPDX-License-Identifier: LGPL-2.1-or-later
"""NXOpen.Assemblies: components as App::Link objects in an Assembly, each to the bodies of its part's file."""


import FreeCAD as App
import Part as OCC

from . import host
from .core import ERR_NOT_FOUND, Ignored, NXException, NotSupported, TaggedObject
from .objects import DisplayableObject, NXObject


def assembly_of(doc, create=False):
    """The Assembly object of a document."""
    for o in doc.Objects:
        if o.TypeId == "Assembly::AssemblyObject" and o.getParentGeoFeatureGroup() is None:
            return o
    if not create:
        return None
    a = doc.addObject("Assembly::AssemblyObject", "Assembly")
    a.addObject(doc.addObject("Assembly::JointGroup", "Joints"))
    return a


class Component(DisplayableObject):
    """One occurrence of a part. The root component is the assembly itself."""

    def __init__(self, assembly, link, parent):
        self._assembly, self._part = assembly, assembly._part
        self._link, self._parent = link, parent

    def _host(self):
        if self._link is None:
            return None
        o = self._part._doc.getObject(self._link) if self._parent is None or self._parent._link is None \
            else self._object
        if o is None:
            raise NXException("the component is no longer alive", 1010001)
        return o

    @property
    def Prototype(self):
        if self._link is None:
            return self._part
        target = self._host().getLinkedObject(True)
        return self._part._session.Parts._of(target.Document)

    IsOccurrence = property(lambda self: True)
    Parent = property(lambda self: self._parent)
    DisplayName = property(lambda self: self.Prototype.Leaf)
    DirectOwner = property(lambda self: self._assembly)
    JournalIdentifier = property(lambda self: f"COMPONENT {self.DisplayName} {self._number()}")
    ReferenceSet = property(lambda self: "MODEL")
    IsSuppressed = property(lambda self: bool(getattr(self._host(), "Suppressed", False)))

    @property
    def Name(self):
        if self._link is None:
            return self._part.Leaf
        return host.kept(self._host(), "NXName") or self.DisplayName.upper()

    def _number(self):
        siblings = self._parent.GetChildren() if self._parent is not None else [self]
        return siblings.index(self) + 1 if self in siblings else 1

    def GetChildren(self):
        if self._link is None:
            return self._assembly._top()
        inner = assembly_of(self._host().getLinkedObject(True).Document)
        if inner is None:
            return []
        out = []
        for o in inner.Group:
            if o.TypeId == "App::Link":
                c = Component(self._assembly, o.Name, self)
                c._object = o
                out.append(c)
        return out

    def _placement(self):
        if self._link is None:
            return App.Placement()
        outer = self._parent._placement() if self._parent is not None else App.Placement()
        return outer * self._host().Placement

    def GetPosition(self):
        """(origin, matrix)."""
        p = self._placement()
        return host.point(p.Base), host.matrix_of(p)

    def _shape(self):
        s = OCC.getShape(self._host(), "", transform=False).copy()
        s.Placement = self._placement() * s.Placement
        return s

    def FindOccurrence(self, prototype):
        raise NotSupported("Component.FindOccurrence", "faces of components have no NX objects of their own")

    def Suppress(self):
        self._part._steps.edit("Suppress Component")
        self._host().Suppressed = True
        self._host().Visibility = False

    def Unsuppress(self):
        self._part._steps.edit("Unsuppress Component")
        self._host().Suppressed = False
        self._host().Visibility = True


class Arrangement(NXObject):
    def __init__(self, part):
        self._part, self._name = part, "Arrangement 1"

    Name = property(lambda self: self._name)


class ComponentAssembly(TaggedObject):
    def __init__(self, part):
        self._part, self._components = part, {}
        self._root = Component(self, None, None)
        self._arrangement = Arrangement(part)

    def _top(self):
        a = assembly_of(self._part._doc)
        out = []
        for o in a.Group if a is not None else ():
            if o.TypeId == "App::Link":
                c = self._components.get(o.Name)
                if c is None:
                    c = self._components[o.Name] = Component(self, o.Name, self._root)
                out.append(c)
        return out

    @property
    def RootComponent(self):
        return self._root if self._top() else None

    ActiveArrangement = property(lambda self: self._arrangement)
    Arrangements = property(lambda self: [self._arrangement])

    @property
    def Positioner(self):
        raise NotSupported("assembly constraints (ComponentAssembly.Positioner)",
                           "place components with AddComponent and MoveComponent; joints are in the Assembly task")

    def AddComponent(self, source, reference_set, name, origin, matrix, layer=-1, *_uom):
        """(component, load status). The assembly must have been saved: a link needs both files."""
        from .part import BasePart, PartLoadStatus, disk_name
        session, part = self._part._session, self._part
        if isinstance(source, BasePart):
            prototype = source
        else:
            path = disk_name(source)
            prototype = session.Parts._loaded(path, str(source))
            if prototype is None:
                prototype = session.Parts.Open(source)[0]
        if prototype is part:
            raise NXException("a part cannot be a component of itself")
        for p, which in ((part, "assembly"), (prototype, "component")):
            if not p._doc.FileName:
                raise NXException(f"save the {which} {p.Leaf} first: a component is a link between two files")
        target = self._target(prototype)
        with part._steps.step("Add Component"):
            a = assembly_of(part._doc, create=True)
            link = part._doc.addObject("App::Link", "Component")
            link.LinkedObject = target
            a.addObject(link)
            link.Placement = host.placement_of(origin, matrix)
            host.keep(link, "NXName", str(name or prototype.Leaf).upper())
            link.Label = str(name or prototype.Leaf)
            if layer and layer > 0:
                host.keep(link, "NXLayer", int(layer), "App::PropertyInteger")
            host.recompute(part._doc, [link])
        return next(c for c in self._top() if c._link == link.Name), PartLoadStatus()

    @staticmethod
    def _target(prototype):
        """What a link to this part shows: its assembly, its only body, or a group of its bodies."""
        doc = prototype._doc
        a = assembly_of(doc)
        if a is not None:
            return a
        hosts = []
        for b in prototype._body_wrappers():
            if b._host() not in hosts:
                hosts.append(b._host())
        if len(hosts) == 1:
            return hosts[0]
        if not hosts:
            raise NXException(f"{prototype.Leaf} has no body to show")
        group = next((o for o in doc.Objects if o.TypeId == "App::Part" and host.kept(o, "NXPart")), None)
        if group is None:
            group = doc.addObject("App::Part", "Model")
            host.keep(group, "NXPart", "MODEL")
        for h in hosts:
            if h not in group.Group:
                group.addObject(h)
        doc.recompute()
        if doc.FileName:
            prototype.Save()                        # the link reads the group from the file
        return group

    def MoveComponent(self, component, translation, rotation):
        """Moves by a translation and a rotation, both in absolute coordinates."""
        if component._parent is not self._root:
            raise NotSupported("moving a component inside a subassembly")
        self._part._steps.edit("Move Component")
        o = component._host()
        o.Placement = host.placement_of(translation, rotation) * o.Placement
        self._part._doc.recompute()

    def RemoveComponent(self, component):
        with self._part._steps.step("Remove Component"):
            self._part._doc.removeObject(component._host().Name)

    def SuppressComponents(self, components):
        for c in components:
            c.Suppress()

    def UnsuppressComponents(self, components):
        for c in components:
            c.Unsuppress()

    def FindObject(self, name):
        for c in self._top():
            if name in (c.JournalIdentifier, c.Name):
                return c
        raise NXException(f"No object found with this name: {name}", ERR_NOT_FOUND)


# the root component answers FindObject for its children, as recorded journals ask it
def _find(self, name):
    for c in self.GetChildren():
        if name in (c.JournalIdentifier, c.Name):
            return c
    raise NXException(f"No object found with this name: {name}", ERR_NOT_FOUND)


Component.FindObject = _find
__all__ = ["Component", "ComponentAssembly", "Arrangement", "Ignored", "assembly_of"]