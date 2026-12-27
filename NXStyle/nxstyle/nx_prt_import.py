# SPDX-License-Identifier: LGPL-2.1-or-later
"""Native FreeCAD file-import handler for Siemens NX (.prt) and Parasolid (.x_b/.x_t).

Registered by ``NXStyle/Init.py`` via ``FreeCAD.addImportType`` so ``File > Open``,
``File > Import``, drag-and-drop, and ``launch_nx.py part.prt`` open NX parts natively.
"""

from __future__ import annotations

import os
from pathlib import Path
import re

import FreeCAD as App

from . import config, nx_prt_core as core, nx_prt_occt as occt


def _safe_doc_name(path: str) -> str:
    stem = Path(path).stem
    clean = re.sub(r"[^A-Za-z0-9_]", "_", stem)
    if not clean or clean[0].isdigit():
        clean = "NX_" + clean
    return clean


def _schema_dir() -> str | None:
    try:
        val = config.get().get("nx_prt_schema_dir", "")
        return val.strip() if isinstance(val, str) and val.strip() else None
    except Exception:
        return None


def _profile_dir() -> str | None:
    try:
        return config.profile_dir()
    except Exception:
        return None


def format_probe_report(probe: core.ProbeResult) -> str:
    lines = [
        f"File: {Path(probe.file_path).name}",
        f"Format: {probe.container_format} ({probe.evidence_level})",
        f"Size: {probe.file_size:,} bytes",
        f"SHA-256: {probe.sha256[:16]}...",
        f"Payloads: {probe.payload_count} total, {probe.convertible_payload_count} convertible",
    ]
    if probe.header_metadata:
        lines.append("")
        lines.append("Parasolid header metadata:")
        for key in ("SCH", "MOD", "APPL", "DATE", "FILE", "USER", "OS"):
            if key in probe.header_metadata:
                lines.append(f"  {key}: {probe.header_metadata[key]}")
    if probe.payload_summary:
        lines.append("")
        lines.append("Streams:")
        for item in probe.payload_summary:
            extra = f" schema={item.schema_text}" if item.schema_text else ""
            lines.append(
                f"  [{item.index}] offset={item.offset} class={item.payload_class} "
                f"comp={item.compressed_length} B raw={item.decompressed_length} B{extra}"
            )
    if probe.recommendation:
        lines.append("")
        lines.append(probe.recommendation)
    return "\n".join(lines)


def format_import_report(probe: core.ProbeResult, solids: list[tuple[str, object, dict]]) -> str:
    lines = [
        f"Imported {Path(probe.file_path).name} ({probe.container_format})",
        f"Bodies built: {len(solids)}",
    ]
    for label, _solid, rep in solids:
        bb = rep["bbox_mm"]
        lines.append(
            f"  {label}: {rep['faces']} faces, {rep['edges']} edges, {rep['vertices']} vertices | "
            f"vol={rep['volume_mm3']:.3f} mm^3 | area={rep['area_mm2']:.3f} mm^2 | "
            f"bbox={bb[0]:.2f} x {bb[1]:.2f} x {bb[2]:.2f} mm"
        )
    return "\n".join(lines)


def _attach_metadata(obj, filename: str, probe: core.ProbeResult, rep: dict) -> None:
    meta_props = (
        ("NXSourceFile", "App::PropertyString", "NX Import", Path(filename).name),
        ("NXContainerFormat", "App::PropertyString", "NX Import", probe.container_format),
        ("NXSchema", "App::PropertyString", "NX Import", rep.get("schema", "")),
        ("NXModeller", "App::PropertyString", "NX Import", rep.get("modeller", "")),
    )
    for prop_name, prop_type, group, value in meta_props:
        if not hasattr(obj, prop_name):
            obj.addProperty(prop_type, prop_name, group, f"Imported {prop_name}")
        setattr(obj, prop_name, str(value))


def import_into_document(
    doc,
    filename: str,
    schema_path: str | None = None,
) -> tuple[core.ProbeResult, list[tuple[str, object, dict]]]:
    """Decode ``filename`` and add its validated B-rep solids into ``doc`` as editable Bodies."""
    from . import feature_rec_occt, step_import

    probe, solids = occt.decode_file_to_solids(
        filename,
        schema_path=schema_path or _schema_dir(),
        profile_dir=_profile_dir(),
    )
    summaries: list[str] = []
    doc.openTransaction("Import NX Part")
    try:
        for label, solid, rep in solids:
            safe = re.sub(r"[^A-Za-z0-9_]", "_", label) or "NXBody"
            body, raw = step_import.wrap_solid_in_editable_body(doc, solid, label, safe)
            _attach_metadata(raw, filename, probe, rep)
            _attach_metadata(body, filename, probe, rep)
            try:
                plan = feature_rec_occt.analyze_shape(solid)
                rep["recognized"] = plan.summary_line()
                summaries.append(plan.summary_line())
            except Exception:
                pass
        step_import.record_exchange_meta(
            doc,
            filename,
            source_format=probe.container_format.lower(),
            has_parametric=False,
            recognized_summary="; ".join(summaries),
        )
        doc.recompute()
        doc.commitTransaction()
    except Exception:
        doc.abortTransaction()
        raise
    if getattr(App, "GuiUp", False):
        try:
            import FreeCADGui as Gui
            Gui.SendMsgToActiveView("ViewFit")
        except Exception:
            pass
    return probe, solids


def _prompt_schema_if_gui(filename: str, err: core.SchemaNotFoundError) -> str | None:
    if not getattr(App, "GuiUp", False):
        return None
    try:
        from . import nx_prt_ui
        return nx_prt_ui.ask_schema_path(filename, err)
    except Exception:
        return None


def insert(filename: str, docname: str, schema_path: str | None = None):
    """FreeCAD import hook: insert solids from ``filename`` into ``docname``."""
    doc = App.getDocument(docname) if docname in App.listDocuments() else App.newDocument(docname)
    try:
        probe, solids = import_into_document(doc, filename, schema_path=schema_path)
    except core.SchemaNotFoundError as err:
        chosen = _prompt_schema_if_gui(filename, err)
        if not chosen:
            raise
        probe, solids = import_into_document(doc, filename, schema_path=chosen)
    report = format_import_report(probe, solids)
    App.Console.PrintMessage(report + "\n")
    return doc


def open(filename: str, schema_path: str | None = None):  # noqa: A001  (FreeCAD hook name)
    """FreeCAD open hook: create a new document and import ``filename`` into it."""
    if not os.path.isfile(filename):
        raise FileNotFoundError(filename)
    doc = App.newDocument(_safe_doc_name(filename))
    try:
        probe, solids = import_into_document(doc, filename, schema_path=schema_path)
    except core.SchemaNotFoundError as err:
        chosen = _prompt_schema_if_gui(filename, err)
        if not chosen:
            App.closeDocument(doc.Name)
            raise
        probe, solids = import_into_document(doc, filename, schema_path=chosen)
    except Exception:
        App.closeDocument(doc.Name)
        raise
    report = format_import_report(probe, solids)
    App.Console.PrintMessage(report + "\n")
    return doc
