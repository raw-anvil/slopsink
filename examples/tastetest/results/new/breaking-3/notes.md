# tidycsv 3.0

## Before you upgrade

- **Check your Python version.** Python 3.8 is no longer supported; 3.9 is the minimum.
- **Check your output encoding.** The default is now UTF-8 (it was Latin-1). To keep the old behaviour, use `--encoding latin-1`.

## What you will notice

- New: `--dry-run` prints the changes without writing the file.
- Fixed: files with a trailing comma no longer lose the last column.
