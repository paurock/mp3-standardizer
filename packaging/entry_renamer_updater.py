"""EXE entry point: mp3renamer_updater.exe."""
from mp3standardizer.core import product
from mp3standardizer.core.selfupdate import run_updater_cli

if __name__ == '__main__':
    product.activate(product.RENAMER)
    raise SystemExit(run_updater_cli())
