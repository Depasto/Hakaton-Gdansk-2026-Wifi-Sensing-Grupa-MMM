"""Explicitly approved groups, atomic JSON writes and no automatic replacement."""
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import tempfile
from uuid import uuid4

from .metadata import normalize_mac


class GroupStore:
    def __init__(self, path):
        self.path = Path(path)

    def load(self):
        if not self.path.exists():
            return []
        data = json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("groups"), list):
            raise ValueError("Niepoprawny format groups.json; plik nie zostanie nadpisany.")
        identifiers, sets = set(), set()
        for group in data["groups"]:
            if (not isinstance(group, dict) or not isinstance(group.get("id"), str) or not group["id"] or
                    not isinstance(group.get("macs"), list) or not 1 <= len(group["macs"]) <= 3):
                raise ValueError("Niepoprawny wzorzec w groups.json.")
            macs = tuple(sorted(normalize_mac(mac) for mac in group["macs"]))
            if len(set(macs)) != len(macs) or group["id"] in identifiers or macs in sets:
                raise ValueError("Powtórzony MAC, identyfikator lub wzorzec w groups.json.")
            group["macs"] = list(macs)
            identifiers.add(group["id"])
            sets.add(macs)
        return data["groups"]

    def approve(self, macs):
        macs = sorted(normalize_mac(mac) for mac in macs)
        if not 1 <= len(macs) <= 3 or len(set(macs)) != len(macs):
            raise ValueError("Grupa musi zawierać 1–3 różne adresy MAC.")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # Reload under the lock so two demo processes cannot lose each other's approvals.
        with self.path.with_suffix(self.path.suffix + ".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            groups = self.load()
            for group in groups:
                if group["macs"] == macs:
                    return group
            group = {"id": str(uuid4()), "macs": macs,
                     "created_at": datetime.now(timezone.utc).isoformat()}
            groups.append(group)
            temporary = None
            try:
                with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.path.parent,
                                                 prefix=".groups-", delete=False) as handle:
                    temporary = Path(handle.name)
                    json.dump({"version": 1, "groups": groups}, handle, indent=2)
                    handle.write("\n")
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temporary, self.path)
            finally:
                if temporary is not None:
                    temporary.unlink(missing_ok=True)
            return group
