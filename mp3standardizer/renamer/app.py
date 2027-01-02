# -*- coding: utf-8 -*-
"""Window of the standalone renamer."""
from ..core import product
from ..ui.standardizer_app import run_gui as _run_window


def run_gui(initial_folder='', check_updates=False):
    product.activate(product.RENAMER)
    _run_window(initial_folder, check_updates=check_updates)
