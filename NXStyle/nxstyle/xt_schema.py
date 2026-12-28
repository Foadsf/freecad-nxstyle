# SPDX-License-Identifier: LGPL-2.1-or-later
"""Base record layout of Parasolid XT transmit files (no FreeCAD, no vendor file).

The layout is written from the record descriptions in the published "Parasolid XT
Format Reference" (UGS, October 2006).  It is this project's own table of format
facts; no Siemens ``.sch_txt`` file is copied, bundled or needed.

An XT file from Parasolid V14 or later describes, inside the file itself, every
difference between its records and base schema 13006.  This table is therefore
enough to read files from any later release.  Files written before V14 carry no
such description and are read with the same table when their records fit it; a
record that does not fit stops the decoder, it is never guessed.

Line format: ``type NAME [*]: field=code ...``.  ``*`` marks a record whose last
field has a variable length.  The reference's table of node numbers swaps the two
helix records: in real files 163 is the surface form and 184 the curve form (checked
on threaded NX parts, where the surface data points at 163).  Codes: ``d`` int, ``n`` short, ``u`` byte, ``c``
char, ``l`` logical, ``f`` double, ``v`` vector, ``i`` interval, ``h`` hvec
position, ``w`` unicode, ``t`` tag, ``p`` pointer; ``p2`` is an array of two
pointers and ``f*`` the variable-length field.
"""

from __future__ import annotations

from functools import lru_cache

BASE_SCHEMA = 13006

_CURVE = "node_id=d attributes_groups=p owner=p next=p previous=p geometric_owner=p sense=c"
_SURF = _CURVE

_LAYOUT = f"""
10 ASSEMBLY: highest_node_id=d attributes_groups=p attribute_chains=p list=p surface=p curve=p point=p key=p res_size=f res_linear=f ref_instance=p next=p previous=p state=u owner=p type=u sub_instance=p
11 INSTANCE: node_id=d attributes_groups=p type=u part=p transform=p assembly=p next_in_part=p prev_in_part=p next_of_part=p prev_of_part=p
12 BODY: highest_node_id=d attributes_groups=p attribute_chains=p surface=p curve=p point=p key=p res_size=f res_linear=f ref_instance=p next=p previous=p state=u owner=p body_type=u nom_geom_state=u shell=p boundary_surface=p boundary_curve=p boundary_point=p region=p edge=p vertex=p
13 SHELL: node_id=d attributes_groups=p body=p next=p face=p edge=p vertex=p region=p front_face=p
14 FACE: node_id=d attributes_groups=p tolerance=f next=p previous=p loop=p shell=p surface=p sense=c next_on_surface=p previous_on_surface=p next_front=p previous_front=p front_shell=p
15 LOOP: node_id=d attributes_groups=p halfedge=p face=p next=p
16 EDGE: node_id=d attributes_groups=p tolerance=f halfedge=p previous=p next=p curve=p next_on_curve=p previous_on_curve=p owner=p
17 HALFEDGE: attributes_groups=p loop=p forward=p backward=p vertex=p other=p edge=p curve=p next_at_vx=p sense=c
18 VERTEX: node_id=d attributes_groups=p halfedge=p previous=p next=p point=p tolerance=f owner=p
19 REGION: node_id=d attributes_groups=p body=p next=p previous=p shell=p type=c
29 POINT: node_id=d attributes_groups=p owner=p next=p previous=p pvec=v
30 LINE: {_CURVE} pvec=v direction=v
31 CIRCLE: {_CURVE} centre=v normal=v x_axis=v radius=f
32 ELLIPSE: {_CURVE} centre=v normal=v x_axis=v major_radius=f minor_radius=f
38 INTERSECTION: {_CURVE} surface=p2 chart=p start=p end=p
40 CHART*: base_parameter=f base_scale=f chart_count=d chordal_error=f angular_error=f parameter_error=f2 hvec=h*
41 LIMIT*: type=c hvec=h*
45 BSPLINE_VERTICES*: vertices=f*
50 PLANE: {_SURF} pvec=v normal=v x_axis=v
51 CYLINDER: {_SURF} pvec=v axis=v radius=f x_axis=v
52 CONE: {_SURF} pvec=v axis=v radius=f sin_half_angle=f cos_half_angle=f x_axis=v
53 SPHERE: {_SURF} centre=v radius=f axis=v x_axis=v
54 TORUS: {_SURF} centre=v axis=v major_radius=f minor_radius=f x_axis=v
56 BLENDED_EDGE: {_SURF} blend_type=c surface=p2 spine=p range=f2 thumb_weight=f2 boundary=p2 start=p end=p
59 BLEND_BOUND: {_SURF} boundary=n blend=p
60 OFFSET_SURF: {_SURF} check=c true_offset=l surface=p offset=f scale=f
67 SWEPT_SURF: {_SURF} section=p sweep=v scale=f
68 SPUN_SURF: {_SURF} profile=p base=v axis=v start=v end=v start_param=f end_param=f x_axis=v scale=f
70 LIST: node_id=d owner=p next=p previous=p list_type=d list_length=d block_length=d size_of_entry=d list_block=p finger_block=p finger_index=d notransmit=l
74 POINTER_LIS_BLOCK*: n_entries=d next_block=p entries=p*
79 ATT_DEF_ID*: string=c*
80 ATTRIB_DEF*: next=p identifier=p type_id=d actions=u8 field_names=p legal_owners=l14 fields=u*
81 ATTRIBUTE*: node_id=d definition=p owner=p next=p previous=p next_of_type=p previous_of_type=p fields=p*
82 INT_VALUES*: values=d*
83 REAL_VALUES*: values=f*
84 CHAR_VALUES*: values=c*
85 POINT_VALUES*: values=v*
86 VECTOR_VALUES*: values=v*
87 AXIS_VALUES*: values=v*
88 TAG_VALUES*: values=t*
89 DIRECTION_VALUES*: values=v*
90 GROUP: node_id=d attributes_groups=p owner=p next=p previous=p type=u first_member=p
91 MEMBER_OF_GROUP: dummy_node_id=d owning_group=p owner=p next=p previous=p next_member=p previous_member=p
98 UNICODE_VALUES*: values=w*
99 FIELD_NAMES*: names=p*
100 TRANSFORM: node_id=d owner=p next=p previous=p rotation_matrix=f9 translation_vector=v scale=f flag=d perspective_vector=v
101 WORLD: assembly=p attribute=p body=p transform=p surface=p curve=p point=p alive=l attrib_def=p highest_id=d current_id=d
102 KEY*: string=c*
120 PE_SURF*: {_SURF} type=c data=p tf=p internal_geom=p*
121 INT_PE_DATA: geom_type=d real_array=p int_array=p
122 EXT_PE_DATA: key=p real_array=p int_array=p
124 B_SURFACE: {_SURF} nurbs=p data=p
125 SURFACE_DATA: original_uint=i original_vint=i extended_uint=i extended_vint=i self_int=u original_u_start=c original_u_end=c original_v_start=c original_v_end=c extended_u_start=c extended_u_end=c extended_v_start=c extended_v_end=c analytic_form_type=c swept_form_type=c spun_form_type=c blend_form_type=c analytic_form=p swept_form=p spun_form=p blend_form=p
126 NURBS_SURF: u_periodic=l v_periodic=l u_degree=n v_degree=n n_u_vertices=d n_v_vertices=d u_knot_type=u v_knot_type=u n_u_knots=d n_v_knots=d rational=l u_closed=l v_closed=l surface_form=u vertex_dim=n bspline_vertices=p u_knot_mult=p v_knot_mult=p u_knots=p v_knots=p
127 KNOT_MULT*: mult=n*
128 KNOT_SET*: knots=f*
130 PE_CURVE*: {_CURVE} type=c data=p tf=p internal_geom=p*
133 TRIMMED_CURVE: {_CURVE} basis_curve=p point_1=v point_2=v parm_1=f parm_2=f
134 B_CURVE: {_CURVE} nurbs=p data=p
135 CURVE_DATA: self_int=u analytic_form=p
136 NURBS_CURVE: degree=n n_vertices=d vertex_dim=n n_knots=d knot_type=u periodic=l closed=l rational=l curve_form=u bspline_vertices=p knot_mult=p knots=p
137 SP_CURVE: {_CURVE} surface=p b_curve=p original=p tolerance_to_original=f
141 GEOMETRIC_OWNER: owner=p next=p previous=p shared_geometry=p
163 HELIX_SU_FORM: axis_pt=v axis_dir=v hand=c turns=i pitch=f gap=f tol=f
184 HELIX_CU_FORM: axis_pt=v axis_dir=v point=v hand=c turns=i pitch=f tol=f
"""


def _fields(body: str) -> tuple:
    from .xt_core import Field

    out = []
    for item in body.split():
        name, code = item.split("=")
        out.append(Field(name, code[0], 1 if code[1:] == "*" else int(code[1:] or 0)))
    return tuple(out)


@lru_cache(maxsize=1)
def base_layouts() -> dict:
    """``{record type: (name, fields)}`` of schema 13006."""
    out = {}
    for line in _LAYOUT.strip().splitlines():
        head, _, body = line.partition(": ")
        number, name = head.split(" ", 1)
        fields = _fields(body)
        if name.endswith("*") != any(f.elements == 1 for f in fields):
            raise AssertionError(f"the layout of {name} disagrees with its variable mark")
        out[int(number)] = (name.rstrip("*"), fields)
    return out


# What changed after 13006, for writers that name a later schema and do not describe it (Onshape
# does).  Taken from files of schemas 19008 to 35102 that do describe themselves: the number is
# the lowest schema where the layout was seen, or 30100 where an undescribed file shows it.
_BODY_TAIL = "index_map_offset=d index_map=p node_id_index_map=p schema_embedding_map=p"
_BODY_HEAD = "highest_node_id=d attributes_groups=p attribute_chains=p"
_BODY_MID = ("key=p res_size=f res_linear=f ref_instance=p next=p previous=p state=u owner=p body_type=u "
             "nom_geom_state=u shell=p")
_BOUNDS = "boundary_surface=p boundary_curve=p boundary_point=p"
_ENDS = "region=p edge=p vertex=p"
_LATER = (
    (19008, 12, "BODY", f"{_BODY_HEAD} surface=p curve=p point=p {_BODY_MID} {_BOUNDS} {_ENDS} {_BODY_TAIL}"),
    (25001, 12, "BODY", f"{_BODY_HEAD} surface=p curve=p point=p {_BODY_MID} {_BOUNDS} {_ENDS} {_BODY_TAIL} "
                        "child=p lowest_node_id=d"),
    (26105, 12, "BODY", f"{_BODY_HEAD} surface=p curve=p point=p {_BODY_MID} {_BOUNDS} boundary_mesh=p {_ENDS} "
                        f"{_BODY_TAIL} child=p lowest_node_id=d"),
    (30100, 12, "BODY", f"{_BODY_HEAD} surface=p curve=p point=p mesh=p polyline=p {_BODY_MID} {_BOUNDS} "
                        f"boundary_mesh=p boundary_polyline=p {_ENDS} {_BODY_TAIL} child=p lowest_node_id=d "
                        "mesh_offset_data=p"),
    (33103, 12, "BODY", f"{_BODY_HEAD} lattice=p surface=p curve=p point=p mesh=p polyline=p {_BODY_MID} {_BOUNDS} "
                        f"boundary_mesh=p boundary_polyline=p {_ENDS} {_BODY_TAIL} child=p lowest_node_id=d "
                        "mesh_offset_data=p"),
    (34001, 12, "BODY", f"{_BODY_HEAD} lattice=p surface=p curve=p point=p mesh=p polyline=p {_BODY_MID} "
                        f"boundary_lattice=p {_BOUNDS} boundary_mesh=p boundary_polyline=p {_ENDS} {_BODY_TAIL} "
                        "child=p lowest_node_id=d mesh_offset_data=p"),
    (25001, 19, "REGION", "node_id=d attributes_groups=p body=p next=p previous=p shell=p type=c owner=p"),
    (34001, 19, "REGION", "node_id=d attributes_groups=p body=p next=p previous=p shell=p frame=p type=c owner=p"),
    (30100, 38, "INTERSECTION", f"{_CURVE} surface=p2 chart=p start=p end=p intersection_data=p"),
    (30100, 41, "LIMIT", "type=c term_use=c hvec=h*"),
    (19008, 70, "LIST", "node_id=d list_type=u notransmit=l owner=p next=p previous=p list_length=d block_length=d "
                        "finger_index=d finger_block=p list_block=p"),
    (19008, 74, "POINTER_LIS_BLOCK", "n_entries=d index_map_offset=d next_block=p entries=p*"),
    (34001, 80, "ATTRIB_DEF", "next=p identifier=p type_id=d actions=u8 field_names=p legal_owners=l16 fields=u*"),
    (33103, 100, "TRANSFORM", "node_id=d owner=p next=p previous=p rotation_matrix=f9 translation_vector=v scale=f "
                              "flag=d perspective_vector=v precision=p"),
    (30100, 204, "INTERSECTION_DATA", "uv_type=u values=f*"),
)

# What is different before 13006.  Worked out from published NIST models, Unigraphics parts among
# them, written by Parasolid 5 to 11; the name of each set is the last schema it was seen in.
_OLD_CURVE_DATA = (135, "CURVE_DATA", "self_int=u")
_OLD_LIST = (70, "LIST", "node_id=d owner=p next=p previous=p list_type=d list_length=d block_length=d size_of_entry=d "
                         "list_block=p finger_block=p finger_index=d")
_OLD_HALFEDGE = (17, "HALFEDGE", "loop=p forward=p backward=p vertex=p other=p edge=p curve=p next_at_vx=p sense=c")
_OLD_ATTRIB_DEF = (80, "ATTRIB_DEF", "next=p identifier=p type_id=d actions=u8 legal_owners=l13 fields=u*")
_OLD_BODY = ("highest_node_id=d attributes_groups=p attribute_chains=p surface=p curve=p point=p key=p res_size=f "
             "res_linear=f ref_instance=p next=p previous=p state=u {owner}body_type=u shell=p "
             + f"{_BOUNDS} {_ENDS}")
_V11004 = (_OLD_CURVE_DATA, (80, "ATTRIB_DEF", "next=p identifier=p type_id=d actions=u8 legal_owners=l14 fields=u*"))
_V10004 = (_OLD_CURVE_DATA, _OLD_HALFEDGE, _OLD_ATTRIB_DEF)
_V9008 = (*_V10004, (12, "BODY", _OLD_BODY.replace("{owner}", "owner=p ")))
_V9003 = (*_V9008, _OLD_LIST)
_V7007 = (*_V10004, _OLD_LIST, (12, "BODY", _OLD_BODY.replace("{owner}", "")))
_V5 = (
    (12, "BODY", "highest_node_id=d attributes_groups=p attribute_chains=p surface=p curve=p point=p res_size=f "
                 f"res_linear=f key=p state=u owner=p next=p previous=p body_type=u shell=p {_BOUNDS}"),
    (13, "SHELL", "node_id=d attributes_groups=p body=p next=p face=p edge=p vertex=p"),
    (14, "FACE", "node_id=d attributes_groups=p next=p previous=p loop=p shell=p surface=p sense=c tolerance=f "
                 "next_on_surface=p previous_on_surface=p"),
    (16, "EDGE", "node_id=d attributes_groups=p halfedge=p previous=p next=p curve=p tolerance=f next_on_curve=p "
                 "previous_on_curve=p"),
    (17, "HALFEDGE", "loop=p forward=p backward=p vertex=p other=p edge=p curve=p"),
    (18, "VERTEX", "node_id=d attributes_groups=p halfedge=p previous=p next=p point=p tolerance=f"),
    (40, "CHART", "base_parameter=f chart_count=d chordal_error=f angular_error=f parameter_error=f2 hvec=h*"),
    _OLD_LIST,
    (80, "ATTRIB_DEF", "next=p type_id=d identifier=p actions=u8 legal_owners=l12 fields=u*"),
)
_V5059 = (*_V5, _OLD_CURVE_DATA)


def _with(changes) -> dict:
    out = dict(base_layouts())
    for number, name, body in changes:
        out[number] = (name, _fields(body))
    return out


def candidates(schema: int) -> list[dict]:
    """Layouts to try for a file of ``schema`` that does not describe its records, best first.

    A candidate counts only if the whole stream reads and its references fit (``xt_core``).
    """
    if schema >= 14000:
        later = [(n, name, body) for lowest, n, name, body in _LATER if lowest <= schema]
        plain = [c for c in later if c[0] not in (38, 41, 204)]
        return [_with(later), _with(plain)] if len(plain) != len(later) else [_with(later)]
    if schema < 5000:
        return []
    order = (_V5, _V5059) if schema < 6000 else (_V7007, _V9003) if schema < 9000 else (_V9008, _V9003) if schema < 10000 \
        else (_V10004, _V11004) if schema < 11000 else (_V11004, _V10004, ()) if schema < 12000 else ((), _V11004)
    return [_with(c) for c in order]
