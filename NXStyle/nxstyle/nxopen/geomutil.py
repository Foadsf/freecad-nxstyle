# SPDX-License-Identifier: LGPL-2.1-or-later
"""NXOpen.GeometricUtilities: the parts builders are made of (Limits, BooleanOperation, PatternDefinition, ...).

They hold what a journal sets. The builder reads them when it commits, and refuses what it cannot do.
"""

from .core import Child, Ignored, NXEnum, Prop, SelectSingle, TaggedObject


class Component(TaggedObject):
    """Part of a builder. Its dimensions are the builder's, under a path such as Limits.EndExtend.Value."""

    def __init__(self, owner):
        self._builder = getattr(owner, "_builder", owner)

    def _dim(self, name, default, kind):
        return self._builder._dim(f"{self._path}.{name}", default, kind)

    def Validate(self):
        return True


class _Dim:
    def __init__(self, default="0", kind="Length"):
        self.default, self.kind = default, kind

    def __set_name__(self, owner, name):
        self.name = name

    def __get__(self, obj, owner=None):
        return self if obj is None else obj._dim(self.name, self.default, self.kind)

    def __set__(self, obj, value):
        raise AttributeError(f"{type(obj).__name__}.{self.name} is read-only: set its RightHandSide")


class BooleanOperation(Component):
    class BooleanType(NXEnum):
        Create = 0
        Unite = 1
        Subtract = 2
        Intersect = 3
        Sew = 4

    Type = Prop(BooleanType.Create, BooleanType)

    def __init__(self, owner, default=0):
        super().__init__(owner)
        self._targets = []
        if default:
            self.Type = default

    def SetTargetBodies(self, bodies):
        self._targets = [b for b in bodies if b is not None]

    def GetTargetBodies(self):
        return list(self._targets)

    def SetBooleanOperationAndBody(self, type_, body):
        self.Type = type_
        self.SetTargetBodies([body])

    def GetBooleanOperationAndBody(self):
        return self.Type, next(iter(self._targets), None)


class Extend(Component):
    class ExtendType(NXEnum):
        Value = 0
        UntilNext = 1
        UntilSelected = 2
        UntilExtended = 3
        ThroughAll = 4
        Symmetric = 5
        Percent = 6
        ArcLength = 7
        ThruPoint = 8

    TrimType = Prop(ExtendType.Value, ExtendType)
    Target = Prop(None)

    def __init__(self, owner, default="0", kind="Length"):
        super().__init__(owner)
        self._default, self._kind = default, kind

    @property
    def Value(self):
        return self._dim("Value", self._default, self._kind)

    def SetValue(self, text):
        self.Value.SetFormula(text)


class Limits(Component):
    SymmetricOption = Prop(False)

    def __init__(self, owner, end="25", kind="Length"):
        super().__init__(owner)
        self._ends = {}
        self._end, self._kind = end, kind

    def _extend(self, name, default):
        if name not in self._ends:
            e = self._ends[name] = Extend(self, default, self._kind)
            e._path = f"{self._path}.{name}"
        return self._ends[name]

    StartExtend = property(lambda self: self._extend("StartExtend", "0"))
    EndExtend = property(lambda self: self._extend("EndExtend", self._end))


class SimpleDraft(Component):
    class SimpleDraftType(NXEnum):
        NoDraft = 0
        SimpleFromStart = 1
        SimpleFromProfile = 2
        Symmetric = 3
        MatchedEnds = 4
        Asymmetric = 5

    DraftType = Prop(SimpleDraftType.NoDraft, SimpleDraftType)
    DraftAngle = _Dim("2", "Angle")


class MultiDraft(SimpleDraft):
    class MultipleType(NXEnum):
        Single = 0
        Multiple = 1

    DraftOption = Prop(SimpleDraft.SimpleDraftType.NoDraft, SimpleDraft.SimpleDraftType)
    AngleType = Prop(MultipleType.Single)
    FrontDraftAngle = _Dim("2", "Angle")
    BackDraftAngle = _Dim("2", "Angle")


class FeatureOffsetType(NXEnum):
    NoOffset = 0
    NonsymmetricOffset = 1
    SymmetricOffset = 2
    SingleOffset = 3


class FeatureOffset(Component):
    Option = Prop(FeatureOffsetType.NoOffset, FeatureOffsetType)
    StartOffset = _Dim("0")
    EndOffset = _Dim("5")

    def SetStartOffset(self, text):
        self.StartOffset.SetFormula(text)

    def SetEndOffset(self, text):
        self.EndOffset.SetFormula(text)


class SmartVolumeProfileBuilder(Component):
    class CloseProfileRuleType(NXEnum):
        Fci = 0
        Lci = 1
        Cci = 2

    OpenProfileSmartVolumeOption = Prop(False)
    CloseProfileRule = Prop(CloseProfileRuleType.Fci)


class ProjectionOptions(Component):
    class DirectionType(NXEnum):
        FaceNormal = 0
        CrvPlaneNormal = 1
        Vector = 2

    ProjectDirectionMethod = Prop(DirectionType.FaceNormal)
    ProjectVector = Prop(None)


# ---------------------------------------------------------------------------- patterns
class PatternSpacing(Component):
    class SpacingType(NXEnum):
        Offset = 0
        Span = 1
        PitchAndSpan = 2
        Pitch = 3
        List = 4
        PolygonCountPerSide = 5
        PolygonPitchAlongSide = 6

    SpaceType = Prop(SpacingType.Offset, SpacingType)

    def __init__(self, owner, copies="2"):
        super().__init__(owner)
        self._copies = copies

    @property
    def NCopies(self):
        return self._dim("NCopies", self._copies, "Number")


class DistancePatternSpacing(PatternSpacing):
    PitchDistance = _Dim("10")
    SpanDistance = _Dim("100")


class AngularPatternSpacing(PatternSpacing):
    PitchAngle = _Dim("30", "Angle")
    PitchDistance = _Dim("10")
    SpanAngle = _Dim("360", "Angle")


class HorizontalReference(Component):
    RotationAngle = _Dim("0", "Angle")
    HorizontalRefVector = Prop(None)
    Flip = Prop(False)


class RectangularPattern(Component):
    XDirection = Prop(None)
    YDirection = Prop(None)
    XFlip = Prop(False)
    YFlip = Prop(False)
    XSymmetryToggle = Prop(False)
    YSymmetryToggle = Prop(False)
    UseYDirectionToggle = Prop(False)
    XSpacing = Child(DistancePatternSpacing, "2")
    YSpacing = Child(DistancePatternSpacing, "1")
    XSelection = Child(SelectSingle)
    YSelection = Child(SelectSingle)
    HorizontalRef = Child(HorizontalReference)


class CircularPattern(Component):
    RotationAxis = Prop(None)
    RotationCenter = Prop(None)
    Flip = Prop(False)
    IncludeSeedToggle = Prop(True)
    UseRadialDirectionToggle = Prop(False)
    AngularSpacing = Child(AngularPatternSpacing, "12")
    RadialSpacing = Child(DistancePatternSpacing, "1")
    HorizontalRef = Child(HorizontalReference)


class PatternDefinition(Component):
    class PatternEnum(NXEnum):
        Linear = 0
        Circular = 1
        Polygon = 2
        Spiral = 3
        AlongPath = 4
        General = 5
        Reference = 6
        Mirror = 7
        Helix = 8

    PatternType = Prop(PatternEnum.Linear, PatternEnum)
    RectangularDefinition = Child(RectangularPattern)
    CircularDefinition = Child(CircularPattern)
    PolygonDefinition = Child(Ignored, "a pattern layout that is not in use")
    SpiralDefinition = Child(Ignored, "a pattern layout that is not in use")
    AlongPathDefinition = Child(Ignored, "a pattern layout that is not in use")
    GeneralDefinition = Child(Ignored, "a pattern layout that is not in use")
    ReferenceDefinition = Child(Ignored, "a pattern layout that is not in use")
    MirrorDefinition = Child(Ignored, "a pattern layout that is not in use")
    HelixDefinition = Child(Ignored, "a pattern layout that is not in use")
    PatternFill = Child(Ignored, "a pattern layout that is not in use")
    PatternOrientation = Child(Ignored, "a pattern layout that is not in use")
    FrameOnlyToggle = Prop(False)
    SeedOnlyToggle = Prop(False)
