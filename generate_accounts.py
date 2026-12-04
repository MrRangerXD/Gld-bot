#!/usr/bin/env python3
"""Launch the account generator from the compiled BR module."""
import atexit
import os
os.environ.setdefault('PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION', 'python')
from midx_guard import verify
verify()
import google_dns
google_dns.install()
import save_hook

save_hook.install()
atexit.register(save_hook.finish)

from br_engine import generate_accounts_interactive

try:
    made = generate_accounts_interactive()
    if isinstance(made, (list, tuple)) and save_hook._parser:
        for rec in made:
            if isinstance(rec, dict):
                save_hook._parser._emit(rec)
    save_hook.finish()
except KeyboardInterrupt:
    save_hook.finish()
    raise

print('\n  Done. Check the results above.')