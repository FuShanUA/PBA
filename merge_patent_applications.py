#!/usr/bin/env python3
"""Merge patent_applications_shard*.json into data/patent_abstracts.json.

Backs up the target file before writing. Reports coverage against patents.json.
"""

from __future__ import annotations

import json
import shutil
import sys
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).parent
TARGET = BASE / "data" / "patent_abstracts.json"
PATENTS = BASE / "data" / "patents.json"


def main() -> int:
    shards = sorted((BASE / "data").glob("patent_applications_shard*.json"))
    if not shards:
        print("no shard files found", file=sys.stderr)
        return 1
    data = json.loads(TARGET.read_text(encoding="utf-8"))
    backup = TARGET.with_name(f"patent_abstracts.backup-{datetime.now():%Y%m%d-%H%M%S}.json")
    shutil.copy2(TARGET, backup)

    added = 0
    for shard in shards:
        for pn, note in json.loads(shard.read_text(encoding="utf-8")).items():
            if not note:
                continue
            entry = data.setdefault(pn, {})
            if not entry.get("applications"):
                added += 1
            entry["applications"] = note
    TARGET.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")

    patents = json.loads(PATENTS.read_text(encoding="utf-8"))
    missing = [p["pn"] for p in patents if not data.get(p["pn"], {}).get("applications")]
    print(json.dumps({"backup": backup.name, "added": added, "total": len(patents),
                      "missing_count": len(missing), "missing": missing[:50]}, ensure_ascii=False))
    return 0 if not missing else 1


if __name__ == "__main__":
    sys.exit(main())
