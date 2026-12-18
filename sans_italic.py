#!/usr/bin/env python3
"""
FFWD Sans Italic: sans.py with set_italic() applied.

It loads its own copy of sans.py, so the upright and the italic can be built in
one process (vf.py does) without one changing the other.

    .venv/bin/python sans_italic.py             # static italics -> fonts/ttf + fonts/woff2
    .venv/bin/python sans_italic.py Regular     # just FFWDSans-Italic
"""
import importlib.util
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
_spec = importlib.util.spec_from_file_location("_ffwd_sans_italic", os.path.join(_HERE, "sans.py"))
_m = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_m)
_m.set_italic()


def __getattr__(name):      # everything else (make, ORDER, fea, PSNAME ...) from the italic copy
    return getattr(_m, name)


if __name__ == "__main__":
    _m.main(sys.argv[1:])
