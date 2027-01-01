#!/usr/bin/env python3
# Entry point for updater executable (console, отдельная утилита для серверов/агентов)
from mp3standardizer.core.selfupdate import run_updater_cli

if __name__ == '__main__':
    import sys
    sys.exit(run_updater_cli())
