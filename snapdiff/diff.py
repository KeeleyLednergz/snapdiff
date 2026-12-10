"""Compare two snapshots.

Comparison order matters: if both sides have a digest, the digest decides.
Only when a digest is missing (file above the hash limit, or unreadable) do
size and mtime get a say. Mixing the two rules on the same pair is how tools
end up reporting files as changed when nothing was touched.
"""


def _verdict(old, new):
    """Return 'same', 'changed' or 'meta' (size/mtime differ, content unknown)."""
    a = old.get("sha256")
    b = new.get("sha256")

    if a and b:
        return "same" if a == b else "changed"

    # No digest on at least one side: fall back to size + mtime.
    if old.get("size") != new.get("size"):
        return "changed"

    # Some filesystems store mtime with 1s or 2s granularity, and a copy can
    # round it. Anything within 2 seconds is treated as the same file.
    if abs(int(old.get("mtime") or 0) - int(new.get("mtime") or 0)) > 2:
        return "meta"
    return "same"


def compare(old, new):
    """Return a dict with added / removed / modified / renamed lists."""
    old_e = old.get("entries") or {}
    new_e = new.get("entries") or {}

    added = []
    removed = []
    modified = []
    unchanged = 0

    for path, entry in new_e.items():
        if path not in old_e:
            added.append({"path": path, "size": entry.get("size")})
            continue
        kind = _verdict(old_e[path], entry)
        if kind == "changed":
            modified.append({
                "path": path,
                "size_from": old_e[path].get("size"),
                "size_to": entry.get("size"),
            })
        elif kind == "meta":
            modified.append({"path": path, "size_from": old_e[path].get("size"),
                             "size_to": entry.get("size"), "reason": "mtime"})
        else:
            unchanged += 1

    for path, entry in old_e.items():
        if path not in new_e:
            removed.append({"path": path, "size": entry.get("size")})

    # A move shows up as one added + one removed with the same content hash.
    # Pairing them keeps the report readable in the common "I renamed a folder"
    # case. Only exact digest matches are paired; anything else stays separate.
    renamed = []
    removed_by_hash = {}
    for item in removed:
        h = (old_e.get(item["path"]) or {}).get("sha256")
        if h:
            removed_by_hash.setdefault(h, []).append(item)

    still_added = []
    for item in added:
        h = (new_e.get(item["path"]) or {}).get("sha256")
        bucket = removed_by_hash.get(h) if h else None
        if bucket:
            src = bucket.pop(0)
            removed.remove(src)
            renamed.append({"from": src["path"], "to": item["path"]})
        else:
            still_added.append(item)
    added = still_added

    return {
        "added": sorted(added, key=lambda x: x["path"]),
        "removed": sorted(removed, key=lambda x: x["path"]),
        "modified": sorted(modified, key=lambda x: x["path"]),
        "renamed": sorted(renamed, key=lambda x: x["to"]),
        "unchanged": unchanged,
    }


def summary(result):
    return {
        "added": len(result["added"]),
        "removed": len(result["removed"]),
        "modified": len(result["modified"]),
        "renamed": len(result["renamed"]),
        "unchanged": result["unchanged"],
    }
