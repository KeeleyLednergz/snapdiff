# snapdiff

Record what a directory looked like, then ask later what changed.

```bash
python -m snapdiff save ~/projects/site
# ... some time later ...
python -m snapdiff diff ~/.snapdiff/3f9a1c2b7d40/20261118-213004.json
```

```
snapshot  2026-11-18 21:30:04  (20261118-213004.json)
root      /home/k/projects/site

added (2)
  + static/vendor/chart.min.js  243.1KB
  + static/vendor/LICENSE.txt  1.1KB

modified (1)
  ! index.html  12.4KB -> 12.9KB

3 unchanged
```

## Why this exists

I keep doing the same dumb thing: empty the disk by hand, delete a "temporary"
folder, then notice a week later that something stopped working and I have no
idea which file went away. `git status` does not help outside a repo, and it
does not help with files that were never tracked in the first place.

A snapshot is a flat JSON file with one entry per file: size, mtime, and a
SHA-256 for anything under 8 MB. Comparing two of them answers "what is
different" without keeping a second copy of the data.

It is deliberately not a backup tool and not a sync tool. It stores no file
contents — only enough to tell that something moved.

## Install

No dependencies, Python 3.6+:

```bash
git clone <this repo>
cd snapdiff
python -m snapdiff --version
```

Or `pip install .` if you want the `snapdiff` command on PATH.

## Commands

| command | what it does |
|---|---|
| `save [path]` | write a snapshot; default location is `~/.snapdiff/<hash-of-path>/` |
| `diff <snapshot>` | compare that snapshot with the tree as it is *now* |
| `diff <old> <new>` | compare two saved snapshots (no tree needed) |
| `show <snapshot>` | print when it was taken, of what, how big |
| `list [path]` | list the snapshots recorded for a directory |
| `prune [path] --keep N` | delete all but the newest N snapshots recorded for that directory |

`diff --json` prints the full change list, for piping into something else.

Two snapshots you already saved:

```bash
python -m snapdiff diff ~/.snapdiff/3f9a1c2b7d40/20261118-213004.json \
                       ~/.snapdiff/3f9a1c2b7d40/20261201-081522.json
```

This form only reads the two files and never walks anything, which is the one
that still works when the snapshotted tree is gone (or on another machine).
`--path` is refused there because there is no tree to point at.

Only part of a tree:

```bash
python -m snapdiff save ~/src/api --include '*.py' --include '*.sql'
```

## Decisions worth knowing

- **Digest first, timestamps second.** If both sides have a SHA-256, that decides,
  full stop. mtime is only consulted for files above the hash limit (or when a
  read failed). This is why a file that was touched but not changed does not show
  up as modified.
- **Renames are paired by content.** A `git mv`-style move shows as `~ old -> new`
  instead of one removal plus one addition, but only when the digests match
  exactly. A file that was both renamed and edited is reported as removed +
  added, which is honest about the fact that nothing proves it is the same file.
- **Fixed exclusion list.** `.git`, `node_modules`, `__pycache__`, virtualenvs and
  editor metadata are skipped by default; `-x NAME` adds more directory names.
- **Include mode is the other direction.** `-i/--include` takes `fnmatch`
  patterns matched against the relative path, and when at least one is given
  only matching files are recorded. The list is stored inside the snapshot, so a
  later `diff` filters the *new* walk the same way without being told again —
  otherwise the comparison would report every ignored file as added. There is no
  `!` negation: an exclude is a directory name, an include is a path pattern, and
  mixing the two grammars in one flag is how filters become unreadable.
- **Unreadable files do not abort the run.** They land in the snapshot with an
  `error` field and are counted as changed on the next diff. A snapshot that dies
  on one permission error is useless in a real home directory.
- **Two snapshots is a file comparison, not a walk.** `diff a.json b.json` loads
  both and stops there; the header says `against <time>` instead of `root <dir>`,
  and the JSON output gains a `snapshot_to` key. `diff a.json` keeps its old
  meaning, so scripts written against 0.2.0 do not change meaning.
- **Snapshot store is outside the tree.** Named snapshots go to
  `~/.snapdiff/<sha1-of-root>/`, overridable with `$SNAPDIFF_HOME` or `-o`. Storing
  them inside the watched directory would mean every snapshot contains the
  previous snapshot.
- **`prune` only deletes what it can read.** Nothing expires on its own, so
  `prune <path> --keep N` (default 10) removes everything except the newest N.
  Newest means the `created` value inside the file, not the file name, and only
  snapshots whose recorded root is the directory being pruned are candidates: a
  file that fails to load, or was taken of somewhere else, is listed and left
  alone. `--keep 0` is refused rather than wiping the store, and `--dry-run`
  prints the same list without removing anything.

## Limitations

- Empty directories are not recorded (only files are walked).
- Symlinks are followed as files; link loops are not detected.
- No compression. Old snapshots stay until `prune` is run; nothing is removed
  automatically, and `prune` has no size or age threshold, only a count.
- Comparison is per-file. Moving a folder of 500 files reports 500 renames, which
  is correct but noisy.
- Include patterns are applied per file after the walk, so they do not make a
  huge tree any faster: every directory is still visited. Excludes are the ones
  that prune. Use both if a tree is big *and* you only care about a few files.
- `fnmatch` is case-insensitive on Windows and case-sensitive everywhere else,
  because it normalises through `os.path.normcase`. Same command, same tree,
  different answer on two machines.

## Tests

```bash
python -m unittest discover -s tests -v
```

## License

MIT
