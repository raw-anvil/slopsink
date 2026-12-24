#!/usr/bin/env python3
"""Use in place of python -m unittest after mutate.py --strict --.

A failing assertion exits 1. Test errors, unexpected successes and runs with
no active tests exit 2. Successful runs exit 0. Inspect failures to confirm
that the assertion actually checks the changed behaviour.
"""
import os
import sys
import unittest


class Result(unittest.TextTestResult):
    # Counting skips is unreliable because a single test may skip several subtests.
    passed = False

    def addSuccess(self, test):
        self.passed = True
        super().addSuccess(test)

    def addSubTest(self, test, subtest, err):
        if err is None:
            self.passed = True
        super().addSubTest(test, subtest, err)


class Runner(unittest.TextTestRunner):
    resultclass = Result


def main() -> int:
    # Resolve the project's tests like python -m unittest, even from a copied skill.
    sys.path.insert(0, os.getcwd())
    try:
        result = unittest.main(module=None, exit=False, testRunner=Runner).result
    except SystemExit as exc:
        # Named imports can exit before unittest builds a result, even with code 0.
        print(f"unittest exited before reporting results (SystemExit: {exc.code}).", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"Cannot run unittest: {exc}", file=sys.stderr)
        return 2
    if result.errors or result.unexpectedSuccesses:
        return 2
    if result.failures:
        return 1
    if not result.passed:
        print("No passing tests to verify the baseline.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
