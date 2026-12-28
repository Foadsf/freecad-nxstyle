# SPDX-License-Identifier: LGPL-2.1-or-later
"""Colours and lines drawn over the model in the graphics window, for analyses.

They exist only in the view: the part keeps its own colours, nothing is added to the document, there is nothing to
undo and nothing is saved. Clicks go through them to the model.
"""

import FreeCAD as App

ORDER = ("faces", "lines", "mark")


class Overlay:
    def __init__(self, document):
        import FreeCADGui as Gui
        from pivy import coin
        self.document = document
        self.graph = Gui.getDocument(document).ActiveView.getSceneGraph()
        self.root = coin.SoSeparator()
        self.root.setName("NXAnalysisOverlay")
        pick = coin.SoPickStyle()
        pick.style = coin.SoPickStyle.UNPICKABLE
        self.root.addChild(pick)
        self.layers = {}
        for name in ORDER:
            self.layers[name] = coin.SoSeparator()
            self.root.addChild(self.layers[name])
        self.graph.addChild(self.root)

    def clear(self, *names):
        for name in names or ORDER:
            self.layers[name].removeAllChildren()

    def close(self):
        if self.root is None:
            return
        root, self.root = self.root, None
        if self.document in App.listDocuments():
            try:
                self.graph.removeChild(root)
            except Exception:
                pass                                       # its view was closed

    def showing(self, name="faces"):
        return self.root is not None and self.layers[name].getNumChildren() > 0

    def faces(self, points, triangles, colours=None, normals=None, each="vertex", texture=None):
        """Draw triangles. colours: (r, g, b) for every point, or for every triangle with each="triangle".
        texture: (width, height, bytes) reflected by the surface instead of colours."""
        from pivy import coin
        import numpy as np
        node = self.layers["faces"]
        node.removeAllChildren()
        hints = coin.SoShapeHints()
        hints.vertexOrdering = coin.SoShapeHints.COUNTERCLOCKWISE
        node.addChild(hints)
        # in front of the model's own faces, which it covers exactly, and behind its edges
        offset = coin.SoPolygonOffset()
        offset.factor, offset.units = 0.5, 0.5
        node.addChild(offset)
        if texture is not None:
            width, height, data = texture
            image = coin.SoTexture2()
            image.image.setValue(coin.SbVec2s(width, height), 4, data)
            image.model = coin.SoTexture2.DECAL
            node.addChild(image)
            node.addChild(coin.SoTextureCoordinateEnvironment())
            white = coin.SoMaterial()
            white.diffuseColor = (1.0, 1.0, 1.0)
            node.addChild(white)
        else:
            material = coin.SoMaterial()
            values = np.asarray(colours, float)
            material.diffuseColor.setValues(0, len(values), values.tolist())
            material.ambientColor.setValue(0.3, 0.3, 0.3)
            node.addChild(material)
            binding = coin.SoMaterialBinding()
            binding.value = (coin.SoMaterialBinding.PER_FACE if each == "triangle"
                             else coin.SoMaterialBinding.PER_VERTEX_INDEXED)
            node.addChild(binding)
        coords = coin.SoCoordinate3()
        coords.point.setValues(0, len(points), np.asarray(points, float).tolist())
        node.addChild(coords)
        shape = coin.SoIndexedFaceSet()
        if normals is not None:
            normal = coin.SoNormal()
            normal.vector.setValues(0, len(normals), np.asarray(normals, float).tolist())
            node.addChild(normal)
            how = coin.SoNormalBinding()
            how.value = coin.SoNormalBinding.PER_VERTEX_INDEXED
            node.addChild(how)
        index = np.full((len(triangles), 4), -1, int)
        index[:, :3] = triangles
        shape.coordIndex.setValues(0, index.size, index.ravel().tolist())
        node.addChild(shape)

    def lines(self, curves, colour, width=2, name="lines", in_front=False, keep=False):
        """Draw polylines, each a list of points."""
        from pivy import coin
        node = self.layers[name]
        if not keep:
            node.removeAllChildren()
        curves = [[tuple(p) for p in c] for c in curves if len(c) > 1]
        if not curves:
            return
        part = coin.SoAnnotation() if in_front else coin.SoSeparator()
        look = coin.SoBaseColor()
        look.rgb = tuple(colour)
        flat = coin.SoLightModel()
        flat.model = coin.SoLightModel.BASE_COLOR
        style = coin.SoDrawStyle()
        style.lineWidth = width
        coords = coin.SoCoordinate3()
        points = [p for c in curves for p in c]
        coords.point.setValues(0, len(points), points)
        lines = coin.SoLineSet()
        lines.numVertices.setValues(0, len(curves), [len(c) for c in curves])
        for child in (look, flat, style, coords, lines):
            part.addChild(child)
        node.addChild(part)

    def mark(self, edges, colour=(1.0, 0.45, 0.0)):
        """Outline a face or some edges, in front of everything."""
        self.lines([_points(e) for e in edges], colour, 4, "mark", in_front=True)


def _points(edge):
    try:
        return edge.discretize(2 if type(edge.Curve).__name__ == "Line" else 48)
    except Exception:
        return [v.Point for v in edge.Vertexes]


def ramp(values, stops):
    """Colours for values: stops are (value, (r, g, b)) in rising order, blended between."""
    import numpy as np
    values = np.asarray(values, float)
    at = [s[0] for s in stops]
    return np.stack([np.interp(values, at, [s[1][k] for s in stops]) for k in range(3)], axis=-1)
