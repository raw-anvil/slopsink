# tidycsv 3.0

This release adds a dry-run mode and fixes a data-loss bug with trailing commas. It also has two breaking changes, so read those before upgrading.

## Breaking changes

- **Default output encoding is now UTF-8.** It was previously Latin-1. If anything that reads your output expects Latin-1, add `--encoding latin-1` to keep the old behaviour.
- **Python 3.8 is no longer supported.** The minimum version is now 3.9. Upgrade Python before installing this release if you are on 3.8.

## New features

- **`--dry-run`** prints the changes without writing the file, so you can check them before committing to them.

## Bug fixes

- Files with a trailing comma no longer lose the last column. If you processed such files with an earlier version, check that output for missing data.

## Internal changes

- Split the parser into three modules.
- Bumped the test runner to 8.2.
