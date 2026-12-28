"""Command line entry point."""

import argparse
import hashlib
import json
import os
import sys
import time

from . import __version__
from . import diff as diffmod
from . import snapshot as snapmod


def store_dir():
    """Where unnamed snapshots go. Kept outside the tree being watched so a
    snapshot never ends up inside the next snapshot."""
    base = os.environ.get("SNAPDIFF_HOME")
    if not base:
        base = os.path.join(os.path.expanduser("~"), ".snapdiff")
    return base


def default_path(root):
    key = hashlib.sha1(os.path.abspath(root).encode("utf-8")).hexdigest()[:12]
    return os.path.join(store_dir(), key)


def human_size(n):
    if n is None or n < 0:
        return "?"
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return ("%d%s" % (n, unit)) if unit == "B" else ("%.1f%s" % (n, unit))
        n /= 1024.0


def cmd_save(args):
    root = os.path.abspath(args.path)
    target = args.output
    stamp = None

    if target:
        target = os.path.abspath(target)
    else:
        folder = default_path(root)
        if not os.path.isdir(folder):
            os.makedirs(folder)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        target = os.path.join(folder, stamp + ".json")

    if not args.quiet:
        sys.stderr.write("scanning %s ...\n" % root)

    tty = sys.stderr.isatty()

    def progress(n):
        if args.quiet:
            return
        # the carriage return is only useful on a terminal; in a pipe or a log
        # file it produces one long line with all the counts crammed together
        sys.stderr.write("\r  %d files" % n if tty else "")

    snap = snapmod.build(root, excludes=args.exclude, progress=progress, includes=args.include)
    if not args.quiet:
        sys.stderr.write(("\r  %d files\n" if tty else "  %d files\n") % len(snap["entries"]))

    snapmod.save(snap, target)
    if not args.quiet:
        print(target)
    return 0


def when_of(snap):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(snap.get("created", 0)))


def cmd_diff(args):
    old = snapmod.load(args.snapshot)

    if args.other:
        # two files on disk, nothing to walk: the tree may not even exist any more
        if args.path:
            sys.stderr.write("--path is only for comparing against a live tree\n")
            return 2
        new = snapmod.load(args.other)
        root = old.get("root")
        header = [
            "snapshot  %s  (%s)" % (when_of(old), os.path.basename(args.snapshot)),
            "against   %s  (%s)" % (when_of(new), os.path.basename(args.other)),
        ]
        if root:
            header.append("root      %s" % root)
    else:
        root = args.path or old.get("root")
        if not root or not os.path.isdir(root):
            sys.stderr.write("snapshot root is gone: %r (pass --path)\n" % (root,))
            return 2
        new = snapmod.build(root, excludes=old.get("excludes"), includes=old.get("includes"))
        header = [
            "snapshot  %s  (%s)" % (when_of(old), os.path.basename(args.snapshot)),
            "root      %s" % root,
        ]

    result = diffmod.compare(old, new)
    stats = diffmod.summary(result)

    if args.json:
        payload = {"root": root, "snapshot": os.path.abspath(args.snapshot),
                   "summary": stats, "changes": result}
        if args.other:
            payload["snapshot_to"] = os.path.abspath(args.other)
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    for line in header:
        print(line)
    print("")

    if not any(stats[k] for k in ("added", "removed", "modified", "renamed")):
        print("no changes (%d files unchanged)" % stats["unchanged"])
        return 0

    def section(title, rows, render):
        if not rows:
            return
        print("%s (%d)" % (title, len(rows)))
        for row in rows:
            print("  " + render(row))
        print("")

    section("added", result["added"], lambda r: "+ %s  %s" % (r["path"], human_size(r.get("size"))))
    section("removed", result["removed"], lambda r: "- %s  %s" % (r["path"], human_size(r.get("size"))))
    section("renamed", result["renamed"], lambda r: "~ %s -> %s" % (r["from"], r["to"]))

    def mod_line(r):
        line = "! %s  %s -> %s" % (r["path"], human_size(r.get("size_from")), human_size(r.get("size_to")))
        if r.get("reason") == "mtime":
            line += "  (same size, time differs)"
        return line

    section("modified", result["modified"], mod_line)
    print("%d unchanged" % stats["unchanged"])
    return 0


def cmd_show(args):
    snap = snapmod.load(args.snapshot)
    when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(snap.get("created", 0)))
    print("created  %s" % when)
    print("root     %s" % snap.get("root"))
    print("entries  %d" % len(snap.get("entries") or {}))
    total = sum((e.get("size") or 0) for e in (snap.get("entries") or {}).values() if (e.get("size") or 0) > 0)
    print("size     %s" % human_size(total))
    return 0


def cmd_list(args):
    root = os.path.abspath(args.path)
    folder = default_path(root)
    if not os.path.isdir(folder):
        print("no snapshots for %s" % root)
        return 0
    files = sorted(f for f in os.listdir(folder) if f.endswith(".json"))
    for name in files:
        print(os.path.join(folder, name))
    return 0


def snapshots_in(folder, root):
    """Readable snapshots of root in the store folder, oldest first.

    A file is left out when it does not load, carries no usable timestamp, or
    was taken of a different directory (a store folder that got copied around).
    Those are reported, never deleted: pruning is not allowed to be the reason
    someone loses a file it did not understand.
    """
    rows = []
    ignored = []
    for name in sorted(os.listdir(folder)):
        if not name.endswith(".json"):
            continue
        path = os.path.join(folder, name)
        try:
            snap = snapmod.load(path)
        except (OSError, ValueError):
            ignored.append(name)
            continue
        created = snap.get("created")
        if not isinstance(created, int) or snap.get("root") != root:
            ignored.append(name)
            continue
        rows.append((created, name, path))
    rows.sort()
    return rows, ignored


def cmd_prune(args):
    if args.keep < 1:
        sys.stderr.write("--keep must be at least 1\n")
        return 2

    root = os.path.abspath(args.path)
    folder = default_path(root)
    if not os.path.isdir(folder):
        print("no snapshots for %s" % root)
        return 0

    rows, ignored = snapshots_in(folder, root)
    kept = rows[-args.keep:]
    doomed = rows[:-args.keep]

    if args.json:
        payload = {
            "root": root,
            "store": folder,
            "keep": args.keep,
            "dry_run": bool(args.dry_run),
            "kept": [row[1] for row in kept],
            "removed": [row[1] for row in doomed],
            "ignored": ignored,
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    def stamp(created):
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(created))

    print("store     %s" % folder)
    print("%d snapshots, keeping the newest %d" % (len(rows), args.keep))
    print("")
    for created, name, _ in kept:
        print("  keep    %s  %s" % (name, stamp(created)))
    for created, name, _ in doomed:
        print("  remove  %s  %s" % (name, stamp(created)))
    if ignored:
        print("")
        print("%d file(s) left alone (not a snapshot of this root)" % len(ignored))
    print("")

    if args.dry_run:
        print("would remove %d (dry run)" % len(doomed))
        return 0
    for _, _, path in doomed:
        os.remove(path)
    if doomed:
        print("removed %d" % len(doomed))
    else:
        print("nothing to remove")
    return 0


def build_parser():
    p = argparse.ArgumentParser(prog="snapdiff", description="directory snapshots and change reports")
    p.add_argument("--version", action="version", version="snapdiff " + __version__)
    sub = p.add_subparsers(dest="cmd")

    s = sub.add_parser("save", help="record a snapshot of a directory")
    s.add_argument("path", nargs="?", default=".")
    s.add_argument("-o", "--output", help="write the snapshot here instead of the default store")
    s.add_argument("-x", "--exclude", action="append", default=[], help="extra directory name to skip")
    s.add_argument("-i", "--include", action="append", default=[],
                   help="only record files matching this pattern (repeatable)")
    s.add_argument("-q", "--quiet", action="store_true")
    s.set_defaults(func=cmd_save)

    d = sub.add_parser("diff", help="compare a snapshot against the tree as it is now, or two snapshots")
    d.add_argument("snapshot")
    d.add_argument("other", nargs="?",
                   help="a second snapshot file: compare the two files, not the tree")
    d.add_argument("--path", help="compare against this root instead of the recorded one")
    d.add_argument("--json", action="store_true", help="machine readable output")
    d.set_defaults(func=cmd_diff)

    w = sub.add_parser("show", help="print what is inside a snapshot")
    w.add_argument("snapshot")
    w.set_defaults(func=cmd_show)

    l = sub.add_parser("list", help="list snapshots taken for a directory")
    l.add_argument("path", nargs="?", default=".")
    l.set_defaults(func=cmd_list)

    pr = sub.add_parser("prune", help="delete old snapshots in the store, keeping the newest ones")
    pr.add_argument("path", nargs="?", default=".")
    pr.add_argument("-k", "--keep", type=int, default=10,
                    help="how many of the newest snapshots to keep (default 10)")
    pr.add_argument("--dry-run", action="store_true", help="print what would go, remove nothing")
    pr.add_argument("--json", action="store_true", help="machine readable output")
    pr.set_defaults(func=cmd_prune)
    return p


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 1
    try:
        return args.func(args)
    except KeyboardInterrupt:
        sys.stderr.write("\ninterrupted\n")
        return 130
    except (OSError, ValueError) as exc:
        sys.stderr.write("error: %s\n" % exc)
        return 2


if __name__ == "__main__":
    sys.exit(main())
