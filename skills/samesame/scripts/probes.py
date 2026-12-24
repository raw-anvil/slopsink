#!/usr/bin/env python3
"""Generate a mutation list for a simple Python integer comparison.

  probes.py billing.py 'n >= 40' --at 0 39 40 41 100 > probes.json
  probes.py shop/pricing.py 'goods >= FREE_SHIPPING_FROM' --at 4999 5000 5001

Use reachable values for the variable at the comparison, after any adjustments.
This script does not execute the source or change any file. Review the JSON before
passing it to mutate.py. A survivor may mean the input is impossible, the result is
not observed, or no test reached that value.
"""
import argparse
import ast
import json
import sys
from pathlib import Path


def probes(path: Path, condition: str, values: list[int]) -> list[dict]:
    source = path.read_bytes().decode("utf-8")
    if not condition or source.count(condition) != 1:
        raise ValueError("the comparison must appear exactly once as written")
    node = next((n for n in ast.walk(ast.parse(source)) if isinstance(n, ast.Compare)
                 and ast.get_source_segment(source, n) == condition), None)
    if not node or len(node.ops) != 1 or not isinstance(node.left, ast.Name):
        raise ValueError("choose a single comparison with a variable on the left")
    right = node.comparators[0]
    if not (isinstance(right, ast.Name) or (isinstance(right, ast.Constant) and type(right.value) is int)):
        raise ValueError("use an integer or named threshold on the right")
    if not isinstance(node.ops[0], (ast.Gt, ast.GtE, ast.Lt, ast.LtE, ast.Eq, ast.NotEq)):
        raise ValueError("use a numeric comparison")
    variable = node.left.id
    return [
        {"name": f"flip {condition} at {variable}={value}", "file": str(path), "find": condition,
         "replace": f"(({condition}) != ({variable} == {value}))"}
        for value in dict.fromkeys(values)
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("file", type=Path)
    parser.add_argument("condition")
    parser.add_argument("--at", nargs="+", required=True, type=int, metavar="INTEGER")
    args = parser.parse_args()
    try:
        print(json.dumps(probes(args.file, args.condition, args.at), indent=2, ensure_ascii=False))
    except (OSError, ValueError, SyntaxError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    sys.exit(main())
