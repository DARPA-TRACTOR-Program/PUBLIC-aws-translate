# Testcase Bundler
Package one or more test cases into `.tar.gz` archives with (optionally) byte-for-byte reproducibility.

* **Discovery:** finds all test cases relative to user-provided conditions
* **Selection:** filter test case subtrees with regexes and/or explicit subsets
* **Archiving:** excludes `test_vectors/`, follows symlinked dirs, skips empty test cases
* **Reproducibility (optional):** normalizes tar headers + gzip timestamps

## Requirements
* Python 3.11+
* tar
* gzip

## Quick start
```bash
# List (dry run)
# output directory is always required even in dry runs (may change in the future)
python package.py --root /path/to/repo -o output --list

# Bundle all default projects into /path/to/repo/output/
# If `output` is a relative path, the directory will be relative to the root directory (if --root is absent, everything will be relative to cwd)
python package.py --root /path/to/repo -o output

# Reproducible archives
# You may export here, or by passing --epoch EPOCH
export SOURCE_DATE_EPOCH=1700000000
python package.py --root /path/to/repo -o output --reproducible
```

## Directory Hierarchy Assumptions 
A **test case** is any directory following this structure:
```
<case>/
  test_case/
  test_vectors/
```
Additional conventions:
* If `<case>/CMakePresets.json` exists, the archive root is `<case>` itself. This is so that we always package the top-level `CMakeLists.txt`
* Otherwise, the archive root is `<case>/test_case/`.
* Any path component named `test_vectors` is excluded from archives. This should only exercises when we package relative to a `CMakePresets.json`
    * We may, in the future, make this structuring more explicit so that projects which incidentally have a `test_vectors` directory are not affected.

## Discovery and Selection
### Starting points (`--subset / -s`)
If `--subset` is not passed to the tool, we search the following top-level directories (relative to `--root`):
```
Backup-Tests/   Hidden-Tests/   Public-Tests/
```
You can override or add starting paths (joined by disjunction):
```bash
# Search only these B01_synthetic subtrees
python package.py -o output --root . \
  --subset Public-Tests/B01_synthetic --subset Hidden-Tests/B01_synthetic
```
Paths can be absolute or relative to `--root`.

### Regex filtering (`--match / -m`)
After discovery, the resulting set of test cases can be filtered by relative path with one or more regexes (joined by disjunction):
```bash
# Keep only cases the B01_synthetic subtrees
python package.py -o output --root . \
  -m '_synthetic'
```

## Output Format
For each selected case, the tool writes:
```
<out-dir>/relative/case/path/<case-name>.tar.gz
```
Example:
```
output/Public-Tests/B01_synthetic/001_helloworld.tar.gz
```

### Archives
* Files are added in sorted order for deterministic archives.
* The tool follows symlinked directories
    * For example, the P01 test cases will have replicated sources even though internally they symlink to their source
* Empty test cases (after exclusions) are skipped with an info log.

#### Reproducibility
Enable with `--reproducible`. This makes the output `.tar.gz` byte-for-byte identical across runs (for the same inputs) by:
* Fixing each tar entry's `uid/gid/uname/gname` and `mtime`
* Fixing the gzip header timestamp

Timestamp source:
* If you pass `--epoch`, that value is used.
* Else, if `$SOURCE_DATE_EPOCH` is set, that is used.
* Else, it falls back to `0`.
```bash
export SOURCE_DATE_EPOCH=1700000000
python package.py --root . -o output --reproducible

# Or pin explicitly
python package.py --root . -o output --reproducible --epoch 1700000000
```
If curious, here is how you may check reproducibility:
```bash
shopt -s globstar # enable bash globstar feature if it is not already enabled
python package.py --root . -o output --reproducible --epoch 1700000000
sha256sum output/**/*.tar.gz > run1.sha

python package.py --root . -o output --reproducible --epoch 1700000000
sha256sum output/**/*.tar.gz > run2.sha

diff -u run1.sha run2.sha  # should be identical
shopt -u globstar # disable globstar feature
```
Optional: `--normalize-perms` also normalizes file/dir modes (off by default).

## CLI
```
usage: package.py [-h] -o OUT_DIR [--root ROOT] [-m MATCH] [-s SUBSET] [--reproducible] [--epoch EPOCH]
                  [--normalize-perms] [--list] [-v]
Testcase Bundler
options:
  -h, --help            show this help message and exit
  -o, --out-dir OUT_DIR
                        Path to produce bundled test cases (default: None)
  --root ROOT           Path to root (default: /home/ia31437/Documents/git/pipeline-
                        automation/c2rust/scripts/package)
  -m, --match MATCH     Regex to select test cases by their relative path; can be repeated (default:
                        [])
  -s, --subset SUBSET   Explicit directories to search for tests; can be repeated. Relative to --root
                        unless absolute. (default: [])
  --reproducible        Make output tarballs byte-for-byte reproducible (uses $SOURCE_DATE_EPOCH if
                        set, otherwise 0) (default: False)
  --epoch EPOCH         Override epoch when --reproducible (default: None)
  --normalize-perms     When --reproducible, normalize file/dir modes (default: False)
  --list                List selected test cases and exit (default: False)
  -v, --verbose         Increase verbosity; can be repeated
```
Exit codes
* `0` success (including when some cases are skipped as empty)
* `1` failure (e.g., no cases found, unexpected error during packaging)

## Examples
List cases without writing archives:
```bash
python package.py --root . -o output --list
```
Package only from two subsets and filter for libraries:
```bash
python package.py --root . -o output \
  --subset Public-Tests/B01_organic \
  --subset Hidden-Tests/B01_synthetic \
  -m '_lib' -v
```
Highly verbose (debug) with reproducible output:
```bash
python package.py --root . -o output --reproducible --epoch 1700000000 -vv
```

## Troubleshooting
* No test cases found
  * Check `--root`, and check that your choice of subset and match arguments have at least one test case in their intersection
* Python Error
  * Check that your `python` version is at least 3.11
* Different hashes between machines
  Use `--reproducible` and pin `--epoch` (or set `SOURCE_DATE_EPOCH`). Consider `--normalize-perms` if file modes differ.