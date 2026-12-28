# Real files for the NX, Parasolid and JT tests

All of them come from the National Institute of Standards and Technology (NIST), whose permission to use them is acknowledged with thanks. NIST does not endorse NX-Style.

| File | Source | Terms | What was changed |
|---|---|---|---|
| `hub.prt` | [Engineering Design Model Repository](https://github.com/usnistgov/engineering-design-models), `models/Unigraphics/hub.prt`; Unigraphics, Parasolid 11.0, OLE container | "a public-domain collection", NIST software terms in its `LICENSE.md` | A user name and a folder name were overwritten with others of the same length |
| `bottle.x_t` | The same repository, `models/Unigraphics/bottle.x_t`; Parasolid 9.0 text, 1997 | The same | The values of `MC_ID`, `USER` and `FILE` in the header were removed |
| `mtc-polycarb.partition.z` | [NIST MTC box assembly](https://www.nist.gov/ctl/smart-connected-systems-division/smart-connected-manufacturing-systems-group/mbe-pmi-0), `NIST mtc crada polycarb.prt`; Parasolid 33.0 | The page allows use of the CAD models without any restrictions | Only the Parasolid partition of the part, packed with zlib |
| `mtc-structure.bin` | The same assembly, `NIST mtc crada assembly.prt` | The same | Only the stream `FastLoad/Structure`, the component tree |
| `mtc-one-part.jt` | The same assembly, `NIST mtc crada assembly.jt`; JT 10.5 written by NX | The same | The whole scene graph, but the geometry of one part only (`polycarb`), under a new table of contents |

The numbers the tests expect:

- `hub.prt`: volume 38 799 753.3479 mm³, 23 faces, the same as FreeCAD measures on `Hub.x_t`, which the repository holds beside it.
- `mtc-structure.bin`: 36 components, whose positions are compared with those in `mtc-one-part.jt`.
- `mtc-polycarb.partition.z`: volume 17 025.6682 mm³ and 35 faces, the same as the exact geometry in the JT file; its finest facets give 0.2 % of difference at most.

Do not add files here without a source that allows it, and look into them for names, addresses and folders first.
