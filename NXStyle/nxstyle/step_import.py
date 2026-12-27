# SPDX-License-Identifier: LGPL-2.1-or-later
"""First-class native FreeCAD open / import / save-back handler for STEP (.step, .stp).

Registered by ``NXStyle/Init.py`` so File > Open, File > Import, File > Export,
drag-and-drop, and ``launch_nx.py part.step`` treat STEP as a first-class parametric format:
- STEP files carrying ISO 10303-55/108 parametric history rebuild directly as an editable
  ``PartDesign::Body`` + sketches + constraints + ``Parameters`` spreadsheet.
- Standard B-rep STEP files open cleanly with each solid wrapped in an editable
  ``PartDesign::Body`` (via ``BaseFeature``) so PartDesign features, Parametric Synchronous
  Modeling, and Feature Recognition work immediately with zero friction.
- AP242 semantic PMI is detected and imported when present.
- Source provenance is stored on ``NXExchangeMeta`` so ``save_back_step()`` writes modified
  dual-model parametric STEP (ISO 10303-42 + 55/108) back cleanly with atomic replacement.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import re
import tempfile

import FreeCAD as App
import Part

from . import feature_rec_occt, p21, parametric, parametric_fc

_META_OBJ = "NXExchangeMeta"


def _safe_doc_name(path: str) -> str:
    stem = Path(path).stem
    clean = re.sub(r"[^A-Za-z0-9_]", "_", stem)
    if not clean or clean[0].isdigit():
        clean = "STEP_" + clean
    return clean


def _file_sha256(path: str) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def record_exchange_meta(
    doc,
    source_path: str,
    source_format: str,
    has_parametric: bool = False,
    recognized_summary: str = "",
) -> None:
    """Persist opened CAD exchange source provenance on ``doc`` for round-trip save-back."""
    holder = doc.getObject(_META_OBJ)
    if holder is None:
        holder = doc.addObject("App::FeaturePython", _META_OBJ)
        holder.Label = "CAD Exchange Source"
    props = (
        ("SourcePath", "App::PropertyString", str(Path(source_path).resolve())),
        ("SourceFormat", "App::PropertyString", str(source_format)),
        ("SourceSha256", "App::PropertyString", _file_sha256(source_path) if os.path.isfile(source_path) else ""),
        ("HasParametricHistory", "App::PropertyBool", bool(has_parametric)),
        ("RecognizedSummary", "App::PropertyString", str(recognized_summary)),
    )
    for name, ptype, val in props:
        if name not in holder.PropertiesList:
            holder.addProperty(ptype, name, "NXExchange", f"CAD exchange {name}")
        setattr(holder, name, val)


def get_exchange_meta(doc) -> dict | None:
    """Read stored CAD exchange provenance from ``doc``, or None."""
    if doc is None:
        return None
    holder = doc.getObject(_META_OBJ)
    if holder is None or "SourcePath" not in holder.PropertiesList:
        return None
    return {
        "source_path": str(holder.SourcePath),
        "source_format": str(getattr(holder, "SourceFormat", "")),
        "source_sha256": str(getattr(holder, "SourceSha256", "")),
        "has_parametric": bool(getattr(holder, "HasParametricHistory", False)),
        "recognized_summary": str(getattr(holder, "RecognizedSummary", "")),
    }


def wrap_solid_in_editable_body(doc, shape, label: str, name_hint: str = "ImportedBody"):
    """Wrap an exact OCCT solid inside an editable ``PartDesign::Body`` via ``BaseFeature``."""
    safe = re.sub(r"[^A-Za-z0-9_]", "_", name_hint) or "ImportedBody"
    raw = doc.addObject("Part::Feature", f"{safe}_Base")
    raw.Label = f"{label} (Base B-rep)"
    raw.Shape = shape
    body = doc.addObject("PartDesign::Body", safe)
    body.Label = label
    body.BaseFeature = raw
    if getattr(raw, "ViewObject", None) is not None:
        raw.ViewObject.Visibility = False
    return body, raw


def _step_has_pmi(step_file) -> bool:
    pmi_types = {"DIMENSIONAL_SIZE", "GEOMETRIC_TOLERANCE", "DATUM_FEATURE", "POSITION_TOLERANCE"}
    for sec in step_file.sections:
        for inst in sec.instances.values():
            for rec in inst.records:
                if rec.name in pmi_types:
                    return True
    return False


def import_step_into_document(doc, filename: str) -> dict:
    """Import ``filename`` (.step/.stp) seamlessly into ``doc`` with full parametric/PMI support."""
    path = str(Path(filename).resolve())
    step_file = p21.read(path)
    models, _notes = parametric.from_step(step_file)
    has_pmi = _step_has_pmi(step_file)

    report_lines: list[str] = []
    created_bodies = []
    has_parametric = bool(models)
    rec_summaries: list[str] = []

    if models:
        made, rep = parametric_fc.import_file(path, doc)
        created_bodies.extend(made)
        report_lines.append(rep)
    else:
        shape = Part.read(path)
        solids = list(shape.Solids)
        doc.openTransaction("Import STEP")
        try:
            if len(solids) == 1:
                stem = Path(path).stem
                body, _raw = wrap_solid_in_editable_body(doc, solids[0], stem, stem)
                created_bodies.append(body)
                plan = feature_rec_occt.analyze_shape(solids[0])
                rec_summaries.append(plan.summary_line())
                report_lines.append(
                    f"Opened {Path(path).name} as editable PartDesign Body '{body.Label}' "
                    f"(vol={solids[0].Volume:.3f} mm^3; recognized: {plan.summary_line()})"
                )
            elif len(solids) > 1:
                stem = Path(path).stem
                for idx, sol in enumerate(solids, start=1):
                    lbl = f"{stem}_{idx}"
                    body, _raw = wrap_solid_in_editable_body(doc, sol, lbl, lbl)
                    created_bodies.append(body)
                report_lines.append(
                    f"Opened multi-body STEP {Path(path).name}: {len(solids)} editable PartDesign Bodies"
                )
            else:
                obj = doc.addObject("Part::Feature", _safe_doc_name(path))
                obj.Label = Path(path).stem
                obj.Shape = shape
                created_bodies.append(obj)
                report_lines.append(
                    f"Opened surface/wire STEP {Path(path).name}: {len(shape.Faces)} face(s), {len(shape.Edges)} edge(s)"
                )
            doc.recompute()
            doc.commitTransaction()
        except Exception:
            doc.abortTransaction()
            raise

    if has_pmi:
        try:
            from . import pmi_step
            if hasattr(pmi_step, "import_step_pmi"):
                pmi_step.import_step_pmi(path, doc)
                report_lines.append("AP242 semantic PMI annotations imported.")
        except Exception as exc:
            report_lines.append(f"AP242 PMI present (automatic import skipped: {exc})")

    record_exchange_meta(
        doc,
        path,
        source_format="step",
        has_parametric=has_parametric,
        recognized_summary="; ".join(rec_summaries),
    )

    if getattr(App, "GuiUp", False):
        try:
            import FreeCADGui as Gui
            Gui.SendMsgToActiveView("ViewFit")
        except Exception:
            pass

    return {
        "path": path,
        "has_parametric": has_parametric,
        "has_pmi": has_pmi,
        "objects": created_bodies,
        "recognized": rec_summaries,
        "report": "\n".join(report_lines),
    }


def _primary_export_target(doc):
    """Choose the best active/visible parametric Body or solid feature in ``doc``."""
    bodies = [o for o in doc.Objects if o.TypeId == "PartDesign::Body"]
    visible_bodies = [b for b in bodies if getattr(b, "ViewObject", None) is None or b.ViewObject.Visibility]
    # Prefer a parametric Body with sketches/features over a raw BaseFeature body
    for b in reversed(visible_bodies or bodies):
        if any(getattr(c, "TypeId", "").startswith("Sketcher::") for c in getattr(b, "Group", [])):
            return b
    if visible_bodies:
        return visible_bodies[-1]
    if bodies:
        return bodies[-1]
    solids = [
        o for o in doc.Objects
        if o.Name != _META_OBJ
        and hasattr(o, "Shape")
        and not o.Shape.isNull()
        and o.Shape.Solids
        and (getattr(o, "ViewObject", None) is None or o.ViewObject.Visibility)
    ]
    return solids[-1] if solids else None


def default_step_save_path(doc) -> str:
    meta = get_exchange_meta(doc)
    if meta and meta["source_path"]:
        src = Path(meta["source_path"])
        if src.suffix.lower() in (".step", ".stp"):
            return str(src)
        return str(src.with_suffix(".step"))
    if getattr(doc, "FileName", ""):
        return str(Path(doc.FileName).with_suffix(".step"))
    return str(Path.home() / f"{doc.Label or 'part'}.step")


def save_back_step(doc, target_path: str | None = None, export_obj=None) -> tuple[str, str]:
    """Save ``doc`` cleanly to STEP (dual-model ISO 10303-42 + 55/108 when parametric, else B-rep).

    Writes atomically via a temporary file and verifies the output parses cleanly with ``p21.read``.
    """
    out_path = Path(target_path or default_step_save_path(doc)).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    target = export_obj or _primary_export_target(doc)
    if target is None:
        raise ValueError("Document has no solid body to export to STEP")

    doc.recompute()
    fd, tmp_name = tempfile.mkstemp(prefix=".nxstyle-step-", suffix=".step", dir=str(out_path.parent))
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        used_parametric = False
        rep_text = ""
        if target.TypeId == "PartDesign::Body" and any(
            getattr(c, "TypeId", "").startswith("PartDesign::") for c in getattr(target, "Group", [])
        ):
            try:
                rep_text = parametric_fc.export(target, str(tmp_path), brep=True)
                used_parametric = True
            except Exception:
                used_parametric = False
        if not used_parametric:
            Part.export([target], str(tmp_path))
            rep_text = (
                f"Exported {target.Label} as STEP B-rep (vol={target.Shape.Volume:.4f} mm^3) to {out_path.name}"
            )
        # Verify written STEP parses cleanly as ISO 10303-21 before replacing destination
        parsed = p21.read(str(tmp_path))
        inst_count = sum(len(s.instances) for s in parsed.sections)
        if inst_count == 0:
            raise ValueError("Generated STEP file contains zero entities")
        os.replace(str(tmp_path), str(out_path))
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise

    record_exchange_meta(doc, str(out_path), source_format="step", has_parametric=used_parametric)
    return str(out_path), f"{rep_text}\nVerified ISO 10303-21: {inst_count} entities written to {out_path}"


# ---------------------------------------------------------------------------
# FreeCAD File > Open / File > Import / File > Export hooks
# ---------------------------------------------------------------------------
def open(filename: str):  # noqa: A001
    if not os.path.isfile(filename):
        raise FileNotFoundError(filename)
    doc = App.newDocument(_safe_doc_name(filename))
    try:
        info = import_step_into_document(doc, filename)
    except Exception:
        App.closeDocument(doc.Name)
        raise
    App.Console.PrintMessage(info["report"] + "\n")
    return doc


def insert(filename: str, docname: str):
    doc = App.getDocument(docname) if docname in App.listDocuments() else App.newDocument(docname)
    info = import_step_into_document(doc, filename)
    App.Console.PrintMessage(info["report"] + "\n")
    return doc


def export(export_list, filename: str):
    target = export_list[0] if export_list else None
    doc = target.Document if target is not None else App.ActiveDocument
    _path, msg = save_back_step(doc, filename, export_obj=target)
    App.Console.PrintMessage(msg + "\n")
