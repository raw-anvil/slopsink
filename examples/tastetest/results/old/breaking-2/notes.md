# tidycsv 3.0

This release changes the default output encoding to UTF-8, drops Python 3.8, adds a `--dry-run` option and fixes a data loss bug.

## Breaking changes

- **Output is now UTF-8 by default.** It was previously Latin-1. If other tools or scripts expect Latin-1 output, pass `--encoding latin-1` to keep the old behaviour.
- **Python 3.8 is no longer supported.** The minimum version is now Python 3.9. Upgrade Python before upgrading tidycsv.

## New features

- **`--dry-run`** prints the changes tidycsv would make without writing the file, so you can review them first.

## Bug fixes

- **Trailing commas no longer cause data loss.** Files with a trailing comma no longer lose their last column.

## Internal changes

- Split the parser into three modules.
- Updated the test runner to 8.2.
