# tidycsv 3.0

## Before you upgrade

- **Python 3.9 or newer is required.** Python 3.8 is no longer supported.
- **Output is now UTF-8 by default** (it was Latin-1). To keep the old behaviour, use `--encoding latin-1`.

## What you will notice

- New `--dry-run` option prints the changes without writing the file.
- Fixed: files with a trailing comma no longer lose the last column.
