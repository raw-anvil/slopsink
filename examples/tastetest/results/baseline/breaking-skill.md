# tidycsv 3.0

## Before you upgrade

- **Use Python 3.9 or later.** Python 3.8 is no longer supported.
- **Check anything that reads your output files.** The default output encoding is now UTF-8 instead of Latin-1. To keep the old behaviour, pass `--encoding latin-1`.

## What you'll notice

- New `--dry-run` option prints the changes without writing the file.
- Files with a trailing comma no longer lose the last column.
