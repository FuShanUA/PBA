#!/usr/bin/env python3
"""Keep the previous copy of a page whenever its content really changes.

Refreshes used to overwrite page.html in place, so an earlier revision existed
only in git, mixed in with cosmetic rewrites and unreachable from the app. A
snapshot taken at the moment of a real content change is both meaningful and
browsable. Snapshots stay out of git because they duplicate the archive.
"""

import json
import os
import shutil
from datetime import datetime, timezone

HISTORY_DIR = "history"
INDEX_NAME = "index.json"


def history_dir(page_dir):
    return os.path.join(page_dir, HISTORY_DIR)


def entries(page_dir):
    path = os.path.join(history_dir(page_dir), INDEX_NAME)
    if not os.path.isfile(path):
        return []
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle).get("versions", [])
    except Exception:
        return []


def snapshot(page_dir, files=None, stamp=None):
    """Copy the current page files into history/<stamp>/ and record them.

    files maps a destination name to an existing source path, so a caller
    holding a stash can archive that instead of the live file.
    """
    sources = files or {name: os.path.join(page_dir, name)
                        for name in ("page.html", "page_zh.html")}
    present = {name: path for name, path in sources.items() if os.path.isfile(path)}
    if not present:
        return None
    stamp = stamp or datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    target = os.path.join(history_dir(page_dir), stamp)
    os.makedirs(target, exist_ok=True)
    for name, path in present.items():
        shutil.copy2(path, os.path.join(target, name))
    record = {"stamp": stamp, "date": stamp[:8], "files": sorted(present)}
    versions = [v for v in entries(page_dir) if v.get("stamp") != stamp]
    versions.append(record)
    versions.sort(key=lambda v: v.get("stamp", ""))
    with open(os.path.join(history_dir(page_dir), INDEX_NAME), "w",
              encoding="utf-8") as handle:
        json.dump({"versions": versions}, handle, ensure_ascii=False, indent=2)
    return stamp


def links(page_dir, lang="zh", names=("page.html", "page_zh.html")):
    """(label, relative href) for each snapshot, newest first."""
    name = names[1] if lang == "zh" else names[0]
    out = []
    for version in reversed(entries(page_dir)):
        if name not in version.get("files", []):
            continue
        stamp = version["stamp"]
        label = f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:8]}"
        out.append((label, f"{HISTORY_DIR}/{stamp}/{name}"))
    return out
