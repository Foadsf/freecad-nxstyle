# SPDX-License-Identifier: LGPL-2.1-or-later
"""NXOpen for FreeCAD, by NX-Style: journals written for Siemens NX run on FreeCAD's document.

    import NXOpen
    session = NXOpen.Session.GetSession()

An independent implementation of the names journals use. It contains nothing of Siemens', and it is not complete:
what is missing raises NXOpen.NXException with the name of what is missing. See the NXOpen page of the manual.
"""

from nxstyle.nxopen import facade as _facade

_facade.install()
globals().update(_facade.NAMES[""])
__getattr__ = _facade.lookup("")