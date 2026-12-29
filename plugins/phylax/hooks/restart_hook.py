#!/usr/bin/env python3
"""The command of the restart_on_update hook; stale_restart.py does the work.

It runs before every prompt. Python compiles the script that it runs on every start, but caches the
bytecode of a module that it imports, so the work is in a module. Runs on the system python3, so
it stays compatible with 3.9.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import stale_restart

if __name__ == "__main__":
    sys.exit(stale_restart.main(sys.argv))
