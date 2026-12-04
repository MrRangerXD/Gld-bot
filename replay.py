#!/usr/bin/env python3
"""Re-parse an old terminal log and save the accounts from it."""
import atexit
import sys
import save_hook

if len(sys.argv) < 2:
    raise SystemExit("usage: python replay.py <logfile>")

save_hook.install()
atexit.register(save_hook.finish)

data = None
for enc in ("utf-8", "utf-8-sig", "cp1252"):
    try:
        data = open(sys.argv[1], encoding=enc, errors="replace").read()
        break
    except OSError:
        continue

if data is None:
    raise SystemExit("log file read nahi hua")

save_hook._parser.feed(data)
save_hook.finish()