"""Research-only solver for typed assessment tasks."""

import ast
from collections.abc import Mapping
from fractions import Fraction
import re

import sympy as sp
from sympy.printing.latex import LatexPrinter


_X = sp.Symbol("x", real=True)
_MATH = re.compile(r"[0-9a-z+*/^(), \t-]+")
_MAX_INTEGER = 10_000


class _InvalidDraft(ValueError):
    pass


class _UnsupportedDraft(ValueError):
    pass


class _FormulaPrinter(LatexPrinter):
    def _print_log(self, expr, exp=None):
        if len(expr.args) == 2:
            arg, base = map(self._print, expr.args)
            formula = rf"\log_{{{base}}}\left({arg}\right)"
            if exp is not None:
                return rf"\left({formula}\right)^{{{exp}}}"
            return formula
        return super()._print_log(expr, exp)


def _integer(value: object, *, low: int = -_MAX_INTEGER, high: int = _MAX_INTEGER) -> int:
    if type(value) is not int or not low <= value <= high:
        raise _InvalidDraft("Expected an integer in the supported range.")
    return value


def _literal_integer(node: ast.expr) -> int | None:
    if isinstance(node, ast.Constant) and type(node.value) is int:
        return node.value
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        if isinstance(node.operand, ast.Constant) and type(node.operand.value) is int:
            return -node.operand.value if isinstance(node.op, ast.USub) else node.operand.value
    return None


def _expression_growth(node: ast.expr) -> int:
    if isinstance(node, ast.UnaryOp):
        return _expression_growth(node.operand)
    if isinstance(node, ast.Call):
        return sum(_expression_growth(arg) for arg in node.args)
    if not isinstance(node, ast.BinOp):
        return 1
    left = _expression_growth(node.left)
    right = _expression_growth(node.right)
    if isinstance(node.op, ast.Pow) and (exponent := _literal_integer(node.right)) is not None:
        if _literal_integer(node.left) is not None:
            return 1
        return left * max(1, abs(exponent))
    if isinstance(node.op, (ast.Add, ast.Sub)):
        return max(left, right)
    return left + right


def _fields(draft: Mapping, required: set[str], optional: set[str]) -> None:
    if required - draft.keys():
        raise _InvalidDraft("Some required fields are missing.")
    if draft.keys() - (required | optional | {"kind"}):
        raise _UnsupportedDraft("The task contains fields with unsupported semantics.")


class _Equation:
    def __init__(self) -> None:
        self.conditions: list[tuple[str, sp.Expr]] = []
        self.log_bases: set[int] = set()

    def parse(self, raw: object) -> sp.Expr:
        if not isinstance(raw, str) or not 1 <= len(raw) <= 140:
            raise _InvalidDraft("Expected a short mathematical expression.")
        if not _MATH.fullmatch(raw):
            raise _UnsupportedDraft("The expression uses unsupported syntax.")
        try:
            node = ast.parse(raw.strip().replace("^", "**"), mode="eval").body
        except SyntaxError:
            raise _InvalidDraft("The expression is malformed.") from None
        if sum(1 for _ in ast.walk(node)) > 60 or _expression_growth(node) > 16:
            raise _UnsupportedDraft("The expression exceeds the prototype complexity limit.")
        return self.build(node, 0)

    def build(self, node: ast.expr, depth: int) -> sp.Expr:
        if depth > 12:
            raise _UnsupportedDraft("The expression exceeds the prototype nesting limit.")
        if isinstance(node, ast.Constant):
            return sp.Integer(_integer(node.value, low=0))
        if isinstance(node, ast.Name) and node.id == "x":
            return _X
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            value = self.build(node.operand, depth + 1)
            return value if isinstance(node.op, ast.UAdd) else -value
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
            return self.call(node.func.id, node.args, depth)
        if not isinstance(node, ast.BinOp):
            raise _UnsupportedDraft("Only real equations in x and supported operations can be checked.")

        left = self.build(node.left, depth + 1)
        if isinstance(node.op, ast.Pow):
            return self.power(left, node.right, depth)
        right = self.build(node.right, depth + 1)
        if isinstance(node.op, ast.Add):
            return sp.Add(left, right, evaluate=False)
        if isinstance(node.op, ast.Sub):
            return sp.Add(left, -right, evaluate=False)
        if isinstance(node.op, ast.Mult):
            return sp.Mul(left, right, evaluate=False)
        if isinstance(node.op, ast.Div):
            if sp.simplify(right).is_zero is True:
                raise _InvalidDraft("The expression divides by zero.")
            self.conditions.append(("nonzero", right))
            reciprocal = sp.Pow(right, -1, evaluate=False)
            return reciprocal if left == sp.S.One else sp.Mul(left, reciprocal, evaluate=False)
        raise _UnsupportedDraft("The expression uses an unsupported operator.")

    def power(self, base: sp.Expr, exponent_node: ast.expr, depth: int) -> sp.Expr:
        literal = _literal_integer(exponent_node)
        fixed_base = isinstance(base, sp.Integer) and 2 <= base <= 100
        if literal is not None:
            if abs(literal) > (30 if fixed_base else 4):
                raise _UnsupportedDraft("Integer powers outside the supported range are not checked.")
            exponent = sp.Integer(literal)
        elif fixed_base:
            if any(isinstance(n, ast.Call) for n in ast.walk(exponent_node)):
                raise _UnsupportedDraft("A function in an exponent is outside the prototype scope.")
            exponent = self.build(exponent_node, depth + 1)
            if not exponent.is_polynomial(_X) or sp.degree(exponent, _X) != 1:
                raise _UnsupportedDraft("Only a linear exponent on a fixed integer base is supported.")
        else:
            raise _UnsupportedDraft("This power is outside the prototype scope.")
        if exponent.is_nonpositive is True:
            if sp.simplify(base).is_zero is True:
                raise _InvalidDraft("Zero cannot be raised to this power.")
            self.conditions.append(("nonzero", base))
        return sp.Pow(base, exponent, evaluate=False)

    def call(self, name: str, args: list[ast.expr], depth: int) -> sp.Expr:
        if name == "sqrt" and len(args) == 1:
            value = self.build(args[0], depth + 1)
            self.conditions.append(("nonnegative", value))
            return sp.Pow(value, sp.Rational(1, 2), evaluate=False)
        if name == "log" and len(args) == 2 and isinstance(args[1], ast.Constant):
            base = _integer(args[1].value, low=2, high=100)
            value = self.build(args[0], depth + 1)
            self.conditions.append(("positive", value))
            self.log_bases.add(base)
            return sp.log(value, base, evaluate=False)
        raise _UnsupportedDraft("Only square roots and logarithms with a fixed integer base are supported.")


def _equation(draft: Mapping) -> dict:
    _fields(draft, {"left", "right"}, {"exclude"})
    excluded = draft.get("exclude", [])
    if not isinstance(excluded, list) or len(excluded) > 12:
        raise _InvalidDraft("Expected a short list of excluded real integers.")
    excluded = {_integer(value) for value in excluded}
    equation = _Equation()
    left = equation.parse(draft["left"])
    right = equation.parse(draft["right"])
    original = left - right
    reduced = original.doit()
    if len(equation.log_bases) == 1:
        base, = equation.log_bases
        # All original logarithm arguments are checked for positivity below.
        reduced = sp.logcombine(sp.expand(reduced * sp.log(base)), force=True)
    roots = sp.solveset(reduced, _X, domain=sp.S.Reals)
    if roots != sp.S.EmptySet and not isinstance(roots, sp.FiniteSet):
        raise _UnsupportedDraft("The solver did not prove a finite, complete solution set.")

    answers = []
    for root in roots:
        if root in excluded:
            continue
        allowed = []
        for relation, part in equation.conditions:
            value = sp.simplify(part.subs(_X, root).doit())
            valid = {
                "nonzero": value.is_nonzero,
                "nonnegative": value.is_nonnegative,
                "positive": value.is_positive,
            }[relation]
            allowed.append(valid)
        if False in allowed:
            continue
        if None in allowed:
            raise _UnsupportedDraft("A candidate could not be checked against the original domain.")
        agrees = sp.simplify(original.subs(_X, root).doit()).is_zero
        if agrees is None or root.is_real is not True:
            raise _UnsupportedDraft("A candidate could not be verified in the original equation.")
        if agrees:
            answers.append(root)

    printer = _FormulaPrinter()
    rendered = f"{printer.doprint(left)}={printer.doprint(right)}"
    if excluded:
        exclusions = ", ".join(rf"x\ne {value}" for value in sorted(excluded))
        rendered += rf"\quad({exclusions})"
    answers.sort(key=lambda root: (sp.N(root, 20), sp.default_sort_key(root)))
    return {"status": "verified", "answer": [str(root) for root in answers], "latex": rendered}


def _loan(draft: Mapping) -> dict:
    _fields(draft, {"principal", "annual_rate_pct", "years", "ask"}, {"schedule"})
    if draft.get("schedule", "equal_principal_annual") != "equal_principal_annual":
        raise _UnsupportedDraft("Only equal annual shares of the initial principal are supported.")
    principal = _integer(draft["principal"], low=1, high=100_000_000)
    annual_rate = _integer(draft["annual_rate_pct"], low=0, high=100)
    years = _integer(draft["years"], low=1, high=30)
    ask = draft["ask"]
    if ask not in ("total_paid", "total_interest"):
        raise _UnsupportedDraft("The requested loan quantity is outside the prototype scope.")
    share = Fraction(principal, years)
    interest = sum(Fraction(annual_rate, 100) * (principal - step * share) for step in range(years))
    result = interest + principal if ask == "total_paid" else interest
    return {"status": "verified", "answer": [str(result)]}


def _parameter_abs(draft: Mapping) -> dict:
    _fields(draft, {"center", "coefficient", "constant", "open_bounds"}, set())
    center = _integer(draft["center"])
    coefficient = _integer(draft["coefficient"])
    constant = _integer(draft["constant"])
    bounds = draft["open_bounds"]
    if not isinstance(bounds, list) or len(bounds) != 2 or coefficient == 0:
        raise _InvalidDraft("Expected two bounds and a nonzero parameter coefficient.")
    left, right = map(_integer, bounds)
    if left >= right:
        raise _InvalidDraft("The open interval is empty.")
    distance = min(center - left, right - center)
    if distance <= 0:
        return {"status": "verified", "answer": []}
    lo, hi = sorted((Fraction(-constant, coefficient), Fraction(distance - constant, coefficient)))
    return {"status": "verified", "answer": [f"({lo};{hi})"]}


def solve_draft(draft: dict) -> dict:
    """Solve known typed tasks, returning no claimed answer if completeness is unclear."""
    solver = {"equation": _equation, "loan": _loan, "parameter_abs": _parameter_abs}
    try:
        if not isinstance(draft, dict) or not isinstance(draft.get("kind"), str):
            raise _InvalidDraft("Expected a task object with a kind.")
        kind = draft["kind"]
        if kind not in solver:
            raise _UnsupportedDraft("The task kind is outside the prototype scope.")
        return solver[kind](draft)
    except _InvalidDraft as error:
        return {"status": "invalid", "answer": [], "reason": str(error)}
    except _UnsupportedDraft as error:
        return {"status": "unsupported", "answer": [], "reason": str(error)}
    except (NotImplementedError, RecursionError, TypeError, ValueError):
        return {"status": "unsupported", "answer": [], "reason": "The solver could not verify this task."}
