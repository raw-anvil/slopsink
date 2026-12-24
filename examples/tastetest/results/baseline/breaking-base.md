# tidycsv 3.0

## Breaking changes

- **The default output encoding is now UTF-8** (previously Latin-1). To keep the old behaviour, pass `--encoding latin-1`.
- **Python 3.8 is no longer supported.** The minimum version is now 3.9.

## New features

- `--dry-run` prints the changes without writing the file.

## Bug fixes

- Files with a trailing comma no longer lose the last column.

## Internal

- Split the parser into three modules.
- Bumped the test runner to 8.2.
