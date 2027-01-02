#!/usr/bin/env python3
# Entry point for the updater executable (console, a separate utility for servers/agents)
from mp3standardizer.core.selfupdate import run_updater_cli

if __name__ == '__main__':
    import sys
    sys.exit(run_updater_cli())
