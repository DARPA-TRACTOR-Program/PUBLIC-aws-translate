# © 2026 Massachusetts Institute of Technology 
# MIT License

import argparse
import gzip
import logging
import os
import re
import sys
import tarfile
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Iterator

# -------------------------
# Configuration
# -------------------------

PROJECT_DIRS = ["Backup-Tests", "Hidden-Tests", "Public-Tests"]
BUNDLE_RX = re.compile(r"[BP]([0-9]+)_.*")
EXCLUDE_DIR_NAMES = {"test_vectors"}

# -------------------------
# Data Model
# -------------------------

@dataclass
class TestCase:
    root:       Path # Absolute path to the test case directory
    rel_name:   str  # Relative path from repo root
    preset:     bool # True is CMakePresets.json exist in the test case root

# -------------------------
# Tar Reproduction
# -------------------------
def _repro_epoch(explicit: int | None = None) -> int | None:
    """
    Return the epoch to use for reproducible timestamps, or None if disabled.
    Priority: explicit > $SOURCE_DATE_EPOCH > None
    """
    if explicit is not None:
        return int(explicit)
    sde = os.environ.get("SOURCE_DATE_EPOCH")
    if sde:
        try:
            return int(sde)
        except ValueError:
            pass
    return None

def _make_repro_filter(epoch: int, *, uid=0, gid=0,
                       uname="root", gname="root",
                       normalize_perms: bool = False):
    """
    Build a tar filter which normalizes metadata for reproducibility
    """
    def _filter(ti: tarfile.TarInfo) -> tarfile.TarInfo:
        ti.uid = uid
        ti.gid = gid
        ti.uname = uname
        ti.gname = gname
        ti.mtime = epoch
        if normalize_perms:
            # Keep dirs executable
            if ti.isdir():
                ti.mode = 0o755
            elif ti.isfile():
                ti.mode = 0o777
        return ti
    return _filter
    
# -------------------------
# Discovery
# -------------------------
    
def is_test_case_dir(p: Path) -> bool:
    """
    A test case directory is any directory with both 'test_case' and 'test_vectors' as subdirectories
    """
    return (p / "test_case").exists() and (p / "test_vectors").exists()

def _iter_test_cases_under(path: Path) -> Iterator[Path]:
    """
    Yields leaf dirs under 'path'. Stops descending once a test case root has been found.
    """
    for dirpath, dirs, _ in os.walk(path):
        cur = Path(dirpath)
        if is_test_case_dir(cur):
            yield cur
            # There are no nested test_case directories, so cull this subtree
            dirs[:] = []

def _bundle_sort_key(p: Path) -> tuple[int, str]:
    """
    Sort bundle children by numeric ID then by name.
    Non-matching names are pushed to the end with a large sentinel number.
    """
    m = BUNDLE_RX.fullmatch(p.name)
    num = int(m.group(1)) if m else 10**9
    return (num, p.name)

def collect_test_cases(root: Path, subset: list[Path], match: list[str]) -> list[TestCase]:
    """
    Discover and return selected test cases as TestCase objects.
    - subset: explicit starting points (absolute or relative to root)
    - match: regex filters applied to relative path strings
    """

    # Resolve subset roots
    roots: list[Path] = []
    for entry in subset:
        rp = entry if entry.is_absolute() else (root / entry)
        if not rp.is_dir():
            logging.warning(f" --subset {entry} not found, skipping")
            continue
        roots.append(rp.resolve())

    # Walk and/or expand bundles
    found: list[Path] = []
    for rp in roots:
        if is_test_case_dir(rp):
            # An Explicit leaf test case dir
            found.append(rp)
        elif BUNDLE_RX.fullmatch(rp.name):
            # A bundle dir: include its immediate subdirs that are test cases
            for child in sorted(rp.iterdir(), key=_bundle_sort_key):
                if child.is_dir() and is_test_case_dir(child):
                    found.append(child.resolve())
        else:
            # Fall back to standard discovery
            found.extend(_iter_test_cases_under(rp))

    # Deduplicate while preserving order
    seen: set[Path] = set()
    uniq: list[Path] = []
    for c in found:
        if c not in seen:
            uniq.append(c)
            seen.add(c)

    # Optional regex filters on the relative path from root
    if match:
        regexes = [re.compile(m) for m in match]
        def _matches(path: Path) -> bool:
            rel = str(path.relative_to(root))
            return any(rx.search(rel) for rx in regexes)
        uniq = [c for c in uniq if _matches(c)]

    # Build the TestCase objects
    out: list[TestCase] = []
    for c in uniq:
        use_preset = (c / "CMakePresets.json").exists()
        rel_name   = str(c.relative_to(root))
        out.append(
            TestCase(
                root=c,
                preset=use_preset,
                rel_name=rel_name,
            )
        )
    return out

# -------------------------
# Packaging
# -------------------------

def _should_exclude(path_under_input: Path) -> bool:
    return any((part in EXCLUDE_DIR_NAMES) for part in path_under_input.parts)

def _iter_files(root: Path) -> Iterable[Path]:
    """Yield all files under root in a stable order"""
    seen_real_dirs: set[Path] = set()
    for dirpath, dirnames, filenames in os.walk(root, followlinks=True):
        base = Path(dirpath)
        real = base.resolve()
        if real in seen_real_dirs:
            # Symlink cycle
            dirnames[:] = []
            continue
        seen_real_dirs.add(real)

        dirnames[:] = [
            d for d in sorted(dirnames)
            if not _should_exclude((base / d).relative_to(root))
        ]

        for fn in sorted(filenames):
            p = base / fn
            rel = p.relative_to(root)
            if not _should_exclude(rel):
                yield p

def _dir_is_empty(root: Path) -> bool:
    """False if there is at least one file under root after exclusions"""
    return not any(True for _ in _iter_files(root))

def write_tar_gz(input_dir: Path, output_path: Path,
                 reproducible_epoch: int | None = None,
                 normalize_perms: bool = False) -> None:
    """
    Creates a .tar.gz at output_path from input_dir, excluding test_vectors.
    Writes nothing if there are no files after exclusion.
    If reproducible_epoch is not None, produce byte-for-byte deterministic output.
    """
    if not input_dir.is_dir():
        raise FileNotFoundError(f"Input path is not a directory: {input_dir}")

    if _dir_is_empty(input_dir):
        logging.info(f"Skipping empty bundle at {input_dir}")
        return
    
    output_path.parent.mkdir(parents=True, exist_ok=True)

    if reproducible_epoch is None:
        # Use PAX format and dereference symlinks
        with tarfile.open(output_path, mode="w:gz",
                          format=tarfile.PAX_FORMAT, dereference=True) as tfile:
            for fs_path in _iter_files(input_dir):
                rel = fs_path.relative_to(input_dir)
                if _should_exclude(rel):
                    continue
                # Use POSIX-style paths inside archive to help with cross-platform compat
                tfile.add(fs_path, arcname=rel.as_posix(), recursive=False)
        return

    repro_filter = _make_repro_filter(
        reproducible_epoch, normalize_perms=normalize_perms
    )

    with open(output_path, "wb") as raw:
        # Control the gzip header timestamp so the .gz bytes are stable
        with gzip.GzipFile(fileobj=raw, mode="wb", mtime=reproducible_epoch) as gz:
            # Streaming mode so we can supply our own gzip wrapper
            with tarfile.open(fileobj=gz, mode="w|",
                              format=tarfile.PAX_FORMAT, dereference=True) as tfile:
                for fs_path in _iter_files(input_dir):
                    rel = fs_path.relative_to(input_dir)
                    if _should_exclude(rel):
                        continue
                    # Use POSIX-style paths inside archive to help with cross-platform compat
                    tfile.add(fs_path, arcname=rel.as_posix(),
                              recursive=False, filter=repro_filter)
                
def bundle_test_cases(root: Path, out_root: Path, cases: list[TestCase], *,
                      reproducible_epoch: int | None = None,
                      normalize_perms: bool = False) -> int:
    try:
        for tc in cases:
            src_dir = root / tc.rel_name
            # When there is no preset, go down a level for the top-level CMakeLists.txt
            if not tc.preset:
                src_dir = src_dir / "test_case"
            src_dir = src_dir.resolve()
            
            out_path = out_root / f"{tc.rel_name}.tar.gz"
            logging.debug(f"Bundling {src_dir} -> {out_path}")
            write_tar_gz(src_dir, out_path,
                         reproducible_epoch=reproducible_epoch,
                         normalize_perms=normalize_perms)
        return 0
    except Exception as e:
        logging.error(f"Bundle failed: {e!r}")
        return 1

# -------------------------
# CLI
# -------------------------
    
def build_argparser():
    ap = argparse.ArgumentParser(
        description="Testcase Bundler",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter
    )
    ap.add_argument("-o", "--out-dir", type=Path, required=True,
                    help="Path to produce bundled test cases")
    ap.add_argument("--root", type=Path, default = os.getcwd(),
                    help="Path to root")
    ap.add_argument("-m", "--match", action="append", default=[],
                    help="Regex to select test cases by their relative path; can be repeated")
    ap.add_argument("-s", "--subset", type=Path, action="append", default=[],
                    help="Explicit directories to search for tests; can be repeated. "
                         "Relative to --root unless absolute.")
    ap.add_argument("--reproducible", action="store_true",
                    help="Make output tarballs byte-for-byte reproducible "
                    "(uses $SOURCE_DATE_EPOCH if set, otherwise 0)")
    ap.add_argument("--epoch", type=int, default=None,
                    help="Override epoch when --reproducible")
    ap.add_argument("--normalize-perms", action="store_true",
                    help="When --reproducible, normalize file/dir modes")
    ap.add_argument("--list", action="store_true",
                    help="List selected test cases and exit")
    ap.add_argument("-v", "--verbose", action="count", default=0,
                    help="Increase verbosity; can be repeated")
    return ap

def _configure_logging(verbosity: int) -> None:
    level = logging.WARNING
    if verbosity == 1:
        level = logging.INFO
    elif verbosity >= 2:
        level = logging.DEBUG
    logging.basicConfig(level=level, format="%(levelname)s: %(message)s")

def main(argv: list[str] | None = None) -> int:
    args = build_argparser().parse_args(argv)
    _configure_logging(args.verbose)
    
    root = args.root.resolve()
    subset = args.subset or [root / top for top in PROJECT_DIRS]

    output = args.out_dir if args.out_dir.is_absolute() else (root / args.out_dir)
    output = output.resolve()
        
    test_cases = collect_test_cases(root, subset=subset, match=args.match)
    
    if args.list:
        for c in test_cases:
            print(c.rel_name)
        return 0

    if not test_cases:
        logging.error("No test cases found")
        return 1

    # Derive epoch
    repro_epoch = None
    if args.reproducible:
        repro_epoch = _repro_epoch(args.epoch)
        if repro_epoch is None:
            # No SOURCE_DATE_EPOCH and no --epoch: default to 0 for stability
            repro_epoch = 0

    total_test_cases = len(test_cases)
    logging.info(f"Found {total_test_cases} test case{'s' if total_test_cases != 1 else ''}")

    return bundle_test_cases(root, output, test_cases,
                             reproducible_epoch=repro_epoch,
                             normalize_perms=args.normalize_perms)

if __name__ == "__main__":
    raise SystemExit(main())