# SPDX-License-Identifier: LGPL-2.1-or-later
"""Measure Bodies takes FreeCAD's placeholder material for none (run with freecadcmd; not part of the unit tests):

    NXSTYLE_OUT=folder freecadcmd tests/fc_default_material.py

A new part's ShapeMaterial is "Default", 1 kg/m³: a mass from it means nothing. Prints one line per check, writes
them to results.txt, exits non-zero when one fails.
"""
import os
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "NXStyle"))

import FreeCAD as App  # noqa: E402

from nxstyle import commands  # noqa: E402

OUT = os.environ.get("NXSTYLE_OUT") or tempfile.mkdtemp()
if os.path.exists(os.path.join(OUT, "results.txt")):
    os.remove(os.path.join(OUT, "results.txt"))
failures = []


def check(ok, what, detail=""):
    line = ("PASS " if ok else "FAIL ") + what + (f": {detail}" if detail and not ok else "")
    print(line, flush=True)
    with open(os.path.join(OUT, "results.txt"), "a", encoding="utf-8") as f:   # freecadcmd may drop stdout
        f.write(line + "\n")
    if not ok:
        failures.append(what)


def main():
    doc = App.newDocument("Materials")
    stock = doc.addObject("Part::Box", "Stock")
    stock.Length = stock.Width = stock.Height = 100
    body = doc.addObject("PartDesign::Body", "Body")
    body.BaseFeature = stock
    cut = doc.addObject("Part::Cut", "Cut")
    cut.Base = plain = doc.addObject("Part::Box", "Plain")
    cut.Tool = doc.addObject("Part::Box", "Tool")
    doc.recompute()
    check(body.ShapeMaterial.Name == "Default" and stock.ShapeMaterial.Name == "Default",
          "FreeCAD gives a new part its Default material", (body.ShapeMaterial.Name, stock.ShapeMaterial.Name))
    for o in (stock, body):
        text, rows = commands.measure_bodies([o])
        check(commands.density_of(o) == (None, None) and rows[0]["mass_kg"] is None and "none assigned" in text and
              "Mass" not in text and rows[0]["volume_mm3"] > 0, f"{o.Name}: no material assigned, so no mass", text)

    import Materials  # noqa: E402

    steel = Materials.MaterialManager().getMaterial("92589471-a6cb-4bbc-b748-d425a17dea7d")     # CalculiX-Steel
    rho = steel.getPhysicalValue("Density").getValueAs("kg/m^3")
    rho = float(getattr(rho, "Value", rho))
    body.ShapeMaterial = steel
    cut.ShapeMaterial = steel
    row = commands.measure_bodies([body])[1][0]
    check(row["material"] == steel.Name and abs(row["density_kg_m3"] - rho) < 1e-6 and rho > 7000 and
          abs(row["mass_kg"] - rho * 1e-3) < 1e-9, "an assigned material gives the mass: 1 dm³ of steel", row)
    check(commands.density_of(stock)[0] == steel.Name, "a feature without a material has its Body's",
          commands.density_of(stock))
    check(commands.density_of(plain) == (None, None), "but not that of another part made from it",
          commands.density_of(plain))
    for d in list(App.listDocuments()):
        App.closeDocument(d)


try:
    main()
except Exception:
    check(False, "the script ran", traceback.format_exc())
print("FAILED: %s" % failures if failures else "ALL PASSED", flush=True)
sys.stdout.flush()
os._exit(1 if failures else 0)
