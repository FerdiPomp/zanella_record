"""Catalogo persistente; non elimina mai automaticamente le clip salvate."""
from __future__ import annotations

import os
import sqlite3
import time
import uuid
from pathlib import Path


class Catalog:
    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        self.temp = self.root / "temporary"
        self.saved = self.root / "clips"
        self.temp.mkdir(parents=True, exist_ok=True)
        self.saved.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.root / "catalog.sqlite3", timeout=30, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA busy_timeout=30000")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS segments (
              id TEXT PRIMARY KEY, path TEXT NOT NULL, start REAL NOT NULL,
              end REAL, state TEXT NOT NULL, size INTEGER DEFAULT 0,
              reason TEXT DEFAULT '', created REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS windows (
              id INTEGER PRIMARY KEY, start REAL NOT NULL, end REAL NOT NULL, reason TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS status (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        """)

    def close(self):
        self.db.close()

    def status(self, key: str, value: str):
        self.db.execute("INSERT INTO status VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))

    def statuses(self) -> dict:
        return {r["key"]: r["value"] for r in self.db.execute("SELECT * FROM status")}

    def begin(self, when: float) -> tuple[str, Path]:
        ident = uuid.uuid4().hex
        path = self.temp / f"{ident}.partial.svo2"
        self.db.execute("INSERT INTO segments(id,path,start,state,created) VALUES (?,?,?,?,?)",
                        (ident, str(path), when, "recording", time.time()))
        return ident, path

    def finish(self, ident: str, when: float, error: str = ""):
        row = self.db.execute("SELECT * FROM segments WHERE id=?", (ident,)).fetchone()
        if row is None or row["state"] != "recording":
            raise ValueError("Segmento non in registrazione")
        path = Path(row["path"])
        size = path.stat().st_size if path.exists() else 0
        state = "closed" if not error and size > 0 else "error"
        self.db.execute("UPDATE segments SET end=?,size=?,state=?,reason=? WHERE id=?",
                        (when, size, state, error or ("file vuoto o mancante" if size == 0 else ""), ident))

    def recover(self):
        # Un file interrotto può essere recuperabile: non viene cancellato.
        self.db.execute("UPDATE segments SET state='interrupted',reason='chiusura inattesa' WHERE state='recording'")
        known = {r[0] for r in self.db.execute("SELECT path FROM segments")}
        for path in self.temp.glob("*.svo2"):
            if str(path) not in known:
                self.db.execute("INSERT INTO segments VALUES (?,?,?,?,?,?,?,?)",
                                (uuid.uuid4().hex, str(path), path.stat().st_mtime, None,
                                 "orphan", path.stat().st_size, "file senza catalogo", time.time()))

    def activity(self, when: float, pre: float, post: float, reason: str):
        self.db.execute("INSERT INTO windows(start,end,reason) VALUES (?,?,?)",
                        (when - pre, when + post, reason))

    def latest_window_end(self) -> float:
        row = self.db.execute("SELECT MAX(end) FROM windows").fetchone()
        return row[0] or 0.0

    def _overlaps(self, row) -> bool:
        return self.db.execute("SELECT 1 FROM windows WHERE start<=? AND end>=? LIMIT 1",
                               (row["end"], row["start"])).fetchone() is not None

    def reconcile(self, now: float, pre: float, grace: float = 10):
        # Si agisce solo su file chiusi e abbastanza vecchi per il pre-roll futuro.
        rows = self.db.execute("SELECT * FROM segments WHERE state='closed' AND end<? ORDER BY start",
                               (now - pre - grace,)).fetchall()
        for row in rows:
            path = Path(row["path"])
            if not self._safe_path(path, self.temp) or path.is_symlink():
                self.db.execute("UPDATE segments SET state='error',reason='percorso non sicuro' WHERE id=?", (row["id"],))
                continue
            if not path.exists():
                self.db.execute("UPDATE segments SET state='error',reason='file temporaneo mancante' WHERE id=?", (row["id"],))
                continue
            if self._overlaps(row):
                destination = self.saved / f"{time.strftime('%Y%m%d_%H%M%S', time.localtime(row['start']))}_{row['id']}.svo2"
                self.db.execute("UPDATE segments SET state='promoting' WHERE id=?", (row["id"],))
                os.replace(path, destination)
                self.db.execute("UPDATE segments SET state='saved',path=?,reason='attivita rilevata' WHERE id=?",
                                (str(destination), row["id"]))
            else:
                path.unlink()
                self.db.execute("UPDATE segments SET state='discarded' WHERE id=?", (row["id"],))
        # Vecchie finestre non possono più interessare nuovi segmenti.
        self.db.execute("DELETE FROM windows WHERE end<?", (now - pre - grace - 3600,))

    def recover_promotions(self):
        for row in self.db.execute("SELECT * FROM segments WHERE state='promoting'").fetchall():
            src = Path(row["path"])
            dest = self.saved / f"{time.strftime('%Y%m%d_%H%M%S', time.localtime(row['start']))}_{row['id']}.svo2"
            if dest.exists():
                self.db.execute("UPDATE segments SET state='saved',path=? WHERE id=?", (str(dest), row["id"]))
            elif src.exists():
                self.db.execute("UPDATE segments SET state='closed' WHERE id=?", (row["id"],))
            else:
                self.db.execute("UPDATE segments SET state='error',reason='file perso durante promozione' WHERE id=?", (row["id"],))

    @staticmethod
    def _safe_path(path: Path, directory: Path) -> bool:
        return path.parent == directory and path.name.endswith(".svo2")

    def clips(self) -> list[dict]:
        return [dict(r) for r in self.db.execute("SELECT id,path,start,end,size FROM segments WHERE state='saved' ORDER BY start DESC")]

    def issues(self) -> list[dict]:
        return [dict(r) for r in self.db.execute(
            "SELECT id,path,start,state,reason,size FROM segments WHERE state IN ('interrupted','orphan','error') ORDER BY start DESC"
        )]

    def delete_clip(self, ident: str) -> bool:
        row = self.db.execute("SELECT * FROM segments WHERE id=? AND state='saved'", (ident,)).fetchone()
        if row is None:
            return False
        path = Path(row["path"])
        if not self._safe_path(path, self.saved) or path.is_symlink():
            raise ValueError("Percorso clip non sicuro")
        self.db.execute("UPDATE segments SET state='deleting' WHERE id=? AND state='saved'", (ident,))
        path.unlink(missing_ok=True)
        self.db.execute("UPDATE segments SET state='deleted' WHERE id=?", (ident,))
        return True

    def recover_deletions(self):
        for row in self.db.execute("SELECT * FROM segments WHERE state='deleting'").fetchall():
            path = Path(row["path"])
            if self._safe_path(path, self.saved) and not path.is_symlink():
                path.unlink(missing_ok=True)
                self.db.execute("UPDATE segments SET state='deleted' WHERE id=?", (row["id"],))
