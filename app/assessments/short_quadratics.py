"""Experimental 20-item quadratic worksheet with uncalibrated time estimates."""

from collections.abc import Iterator
from dataclasses import dataclass
from fractions import Fraction
from itertools import combinations, product
from math import gcd
from random import Random

from .models import Difficulty, MathProblem, Plan, PlanRequest, Position, Task, Variant
from .rules import _new_id, _number, _shift, _terms


_TOPIC = "quadratic_equations"
_GROUPS: tuple[tuple[str, int, Difficulty, int, str], ...] = (
    ("integer_factors", 2, "basic", 1, "Найти оба целых корня готового произведения, равного нулю."),
    ("isolated_square", 2, "basic", 1, "Найти оба корня уравнения вида x² = квадрат небольшого целого числа."),
    ("shifted_square", 2, "standard", 2, "Найти оба корня из готового квадрата (x − h)² = k²."),
    ("small_monic", 2, "standard", 2, "Найти оба небольших целых корня приведенного трехчлена по Виету."),
    ("move_one_term", 4, "advanced", 2, "Изолировать квадрат (x − h)² одним переносом и найти оба корня."),
    ("rational_factors", 4, "advanced", 2, "Прочитать два множителя и найти один целый и один небольшой дробный корень."),
    ("small_nonmonic", 4, "advanced", 2, "Найти оба корня короткого неприведенного трехчлена с малым дискриминантом."),
)


def short_plan() -> Plan:
    request = PlanRequest(grade=8, topic_id=_TOPIC, duration_minutes=40, difficulty="advanced", task_count=20)
    positions = []
    distribution: dict[Difficulty, int] = {"basic": 0, "standard": 0, "advanced": 0}
    for _, count, difficulty, minutes, skill in _GROUPS:
        distribution[difficulty] += count
        for _ in range(count):
            positions.append(Position(
                id=f"p{len(positions) + 1}", topic_id=_TOPIC, difficulty=difficulty, minutes=minutes, skill=skill,
            ))
    reserve_minutes = 4
    return Plan(
        request=request,
        topic_id=_TOPIC,
        title="Квадратные уравнения. Короткий формат",
        positions=positions,
        task_count=len(positions),
        distribution=distribution,
        estimated_minutes=sum(position.minutes for position in positions) + reserve_minutes,
        reserve_minutes=reserve_minutes,
        warnings=["Время решения коротких заданий оценочное и требует проверки в классе."],
    )


@dataclass(frozen=True)
class _Candidate:
    equation: str
    roots: tuple[Fraction, Fraction]
    leading: int = 1


def _candidates(group: str) -> Iterator[_Candidate]:
    integers = range(-6, 7)
    centers = (*range(-5, 0), *range(1, 6))
    if group == "integer_factors":
        for p, q in combinations(integers, 2):
            yield _Candidate(f"({_shift(-p)})({_shift(-q)})=0", (Fraction(p), Fraction(q)))
    elif group == "isolated_square":
        for root, factor in product(range(1, 11), range(1, 4)):
            square = _terms((factor, "x^2"))
            constant = factor * root * root
            roots = (Fraction(-root), Fraction(root))
            yield _Candidate(f"{square}={constant}", roots, factor)
            yield _Candidate(f"{square}-{constant}=0", roots, factor)
        for root in range(11, 21):
            roots = (Fraction(-root), Fraction(root))
            yield _Candidate(f"x^2={root * root}", roots)
            yield _Candidate(f"x^2-{root * root}=0", roots)
    elif group == "shifted_square":
        for center, step in product(centers, range(1, 6)):
            equation = f"({_shift(-center)})^2={step * step}"
            yield _Candidate(equation, (Fraction(center - step), Fraction(center + step)))
    elif group == "small_monic":
        for p, q in combinations(integers, 2):
            if p and q and p + q and abs(p * q) <= 24:
                equation = _terms((1, "x^2"), (-p - q, "x"), (p * q, "")) + "=0"
                yield _Candidate(equation, (Fraction(p), Fraction(q)))
    elif group == "move_one_term":
        for center, step, offset in product(centers, range(1, 6), range(1, 5)):
            square = f"({_shift(-center)})^2"
            roots = (Fraction(center - step), Fraction(center + step))
            yield _Candidate(f"{square}+{offset}={step * step + offset}", roots)
            yield _Candidate(f"{step * step + offset}-{square}={offset}", roots, -1)
    elif group in {"rational_factors", "small_nonmonic"}:
        numerators = (-3, -2, -1, 1, 2, 3)
        integer_roots = (-4, -3, -2, -1, 1, 2, 3, 4)
        for factor, numerator, root in product(range(2, 5), numerators, integer_roots):
            if gcd(factor, numerator) != 1:
                continue
            roots = tuple(sorted((Fraction(numerator, factor), Fraction(root))))
            if group == "rational_factors":
                first = _terms((factor, "x"), (-numerator, ""))
                equation = f"({first})({_shift(-root)})=0"
            else:
                equation = _terms((factor, "x^2"), (-factor * root - numerator, "x"), (root * numerator, "")) + "=0"
            yield _Candidate(equation, roots, factor)
    else:
        raise ValueError(f"Unknown short quadratic family: {group}")


def _task(candidate: _Candidate, position: Position, group: str, rng: Random) -> Task:
    p, q = candidate.roots
    a = candidate.leading
    return Task(
        id=_new_id(rng),
        position_id=position.id,
        condition=f"Решите уравнение ${candidate.equation}$.",
        answer=f"$x_1={_number(p)},\\quad x_2={_number(q)}$",
        template=f"short_quadratic_{group}",
        math=MathProblem(
            variables=["x"],
            equations=[[a, int(-a * (p + q)), int(a * p * q)]],
            solution=[[str(p)], [str(q)]],
        ),
    )


def generate_short(plan: Plan, variant_count: int = 15, seed: int | None = 42) -> list[Variant]:
    """Generate the experimental fixed profile without altering the release planner."""
    if type(variant_count) is not int or not 1 <= variant_count <= 15:
        raise ValueError("Укажите от 1 до 15 вариантов.")
    if plan != short_plan():
        raise ValueError("Этот генератор использует фиксированный план короткого формата.")

    rng = Random(seed)
    pools = {group: list(_candidates(group)) for group, *_ in _GROUPS}
    for pool in pools.values():
        rng.shuffle(pool)
    families = [group for group, count, *_ in _GROUPS for _ in range(count)]
    roots_by_position: dict[str, set[tuple[Fraction, Fraction]]] = {
        position.id: set() for position in plan.positions
    }
    variants = []
    for number in range(1, variant_count + 1):
        used_roots: set[tuple[Fraction, Fraction]] = set()
        tasks = []
        for position, group in zip(plan.positions, families, strict=True):
            pool = pools[group]
            position_roots = roots_by_position[position.id]
            forbidden = used_roots | position_roots
            index = next((i for i, candidate in enumerate(pool) if candidate.roots not in forbidden), None)
            if index is None:
                raise ValueError("Не удалось подобрать разные задания для комплекта.")
            candidate = pool.pop(index)
            used_roots.add(candidate.roots)
            position_roots.add(candidate.roots)
            tasks.append(_task(candidate, position, group, rng))
        variants.append(Variant(id=_new_id(rng), number=number, tasks=tasks))
    return variants
