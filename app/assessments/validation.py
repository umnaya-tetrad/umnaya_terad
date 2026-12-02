"""Independent, offline mathematics and diversity measurements."""
from __future__ import annotations

import ast
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from fractions import Fraction
import re
from statistics import median

import sympy as sp

from .math_input import equation_signature, parse_equations, render_condition
from .models import Plan, Variant


_FRACTION = re.compile(r"\\(?:dfrac|tfrac|frac)\{([+-]?\d+)\}\{([+-]?\d+)\}")
_RATIONAL = r"[+-]?\d+(?:/[+-]?\d+)?"


def _clean_answer(answer: str) -> str:
    answer = answer.strip().replace("$", "").replace("−", "-")
    answer = re.sub(r"\\(?:left|right|qquad|quad)\b|\\[,;! ]", "", answer)
    answer = _FRACTION.sub(r"\1/\2", re.sub(r"\s+", "", answer))
    return answer.replace("{", "").replace("}", "")


def _fraction(value: str) -> Fraction:
    if "/" in value:
        numerator, denominator = value.split("/")
        return Fraction(int(numerator), int(denominator))
    return Fraction(int(value))


def parse_answer(answer: str, names: tuple[str, ...]) -> frozenset[tuple[Fraction, ...]] | None:
    """Parse only complete keys in the initial topics; track unfamiliar notation."""
    clean = _clean_answer(answer)
    try:
        if len(names) == 2:
            pair = re.fullmatch(rf"(?:\(x,y\)=)?\(({_RATIONAL})[;,]({_RATIONAL})\)", clean)
            if pair is None:
                pair = re.fullmatch(rf"x=({_RATIONAL})[;,]y=({_RATIONAL})", clean)
            return frozenset({tuple(map(_fraction, pair.groups()))}) if pair else None
        fields = re.split("[;,]", clean.removeprefix(r"x\in"))
        values = [re.fullmatch(rf"(?:x(?:_?[12])?=)?({_RATIONAL})", field) for field in fields]
        if 1 <= len(values) <= 2 and all(values):
            return frozenset({(_fraction(value[1]),) for value in values})
    except (ValueError, ZeroDivisionError):
        return None
    return None


def _expression(node: ast.expr, symbols: Mapping[str, sp.Symbol]) -> sp.Expr:
    if isinstance(node, ast.Constant):
        return sp.Integer(node.value)
    if isinstance(node, ast.Name):
        return symbols[node.id]
    if isinstance(node, ast.UnaryOp):
        value = _expression(node.operand, symbols)
        return -value if isinstance(node.op, ast.USub) else value
    left = _expression(node.left, symbols)
    right = _expression(node.right, symbols)
    match node.op:
        case ast.Add():
            return left + right
        case ast.Sub():
            return left - right
        case ast.Mult():
            return left * right
        case ast.Div():
            return left / right
        case ast.Pow():
            return left**right
    raise ValueError("unexpected_expression_operation")


def _shape(node: ast.expr) -> str:
    if isinstance(node, ast.Constant):
        return "#"
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.UnaryOp):
        return _shape(node.operand)
    left, right = _shape(node.left), _shape(node.right)
    if isinstance(node.op, (ast.Add, ast.Sub, ast.Mult)):
        left, right = sorted((left, right))
    operator = "add" if isinstance(node.op, (ast.Add, ast.Sub)) else type(node.op).__name__.lower()
    return f"{operator}({left},{right})"


def _solve(
    equations: list[sp.Expr], names: tuple[str, ...], symbols: dict[str, sp.Symbol], topic_id: str
) -> frozenset[tuple[Fraction, ...]]:
    variables = [symbols[name] for name in names]
    polynomials = [sp.Poly(equation, *variables, domain=sp.QQ) for equation in equations]
    if len(variables) == 2:
        if any(poly.total_degree() != 1 for poly in polynomials):
            raise ValueError("unexpected_system_degree")
        solution = sp.linsolve([poly.as_expr() for poly in polynomials], variables)
        if len(solution) != 1:
            raise ValueError("system_has_no_unique_answer")
        rows = list(solution)
    else:
        expected_degree = 2 if "quadratic" in topic_id else 1
        if polynomials[0].total_degree() != expected_degree:
            raise ValueError("unexpected_equation_degree")
        solution = sp.solveset(polynomials[0].as_expr(), variables[0], domain=sp.S.Reals)
        if not isinstance(solution, sp.FiniteSet):
            raise ValueError("no_finite_real_roots")
        rows = [(root,) for root in solution]
    if any(not value.is_rational for row in rows for value in row):
        raise ValueError("answer_not_rational")
    return frozenset({tuple(Fraction(int(value.p), int(value.q)) for value in row) for row in rows})


def _rule_sources(condition: str) -> tuple[str, ...] | None:
    """Translate the deterministic generator's printed LaTeX subset to equations."""
    parts = condition.split("$")
    if len(parts) != 3:
        return None
    formula = parts[1].removeprefix(r"\begin{cases}").removesuffix(r"\end{cases}")
    formula = re.sub(r"\\frac\{([^{}]+)\}\{([1-9]\d*)\}", r"(\1)/\2", formula)
    formula = re.sub(r"(?<=[0-9xy)])(?=[xy(])", "*", formula)
    return tuple(formula.split(r"\\"))


def evaluate(
    plan: Plan,
    variants: Sequence[Variant],
    equations_by_task: Mapping[str, Sequence[str]] | None = None,
) -> dict:
    positions = {position.id: position for position in plan.positions}
    total = sum(len(variant.tasks) for variant in variants)
    counts = Counter({key: 0 for key in ("match", "mismatch", "unparsed_answer", "unavailable", "invalid_condition")})
    by_difficulty = defaultdict(Counter)
    forms_by_position = defaultdict(set)
    operators_by_position = defaultdict(list)
    conditions = set()
    issues = []
    for variant in variants:
        for task in variant.tasks:
            position = positions[task.position_id]
            names = ("x", "y") if "system" in position.topic_id else ("x",)
            symbols = {name: sp.Symbol(name, real=True) for name in names}
            llm_source = (equations_by_task or {}).get(task.id)
            sources = llm_source
            if sources is None and task.math is not None:
                sources = _rule_sources(task.condition)
            reason = None
            expected = None
            signature = task.condition
            try:
                if sources is None:
                    result = "unavailable"
                else:
                    parsed = parse_equations(sources, names)
                    if llm_source is not None and render_condition(parsed) != task.condition:
                        raise ValueError("wrong_condition_source")
                    forms_by_position[position.id].add(
                        tuple(sorted(tuple(sorted((_shape(lhs), _shape(rhs)))) for lhs, rhs in parsed))
                    )
                    operators_by_position[position.id].append(
                        sum(
                            isinstance(node, ast.BinOp)
                            for pair in parsed for expr in pair for node in ast.walk(expr)
                        )
                    )
                    signature = equation_signature(parsed)
                    equations = [_expression(lhs, symbols) - _expression(rhs, symbols) for lhs, rhs in parsed]
                    expected = _solve(equations, names, symbols, position.topic_id)
                    actual = parse_answer(task.answer, names)
                    result = "unparsed_answer" if actual is None else "match" if actual == expected else "mismatch"
            except (ValueError, TypeError, sp.PolynomialError) as error:
                result, reason = "invalid_condition", str(error)
            conditions.add(signature)
            counts[result] += 1
            by_difficulty[str(position.difficulty)][result] += 1
            if result != "match":
                issues.append(
                    {
                        "variant": variant.number,
                        "position_id": position.id,
                        "condition": task.condition,
                        "answer": task.answer,
                        "expected": [[str(value) for value in row] for row in sorted(expected)] if expected is not None else None,
                        "result": result,
                        "reason": reason,
                    }
                )
    independently_compared = counts["match"] + counts["mismatch"]
    return {
        "variants": len(variants),
        "tasks": total,
        "outcomes": dict(counts),
        "by_difficulty": {key: dict(value) for key, value in by_difficulty.items()},
        "compared_fraction": independently_compared / total if total else None,
        "answer_accuracy": counts["match"] / independently_compared if independently_compared else None,
        "matches_over_all_tasks": counts["match"] / total if total else None,
        "unique_conditions": len(conditions),
        "duplicate_conditions": total - len(conditions),
        "structural_forms_per_position": {key: len(value) for key, value in forms_by_position.items()},
        "operator_counts_per_position": {
            key: {"min": min(values), "median": median(values), "max": max(values)}
            for key, values in operators_by_position.items()
        },
        "structure_method": "normalized_display_expression",
        "issues": issues,
    }
