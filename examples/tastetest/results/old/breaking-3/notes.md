# tidycsv 3.0

This release has two breaking changes. Check them before you upgrade.

## Breaking changes

- **Output is now UTF-8 by default.** It was Latin-1. If other tools or scripts expect Latin-1 output, pass `--encoding latin-1` to keep the old behaviour.
- **Python 3.8 is no longer supported.** The minimum version is now 3.9. If you are on 3.8, upgrade Python before installing tidycsv 3.0.

## New features

- **Preview changes with `--dry-run`.** It prints the changes tidycsv would make without writing the file.

## Bug fixes

- **Trailing commas:** files with a trailing comma no longer lose their last column.

## Internal changes

- Split the parser into three modules.
- Bumped the test runner to 8.2.
