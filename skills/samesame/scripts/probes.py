#!/usr/bin/env python3
"""Generate a mutation list for a simple Python integer comparison.

  probes.py billing.py 'n >= 40' --at 0 39 40 41 100 > probes.json
  probes.py billing.py 'n >= 40' --at 39 40 --split-by member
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


def probes(path: Path, condition: str, values: list[int], split_by: str | None = None) -> list[dict]:
    source = path.read_bytes().decode("utf-8")
    if not condition or source.count(condition) != 1:
        raise ValueError("the comparison must appear exactly once as written")
    tree = ast.parse(source)
    node = next((n for n in ast.walk(tree) if isinstance(n, ast.Compare)
                 and ast.get_source_segment(source, n) == condition), None)
    if not node or len(node.ops) != 1 or not isinstance(node.left, ast.Name):
        raise ValueError("choose a single comparison with a variable on the left")
    right = node.comparators[0]
    # Signed integer literals are unary expressions in Python's AST.
    literal = right.operand if isinstance(right, ast.UnaryOp) and isinstance(right.op, (ast.USub, ast.UAdd)) else right
    if not isinstance(right, ast.Name) and not (isinstance(literal, ast.Constant) and type(literal.value) is int):
        raise ValueError("use an integer or named threshold on the right")
    if not isinstance(node.ops[0], (ast.Gt, ast.GtE, ast.Lt, ast.LtE, ast.Eq, ast.NotEq)):
        raise ValueError("use a numeric comparison")
    variable = node.left.id
    if split_by is not None:
        parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
        owner = node
        while owner in parents and not isinstance(owner, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            child, owner = owner, parents[owner]
        if not isinstance(owner, (ast.FunctionDef, ast.AsyncFunctionDef)) or child not in owner.body:
            raise ValueError("--split-by needs a comparison inside a function")
        args = owner.args
        params = {p.arg for p in args.posonlyargs + args.args + args.kwonlyargs}
        if split_by not in params or split_by in (variable, getattr(right, "id", None)):
            raise ValueError("--split-by needs a separate boolean parameter of the enclosing function")
    changes = []
    for value in dict.fromkeys(values):
        for flag in ((False, True) if split_by else (None,)):
            name = f"flip {condition} at {variable}={value}"
            selected = f"{variable} == {value}"
            if split_by:
                name += f", {split_by}={flag}"
                selected += f" and {split_by} is {flag}"
            changes.append({"name": name, "file": str(path), "find": condition,
                            "replace": f"(({condition}) != ({selected}))"})
    return changes


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("file", type=Path)
    parser.add_argument("condition")
    parser.add_argument("--at", nargs="+", required=True, type=int, metavar="INTEGER")
    parser.add_argument("--split-by", metavar="FLAG", help="probe False and True separately for a boolean parameter")
    args = parser.parse_args()
    try:
        print(json.dumps(probes(args.file, args.condition, args.at, args.split_by), indent=2, ensure_ascii=False))
    except (OSError, ValueError, SyntaxError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    sys.exit(main())
