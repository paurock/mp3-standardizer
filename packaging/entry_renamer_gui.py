"""EXE entry point: mp3renamer_gui.exe."""
from mp3standardizer.renamer.app import run_gui

if __name__ == '__main__':
    run_gui(check_updates=True)
