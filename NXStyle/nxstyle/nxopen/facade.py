# SPDX-License-Identifier: LGPL-2.1-or-later
"""What ``import NXOpen`` finds: the names of the package and of its submodules, each from where it is made here.

NX's namespaces that have nothing here (CAM, CAE, Mechatronics, ...) can still be imported, because journals import
more than they use. Using something from them raises NotSupported with its full name.
"""

import importlib.abc
import importlib.machinery
import sys

from . import (assemblies, core, drawings, exchange, expressions, features, geomutil, measure, objects, part, session, sketch,
               uf, view)

# NX 12's namespaces
EMPTY = (
    "Annotations BlockStyler BodyDes CAE CAM DMU Diagramming DiagrammingLibraryAuthor Die Display Drafting "
    "Facet Fields Formboard Gateway GeometricAnalysis Issue Layout2d MechanicalRouting Mechatronics MenuBar "
    "ModlDirect ModlUtils Motion OpenXml Optimization Options PDM PLAS PartFamily PhysMat Placement Positioning "
    "Report Routing SIM ShapeSearch SheetMetal ShipDesign Tooling UIStyler UserDefinedObjects Validate "
    "VisualReporting Weld CAE.Connections CAE.FTK CAE.ModelCheck CAE.Optimization CAE.QualityAudit "
    "CAE.ResponseSimulation CAE.Xyplot CAM.FBM Features.SheetMetal Features.ShipDesign Features.Subdivision "
    "Features.VehicleDesign GeometricAnalysis.SectionAnalysis Routing.Electrical SIM.PostConfigurator "
    "Assemblies.ProductInterface").split()

_IN_FEATURES = {"SketchFeature", "SketchDatumCsys"}


def _public(module, *more):
    return {n: v for n, v in vars(module).items()
            if isinstance(v, type) and not n.startswith("_") and (v.__module__ == module.__name__ or n in more)}


def _make():
    sketches = _public(sketch)
    root = {n: getattr(core, n) for n in (
        "NXException", "Point3d", "Vector3d", "Point2d", "Point4d", "Matrix3x3", "Matrix4x4", "TaggedObject",
        "TaggedObjectCollection", "SelectList")}
    root.update(_public(objects))
    root.update(_public(expressions))
    root.update({n: v for n, v in sketches.items() if n not in _IN_FEATURES})
    root.update(_public(exchange))
    root.update(_public(measure))
    root.update(_public(view))
    root.update(_public(session))
    root.update(_public(part))
    root.update(Builder=features.Builder, SelectNXObject=core.SelectSingle, SelectNXObjectList=core.SelectList,
                SelectObject=core.SelectSingle, SelectObjectList=core.SelectList, SelectFace=core.SelectSingle,
                SelectBody=core.SelectSingle, SelectBodyList=core.SelectList, SelectEdge=core.SelectSingle,
                SelectDisplayableObjectList=core.SelectList)
    layers = {n: root.pop(n) for n in ("State", "StateInfo", "LayerManager", "Category", "CategoryCollection")}
    for name in ("MassProperties", "ErrorList", "Material"):
        root.pop(name, None)
    root["ErrorList"] = session.ErrorList
    made = _public(features)
    made.pop("Builder"), made.pop("Dim")
    made.update({n: sketches[n] for n in ("SketchFeature",)})
    utilities = _public(geomutil)
    utilities.pop("Component")
    utilities["FeatureOffset"] = geomutil.FeatureOffset
    utilities["Type"] = utilities.pop("FeatureOffsetType")
    utilities.update(LinearSpacing=geomutil.DistancePatternSpacing, ExpressionCollectorSet=None)
    utilities.pop("ExpressionCollectorSet")
    preferences = {n: root.pop(n) for n in ("SessionSketch", "SessionPreferences")}
    preferences["SketchPreferences"] = preferences["SessionSketch"]     # journals recorded by NX name it so
    functions = _public(uf)
    sheets = _public(drawings)
    root.update({n: sheets.pop(n) for n in ("PrintPDFBuilder", "PlotManager", "PlotSourceBuilder")})
    return {
        "": root, "Features": made, "GeometricUtilities": utilities, "Layer": layers, "Preferences": preferences,
        "Assemblies": {n: getattr(assemblies, n) for n in ("Component", "ComponentAssembly", "Arrangement")},
        "UF": functions, "Drawings": sheets,
    }


NAMES = _make()


def _flat(names, name):
    """NX also gives nested classes a flat name: SketchConstraintType is Sketch.ConstraintType."""
    for outer in sorted((n for n in names if name.startswith(n) and n != name), key=len, reverse=True):
        inner = vars(names[outer]).get(name[len(outer):]) if isinstance(names[outer], type) else None
        if isinstance(inner, type):
            return inner
    return None


def lookup(space):
    """The module's __getattr__: flat names, a hint for a missing import, or NotSupported."""
    names = NAMES.get(space, {})
    full = "NXOpen" + ("." + space if space else "")

    def __getattr__(name):
        if name.startswith("__"):
            raise AttributeError(name)
        found = _flat(names, name)
        if found is not None:
            return found
        below = f"{space}.{name}" if space else name
        if below in NAMES or below in EMPTY:
            raise AttributeError(f"module '{full}' has no attribute '{name}': the journal needs "
                                 f"'import NXOpen.{below}' (in NX too)")
        raise core.NotSupported(f"{full}.{name}")
    return __getattr__


class _Finder(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    """Finds NXOpen.Features and the other submodules, which have no files."""

    def find_spec(self, fullname, path=None, target=None):
        if not fullname.startswith("NXOpen."):
            return None
        space = fullname[7:]
        if space not in NAMES and space not in EMPTY:
            return None
        return importlib.machinery.ModuleSpec(fullname, self, is_package=True)

    def create_module(self, spec):
        return None

    def exec_module(self, module):
        space = module.__name__[7:]
        module.__doc__ = f"NXOpen.{space}, as NX-Style implements it." if space in NAMES else \
            f"NXOpen.{space}: nothing of it is implemented in NX-Style."
        vars(module).update(NAMES.get(space, {}))
        module.__getattr__ = lookup(space)


def install():
    if not any(type(f).__name__ == "_Finder" and type(f).__module__ == __name__ for f in sys.meta_path):
        sys.meta_path.append(_Finder())