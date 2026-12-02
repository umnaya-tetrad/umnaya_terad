"""Restricted equation syntax for displaying assessment model output."""
from __future__ import annotations

import ast
import re
from collections.abc import Sequence


_CHARACTERS = re.compile(r"[xy0-9+*/^() \t-]+")
_OPERATIONS = (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow)


def parse_expression(expression: str, names: tuple[str, ...]) -> ast.expr:
    if not 1 <= len(expression) <= 140 or not _CHARACTERS.fullmatch(expression):
        raise ValueError("invalid_expression_syntax")
    try:
        tree = ast.parse(expression.strip().replace("^", "**"), mode="eval").body
    except (SyntaxError, RecursionError):
        raise ValueError("invalid_expression_syntax") from None
    if sum(1 for _ in ast.walk(tree)) > 75:
        raise ValueError("expression_too_complex")

    def degree(node: ast.expr, depth: int) -> int:
        if depth > 12:
            raise ValueError("expression_too_complex")
        if isinstance(node, ast.Constant) and type(node.value) is int and 0 <= node.value <= 10000:
            return 0
        if isinstance(node, ast.Name) and node.id in names:
            return 1
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            return degree(node.operand, depth + 1)
        if isinstance(node, ast.BinOp) and isinstance(node.op, _OPERATIONS):
            left = degree(node.left, depth + 1)
            right = degree(node.right, depth + 1)
            if isinstance(node.op, ast.Pow):
                if not isinstance(node.right, ast.Constant) or node.right.value != 2 or left != 1:
                    raise ValueError("invalid_exponent")
                return 2
            if isinstance(node.op, ast.Div):
                divisor = node.right.operand if isinstance(node.right, ast.UnaryOp) else node.right
                if not isinstance(divisor, ast.Constant) or not divisor.value:
                    raise ValueError("invalid_divisor")
                return left
            if isinstance(node.op, ast.Mult):
                return left + right
            return max(left, right)
        raise ValueError("invalid_expression_node")

    if degree(tree, 0) > 2:
        raise ValueError("invalid_expression_degree")
    return tree


def parse_equations(
    equations: Sequence[str], names: tuple[str, ...]
) -> tuple[tuple[ast.expr, ast.expr], ...]:
    if len(equations) != len(names):
        raise ValueError("unexpected_equation_count")
    parsed = []
    for equation in equations:
        sides = equation.split("=")
        if len(sides) != 2:
            raise ValueError("invalid_equation")
        lhs, rhs = (parse_expression(side, names) for side in sides)
        parsed.append((lhs, rhs))
    found = {node.id for pair in parsed for expr in pair for node in ast.walk(expr) if isinstance(node, ast.Name)}
    if found != set(names):
        raise ValueError("missing_variable")
    return tuple(parsed)


def _latex(node: ast.expr, parent_precedence: int = 0) -> str:
    if isinstance(node, ast.Constant):
        return str(node.value)
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.UnaryOp):
        sign = "-" if isinstance(node.op, ast.USub) else "+"
        value, precedence = sign + _latex(node.operand, 4), 3
    elif isinstance(node.op, ast.Div):
        value, precedence = rf"\frac{{{_latex(node.left)}}}{{{_latex(node.right)}}}", 5
    elif isinstance(node.op, ast.Pow):
        value, precedence = rf"{_latex(node.left, 5)}^{{2}}", 4
    elif isinstance(node.op, ast.Mult):
        value, precedence = rf"{_latex(node.left, 2)} \cdot {_latex(node.right, 2)}", 2
    else:
        sign = "-" if isinstance(node.op, ast.Sub) else "+"
        value, precedence = f"{_latex(node.left, 1)} {sign} {_latex(node.right, 2)}", 1
    return rf"\left({value}\right)" if precedence < parent_precedence else value


def render_condition(parsed: Sequence[tuple[ast.expr, ast.expr]]) -> str:
    equations = tuple(f"{_latex(lhs)}={_latex(rhs)}" for lhs, rhs in parsed)
    if len(equations) == 1:
        return f"Решите уравнение ${equations[0]}$."
    lines = r" \\ ".join(equations)
    return rf"Решите систему $\begin{{cases}}{lines}\end{{cases}}$."


def equation_signature(parsed: Sequence[tuple[ast.expr, ast.expr]]) -> tuple[tuple[str, str], ...]:
    def key(node: ast.expr) -> str:
        if isinstance(node, ast.Constant):
            return str(node.value)
        if isinstance(node, ast.Name):
            return node.id
        if isinstance(node, ast.UnaryOp):
            operand = key(node.operand)
            return f"-{operand}" if isinstance(node.op, ast.USub) else operand
        left, right = key(node.left), key(node.right)
        operator = type(node.op).__name__
        if isinstance(node.op, ast.Sub):
            right, operator = f"-{right}", "Add"
        if operator in {"Add", "Mult"}:
            left, right = sorted((left, right))
        return f"{operator}({left},{right})"

    return tuple(sorted(tuple(sorted((key(lhs), key(rhs)))) for lhs, rhs in parsed))
