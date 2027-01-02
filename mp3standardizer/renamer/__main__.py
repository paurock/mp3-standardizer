# -*- coding: utf-8 -*-
"""Run the command line: python -m mp3standardizer.renamer ..."""
import sys

from .cli import main

if __name__ == '__main__':
    sys.exit(main())
