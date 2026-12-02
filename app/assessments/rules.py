from dataclasses import dataclass
from fractions import Fraction
from math import gcd
from random import Random
from uuid import UUID

from .models import MathProblem, Plan, Position, Task, Variant


_NONZERO = tuple(range(-12, 0)) + tuple(range(1, 13))
_FAMILY_COUNT = 3


@dataclass(frozen=True)
class _Exercise:
    equation: str
    answer: str
    template: str
    math: MathProblem


def _terms(*items: tuple[int, str]) -> str:
    output = ""
    for coefficient, symbol in items:
        if coefficient == 0:
            continue
        magnitude = abs(coefficient)
        if output:
            output += "+" if coefficient > 0 else "-"
        elif coefficient < 0:
            output = "-"
        output += symbol if magnitude == 1 and symbol else f"{magnitude}{symbol}"
    return output or "0"


def _shift(amount: int) -> str:
    return _terms((1, "x"), (amount, ""))


def _number(value: Fraction) -> str:
    if value.denominator == 1:
        return str(value.numerator)
    sign = "-" if value < 0 else ""
    return f"{sign}\\frac{{{abs(value.numerator)}}}{{{value.denominator}}}"


def _linear(position: Position, rng: Random, family: int) -> _Exercise:
    root = rng.choice(_NONZERO)
    a = rng.randint(2, 8)
    b = rng.choice(_NONZERO)
    coefficient = a

    if position.difficulty == "basic":
        if family == 0:
            equation = f"{a}x={a * root}"
            template = "multiplication"
        elif family == 1:
            equation = f"{_shift(b)}={root + b}"
            coefficient = 1
            template = "translation"
        else:
            equation = f"{_terms((b, ''), (-1, 'x'))}={b - root}"
            coefficient = -1
            template = "subtraction"
    elif position.difficulty == "standard":
        if family == 0:
            equation = f"{_terms((a, 'x'), (b, ''))}={a * root + b}"
            template = "affine"
        elif family == 1:
            equation = f"{a}({_shift(b)})={a * (root + b)}"
            template = "product"
        else:
            quotient = rng.choice(_NONZERO)
            root = a * quotient - b
            equation = f"\\frac{{{_shift(b)}}}{{{a}}}={quotient}"
            coefficient = 1
            template = "quotient"
    else:
        d = rng.choice([value for value in range(2, 9) if value != a])
        c = rng.choice(_NONZERO)
        coefficient = a - d
        if family == 0:
            left = _terms((a, f"({_shift(b)})"), (c, ""))
            right = _terms((d, "x"), (coefficient * root + a * b + c, ""))
            template = "product_left"
        elif family == 1:
            left = _terms((a, "x"), (c, ""))
            right = _terms((d, f"({_shift(b)})"), (coefficient * root + c - d * b, ""))
            template = "product_right"
        else:
            left = f"{a}({_shift(b)})"
            right = _terms((d, f"({_shift(c)})"), (coefficient * root + a * b - d * c, ""))
            template = "two_products"
        equation = f"{left}={right}"

    return _Exercise(
        equation,
        f"x={root}",
        f"linear_{template}",
        MathProblem(variables=["x"], equations=[[0, coefficient, -coefficient * root]], solution=[[str(root)]]),
    )


def _system(position: Position, rng: Random, family: int) -> _Exercise:
    x, y = rng.choice(_NONZERO), rng.choice(_NONZERO)
    a = rng.randint(2, 5)

    if position.difficulty == "basic":
        if family == 0:
            first = (1, 1)
            second = (1, -1)
            form = f"x+y={x+y}\\\\x-y={x-y}"
            template = "opposite_units"
        elif family == 1:
            b = rng.randint(2, 5)
            first = (1, -1)
            second = (1, b)
            form = f"x={_terms((1, 'y'), (x-y, ''))}\\\\{_terms((1, 'x'), (b, 'y'))}={x+b*y}"
            template = "isolated_x"
        else:
            first = (-a, 1)
            second = (1, -1)
            form = f"y={_terms((a, 'x'), (y-a*x, ''))}\\\\x-y={x-y}"
            template = "isolated_y"
    elif position.difficulty == "standard":
        b = rng.randint(2, 5)
        if family == 0:
            first = (a, b)
            second = (a + rng.randint(2, 4), b)
            template = "common_y"
        elif family == 1:
            first = (a, b)
            second = (-a, b + rng.randint(1, 4))
            template = "opposite_x"
        else:
            first = (1, b)
            second = (a, b - 1)
            template = "unit_x"
        form = _system_equations(first, second, x, y)
    else:
        # Advanced systems require scaling before elimination.
        b = rng.choice([value for value in range(2, 6) if a not in (value, value + 2)])
        first = (a, a + 1)
        second = (b + 2, -(b + 1))
        if family == 0:
            form = _system_equations(first, second, x, y)
            template = "both_scaled"
        elif family == 1:
            rhs = rng.randint(2, 5)
            first_row = _terms((a + rhs, "x"), (a + 1, "y"))
            first_result = _terms((rhs, "x"), (a*x + (a + 1)*y, ""))
            form = f"{first_row}={first_result}\\\\{_system_row(second, x, y)}"
            template = "variable_both_sides"
        else:
            form = f"{a}(x+y)+y={a*x+(a+1)*y}\\\\{_system_row(second, x, y)}"
            template = "grouped_variables"

    return _Exercise(
        f"\\begin{{cases}}{form}\\end{{cases}}",
        f"(x,y)=({x};{y})",
        f"system_{template}",
        MathProblem(
            variables=["x", "y"],
            equations=[[i, j, -(i * x + j * y)] for i, j in (first, second)],
            solution=[[str(x), str(y)]],
        ),
    )


def _system_row(row: tuple[int, int], x: int, y: int) -> str:
    a, b = row
    return f"{_terms((a, 'x'), (b, 'y'))}={a * x + b * y}"


def _system_equations(first: tuple[int, int], second: tuple[int, int], x: int, y: int) -> str:
    return f"{_system_row(first, x, y)}\\\\{_system_row(second, x, y)}"


def _quadratic(position: Position, rng: Random, family: int) -> _Exercise:
    r = rng.choice(_NONZERO)
    a = 1
    if position.difficulty == "basic":
        a = rng.randint(1, 6)
        if family == 0:
            p, q = -abs(r), abs(r)
            equation = f"{_terms((a, 'x^2'))}={a * r * r}"
            template = "isolated_square"
        elif family == 1:
            p, q = 0, r
            equation = f"{_terms((a, 'x^2'))}={_terms((a * r, 'x'))}"
            template = "zero_constant"
        else:
            p, q = 0, r
            equation = f"x({_terms((a, 'x'), (-a * r, ''))})=0"
            template = "zero_product"
        b, c = -a * (p + q), a * p * q
        roots = (Fraction(p), Fraction(q))
    elif position.difficulty == "standard":
        p = r
        q = rng.choice([value for value in _NONZERO if value not in (p, -p)])
        b, c = -(p + q), p * q
        if family == 0:
            equation = f"{_terms((1, 'x^2'), (b, 'x'), (c, ''))}=0"
            template = "monic"
        elif family == 1:
            equation = f"{_terms((1, 'x^2'), (c, ''))}={_terms((-b, 'x'))}"
            template = "monic_split_linear"
        else:
            shift = rng.choice(_NONZERO)
            equation = f"{_terms((1, 'x^2'), (b, 'x'), (c + shift, ''))}={shift}"
            template = "monic_offset"
        roots = (Fraction(p), Fraction(q))
    else:
        a = rng.randint(2, 6)
        numerator = rng.choice([value for value in _NONZERO if gcd(value, a) == 1])
        b, c = -(a * r + numerator), r * numerator
        if family == 0:
            equation = f"{_terms((a, 'x^2'), (b, 'x'), (c, ''))}=0"
            template = "nonmonic"
        elif family == 1:
            shift = rng.choice([value for value in _NONZERO if b + value != 0])
            left = _terms((a, "x^2"), (b + shift, "x"))
            right = _terms((shift, "x"), (-c, ""))
            equation = f"{left}={right}"
            template = "nonmonic_split"
        else:
            display_numerator = rng.choice([
                value for value in _NONZERO if gcd(value, a) == 1 and value != numerator
            ])
            offset = rng.choice([
                value for value in _NONZERO if value != -r and a * value - display_numerator != b
            ])
            # Build the affine right side by subtracting the target polynomial
            # from a product that shares neither of its roots.
            factor = _terms((a, "x"), (-display_numerator, ""))
            right = _terms((a * offset - display_numerator - b, "x"), (-display_numerator * offset - c, ""))
            equation = f"({factor})({_shift(offset)})={right}"
            template = "nonmonic_product"
        roots = (Fraction(r), Fraction(numerator, a))

    smaller, larger = sorted(roots)
    return _Exercise(
        equation,
        f"x_1={_number(smaller)},\\quad x_2={_number(larger)}",
        f"quadratic_{template}",
        MathProblem(
            variables=["x"],
            equations=[[a, b, c]],
            solution=[[str(smaller)], [str(larger)]],
        ),
    )


_BUILDERS = {
    "linear_equations": _linear,
    "linear_systems": _system,
    "quadratic_equations": _quadratic,
}


def _new_id(rng: Random) -> str:
    return str(UUID(int=rng.getrandbits(128), version=4))


def _roots(problem: MathProblem) -> tuple[str, ...]:
    return tuple(row[0] for row in problem.solution)


def _task(
    position: Position, rng: Random, family: int, used: set[str], *, task_id: str | None = None,
    forbidden_roots: set[tuple[str, ...]] | None = None,
) -> Task:
    builder = _BUILDERS[position.topic_id]
    instruction = "Решите систему" if position.topic_id == "linear_systems" else "Решите уравнение"
    for attempt in range(256):
        exercise = builder(position, rng, (family + attempt) % _FAMILY_COUNT)
        condition = f"{instruction} $" + exercise.equation + "$."
        if condition in used:
            continue
        if forbidden_roots is not None and _roots(exercise.math) in forbidden_roots:
            continue
        used.add(condition)
        return Task(
            id=task_id or _new_id(rng),
            position_id=position.id,
            condition=condition,
            answer="$" + exercise.answer + "$",
            template=exercise.template,
            math=exercise.math,
        )
    raise ValueError("Не удалось подобрать разные задания для комплекта.")


def generate(plan: Plan, variant_count: int = 15, seed: int | None = None) -> list[Variant]:
    return generate_positions(plan.positions, variant_count, seed)


def generate_positions(positions: list[Position], variant_count: int, seed: int | None = None) -> list[Variant]:
    if type(variant_count) is not int or not 1 <= variant_count <= 15:
        raise ValueError("Укажите от 1 до 15 вариантов.")
    if not positions:
        raise ValueError("В плане должно быть хотя бы одно задание.")

    rng = Random(seed)
    used: set[str] = set()
    roots_by_position: dict[str, set[tuple[str, ...]]] = {
        position.id: set() for position in positions
    }
    variants = []
    for number in range(1, variant_count + 1):
        variant_id = _new_id(rng)
        roots_in_variant: set[tuple[str, ...]] = set()
        tasks = []
        for index, position in enumerate(positions):
            quadratic = position.topic_id == "quadratic_equations"
            position_roots = roots_by_position[position.id]
            task = _task(
                position, rng, (number + index) % _FAMILY_COUNT, used,
                forbidden_roots=roots_in_variant | position_roots if quadratic else None,
            )
            if quadratic and task.math is not None:
                roots = _roots(task.math)
                roots_in_variant.add(roots)
                position_roots.add(roots)
            tasks.append(task)
        variants.append(Variant(id=variant_id, number=number, tasks=tasks))
    return variants


def replace(plan: Plan, variants: list[Variant], variant_id: str, task_id: str) -> Task:
    variant = next((item for item in variants if item.id == variant_id), None)
    task = next((item for item in variant.tasks if item.id == task_id), None) if variant else None
    if task is None:
        raise ValueError("Задание не найдено в выбранном варианте.")
    position = next((item for item in plan.positions if item.id == task.position_id), None)
    if position is None:
        raise ValueError("Позиция задания не найдена в плане.")
    if position.topic_id not in _BUILDERS:
        raise ValueError("Для этого задания доступна замена через ИИ или ручная правка.")
    used = {item.condition for version in variants for item in version.tasks}
    rng = Random()
    forbidden_roots = None
    if position.topic_id == "quadratic_equations":
        quadratic_positions = {item.id for item in plan.positions if item.topic_id == "quadratic_equations"}
        forbidden_roots = {
            _roots(item.math) for version in variants for item in version.tasks
            if item.math is not None and item.position_id in quadratic_positions
            and (version.id == variant_id or item.position_id == position.id)
        }
    return _task(
        position, rng, rng.randrange(_FAMILY_COUNT), used,
        task_id=task.id, forbidden_roots=forbidden_roots,
    )
