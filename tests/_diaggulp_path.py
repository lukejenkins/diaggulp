# SPDX-License-Identifier: Apache-2.0
"""Where ``diaggulp.py`` is, for the tests that load it by file path.

Several diaggulp tests load the module under a private name
(``spec_from_file_location("diaggulp_4270", …)``) so each test file gets its
own instance to monkeypatch. They used to build the path by hand, as
``<tests>/../diaggulp.py``. That file is there in (``tools/``) and in a
carve clone (the carve root). It is not there when the carve is pip-installed
and its ``tests/`` run on their own against that install, so those tests failed
collection instead of measuring the installed module.

``DIAGGULP_PY`` is the file beside the tests when one is there, else the
installed module's file. The private-name isolation is unchanged: callers still
load that file under their own module name.
"""
from __future__ import annotations

import importlib.util
import os

__all__ = ["DIAGGULP_PY", "diaggulp_path"]


def diaggulp_path() -> str:
    """The diaggulp.py the tests should measure: the tree's, else the install's."""
    here = os.path.dirname(os.path.abspath(__file__))
    tree = os.path.normpath(os.path.join(here, "..", "diaggulp.py"))
    if os.path.isfile(tree):
        return tree
    spec = importlib.util.find_spec("diaggulp")
    if spec is None or not spec.origin or not os.path.isfile(spec.origin):
        raise ModuleNotFoundError(
            f"diaggulp: no {tree} beside the tests, and no installed diaggulp",
            name="diaggulp")
    return spec.origin


DIAGGULP_PY = diaggulp_path()
