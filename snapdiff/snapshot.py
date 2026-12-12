"""Walk a tree and turn it into a flat, comparable mapping."""

import fnmatch
import hashlib
import json
import os
import time

# Skipped by default. All of them are either huge, regenerated, or metadata
# that changes on its own and would make every diff noisy.
DEFAULT_EXCLUDES = {
    ".git", ".hg", ".svn",
    "node_modules", "__pycache__", ".pytest_cache", ".mypy_cache",
    ".venv", "venv", ".tox", ".idea", ".vscode",
}

# Above this size we trust size+mtime instead of the digest. Hashing a 4GB
# image on every snapshot defeats the purpose of a cheap check.
HASH_LIMIT = 8 * 1024 * 1024

CHUNK = 1024 * 1024


def digest(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            block = fh.read(CHUNK)
            if not block:
                break
            h.update(block)
    return h.hexdigest()


def keep(rel, patterns):
    """True when rel matches any include pattern.

    fnmatch translates the pattern to one regex, so a star crosses "/":
    "*.py" matches "a/b/c.py". That is what people expect from a command
    they type once, and it is why the README calls it out.
    """
    for pattern in patterns:
        if fnmatch.fnmatch(rel, pattern):
            return True
    return False


def walk(root, excludes=None, includes=None):
    """Yield (relative_path, absolute_path) for files under root."""
    skip = set(DEFAULT_EXCLUDES)
    if excludes:
        skip |= set(excludes)
    patterns = list(includes or [])
    root = os.path.abspath(root)
    for dirpath, dirnames, filenames in os.walk(root):
        # mutate in place so os.walk does not descend into them
        dirnames[:] = sorted(d for d in dirnames if d not in skip)
        for name in sorted(filenames):
            abs_path = os.path.join(dirpath, name)
            rel = os.path.relpath(abs_path, root).replace(os.sep, "/")
            if patterns and not keep(rel, patterns):
                continue
            yield rel, abs_path


def entry_for(abs_path):
    st = os.stat(abs_path)
    item = {"size": st.st_size, "mtime": int(st.st_mtime)}
    if st.st_size <= HASH_LIMIT:
        try:
            item["sha256"] = digest(abs_path)
        except OSError as exc:
            item["error"] = str(exc)
    return item


def build(root, excludes=None, progress=None, includes=None):
    root = os.path.abspath(root)
    if not os.path.isdir(root):
        raise NotADirectoryError(root)

    entries = {}
    count = 0
    for rel, abs_path in walk(root, excludes, includes):
        try:
            entries[rel] = entry_for(abs_path)
        except OSError as exc:
            # a file that vanished between walk and stat, or a permission
            # problem. Record it instead of aborting the whole snapshot.
            entries[rel] = {"size": -1, "mtime": 0, "error": str(exc)}
        count += 1
        if progress and count % 200 == 0:
            progress(count)

    return {
        "version": 1,
        "root": root,
        "created": int(time.time()),
        "excludes": sorted(set(DEFAULT_EXCLUDES) | set(excludes or [])),
        "includes": sorted(set(includes or [])),
        "entries": entries,
    }


def save(snapshot, path):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(snapshot, fh, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        fh.write("\n")
    os.replace(tmp, path)


def load(path):
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    if data.get("version") != 1:
        raise ValueError("unsupported snapshot version: %r" % (data.get("version"),))
    if "entries" not in data:
        raise ValueError("snapshot has no entries")
    return data
