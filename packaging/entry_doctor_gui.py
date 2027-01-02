"""EXE entry point: mp3doctor_gui.exe."""
from mp3standardizer.ui.doctor_app import run_gui

if __name__ == '__main__':
    run_gui(check_updates=True)
