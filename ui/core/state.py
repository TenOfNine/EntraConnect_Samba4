"""Read the sync state database of run_sync.py (table azureobject), read-only."""
import json
import sqlite3
from dataclasses import dataclass


@dataclass
class SyncedObject:
    sourceanchor: str
    object_type: str
    data: dict
    last_data_send_date: str
    last_send_hashnt_date: str

    @property
    def name(self):
        return self.data.get("onPremisesSamAccountName") or self.data.get("displayName") or ""

    @property
    def display_name(self):
        return self.data.get("displayName") or ""


class StateDatabase:
    def __init__(self, path):
        self.path = path

    def _connect(self):
        return sqlite3.connect(f"file:{self.path}?mode=ro", uri=True, timeout=5)

    def counts(self):
        """{object_type: number}"""
        with self._connect() as con:
            return dict(con.execute("SELECT object_type, COUNT(*) FROM azureobject GROUP BY object_type"))

    def search(self, text="", object_type=None, limit=1000):
        sql = ("SELECT sourceanchor, object_type, last_data_send, last_data_send_date, last_send_hashnt_date "
               "FROM azureobject WHERE 1=1")
        args = []
        if object_type:
            sql += " AND object_type = ?"
            args.append(object_type)
        if text:
            sql += " AND (sourceanchor LIKE ? OR last_data_send LIKE ?)"
            args += [f"%{text}%", f"%{text}%"]
        sql += " ORDER BY object_type, sourceanchor LIMIT ?"
        args.append(limit)
        with self._connect() as con:
            rows = con.execute(sql, args).fetchall()
        result = []
        for anchor, kind, data, sent, hashed in rows:
            try:
                parsed = json.loads(data) if data else {}
            except ValueError:
                parsed = {}
            result.append(SyncedObject(anchor, kind or "", parsed, sent or "", hashed or ""))
        return result
