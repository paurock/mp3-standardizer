"""EXE entry point: mp3renamer_gui.exe."""
import sys

from mp3standardizer.renamer.app import run_gui

if __name__ == '__main__':
    run_gui(next(iter(sys.argv[1:]), ''), check_updates=True)
