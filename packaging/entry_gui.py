"""EXE entry point: mp3std_gui.exe."""
import sys

from mp3standardizer.ui.pipeline_app import run_gui

if __name__ == '__main__':
    run_gui(check_updates=True, paths=sys.argv[1:])
