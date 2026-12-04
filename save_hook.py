"""Stdout tee + account parser/saver for Gld-bot.

Compiled modules can't be patched, so we watch what the generator prints and
persist each account the moment its block completes. Append-only, crash-safe,
deduped by UID across runs.
"""
from __future__ import annotations

import json
import os
import re
import sys
import threading
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUT = Path(os.environ.get("GLD_OUT_DIR") or (ROOT / "ACCOUNTS"))
RARE = Path(os.environ.get("GLD_RARE_DIR") or (ROOT / "RARE ACCOUNTS"))
COUP = Path(os.environ.get("GLD_COUPLES_DIR") or (ROOT / "COUPLES ACCOUNTS"))

ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
RE_REG = re.compile(r"Registration\s+(\d+)\s*/\s*(\d+)")
RE_NAME = re.compile(r"Name:\s*(.+)")
RE_UID = re.compile(r"\bUID:\s*(\d+)")
RE_AID = re.compile(r"Account\s*ID:\s*(\d+)")
RE_PW = re.compile(r"Password:\s*(\S+)")
RE_RG = re.compile(r"Region:\s*([A-Za-z]{2,})")
RARE_MARK = "RARE ACCOUNT FOUND"
COUPLE_MARK = "COUPLES ACCOUNT FOUND"

_lock = threading.Lock()


class _Store:
    def __init__(self):
        for d in (OUT, RARE, COUP):
            d.mkdir(parents=True, exist_ok=True)
        self.seen = set()
        self.saved = 0
        self.rare = 0
        self.couples = 0
        self._fh = (OUT / "accounts.jsonl").open("a", encoding="utf-8")
        self._txt = (OUT / "accounts.txt").open("a", encoding="utf-8")
        self._rrare = (RARE / "rare.jsonl").open("a", encoding="utf-8")
        self._rcoup = (COUP / "couples.json").open("a", encoding="utf-8")
        p = OUT / "accounts.jsonl"
        if p.stat().st_size:
            for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
                try:
                    self.seen.add(str(json.loads(line)["uid"]))
                except Exception:
                    pass

    def save(self, rec: dict) -> str:
        """Returns 'new' or 'dup'."""
        uid = rec.get("uid")
        if not uid:
            return "dup"
        rec.setdefault("date_created", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
        if uid in self.seen:
            return "dup"
        self.seen.add(uid)
        with _lock:
            self._fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            self._fh.flush()
            os.fsync(self._fh.fileno())
            self._txt.write("{uid}:{password}:{account_id}:{name}:{region}\n".format(
                uid=uid, password=rec.get("password", ""),
                account_id=rec.get("account_id", ""),
                name=rec.get("name", ""), region=rec.get("region", "")))
            self._txt.flush()
        self.saved += 1
        return "new"

    def save_rare(self, rec: dict) -> None:
        with _lock:
            self._rrare.write(json.dumps(rec, ensure_ascii=False) + "\n")
            self._rrare.flush()
        self.rare += 1

    def save_couple(self, pair: list) -> None:
        with _lock:
            self._rcoup.write(json.dumps({"accounts": pair}, ensure_ascii=False) + "\n")
            self._rcoup.flush()
        self.couples += 1

    def close(self):
        for f in (self._fh, self._txt, self._rrare, self._rcoup):
            try:
                f.close()
            except Exception:
                pass


class _Parser:
    def __init__(self, store: _Store):
        self.store = store
        self.buf = ""
        self.name = None
        self.cur = None
        self.ready = []
        self.rare_flag = False
        self.couple_buf = []
        self.couple_flag = False

    def feed(self, chunk: str) -> None:
        self.buf += ANSI.sub("", chunk)
        while "\n" in self.buf:
            line, self.buf = self.buf.split("\n", 1)
            self._line(line)

    def _line(self, raw: str) -> None:
        line = raw.strip()
        if not line:
            return

        if RARE_MARK in line:
            self.rare_flag = True
            return
        if COUPLE_MARK in line:
            self.couple_flag = True
            self.couple_buf = []
            return

        if RE_REG.search(line):
            self.flush_ready()
            self.name = None
            return

        m = RE_NAME.search(line)
        if m:
            self.name = m.group(1).strip()
            return

        m = RE_UID.search(line)
        if m:
            self.flush_ready()
            self.cur = {"uid": m.group(1), "name": self.name or "",
                        "password": None, "account_id": None, "region": None,
                        "thread_id": None}
            self.name = None
            return

        m = RE_AID.search(line)
        if m and self.cur:
            self.cur["account_id"] = m.group(1)
            self._maybe_complete()
            return

        m = RE_PW.search(line)
        if m and self.cur:
            self.cur["password"] = m.group(1).strip()
            self._maybe_complete()
            return

        m = RE_RG.search(line)
        if m and self.cur:
            self.cur["region"] = m.group(1).upper()
            if self.cur in self.ready:
                self.ready.remove(self.cur)
                self._emit(self.cur)

    def _maybe_complete(self) -> None:
        c = self.cur
        if c and c["password"] and c["account_id"] and c not in self.ready:
            self.ready.append(c)

    def flush_ready(self, keep_last: bool = True) -> None:
        items = list(self.ready[:-1] if (keep_last and len(self.ready) > 1) else self.ready)
        for rec in items:
            if rec in self.ready:
                self.ready.remove(rec)
            self._emit(rec)

    def _emit(self, rec: dict) -> None:
        out = dict(rec)
        self.store.save(out)

        if self.couple_flag:
            self.couple_buf.append(out)
            if len(self.couple_buf) >= 2:
                self.store.save_couple(self.couple_buf)
                self.couple_flag = False
                self.couple_buf = []
            return

        if self.rare_flag:
            self.rare_flag = False
            self.store.save_rare(out)

    def finish(self) -> None:
        self.flush_ready(keep_last=False)
        if len(self.couple_buf) == 2:
            self.store.save_couple(self.couple_buf)
            self.couple_buf = []


class _Tee:
    def __init__(self, real, parser):
        self.real = real
        self.parser = parser

    def write(self, s):
        try:
            self.real.write(s)
        except Exception:
            pass
        try:
            self.parser.feed(s)
        except Exception:
            pass
        return len(s)

    def flush(self):
        try:
            self.real.flush()
        except Exception:
            pass

    def __getattr__(self, k):
        return getattr(self.real, k)


_store = None
_parser = None
_orig = None
_done = False


def install() -> None:
    global _store, _parser, _orig
    if _parser is not None:
        return
    _store = _Store()
    _parser = _Parser(_store)
    _orig = sys.stdout
    sys.stdout = _Tee(_orig, _parser)


def finish() -> None:
    global _parser, _done
    if _parser is None or _done:
        return
    _done = True
    try:
        _parser.finish()
    finally:
        sys.stdout = _orig
        _parser = None
        print("\n  Saved: {s} accounts | rare: {r} | couples: {c}".format(
            s=_store.saved, r=_store.rare, c=_store.couples))
        print("  Folder: " + str(OUT))
        _store.close()