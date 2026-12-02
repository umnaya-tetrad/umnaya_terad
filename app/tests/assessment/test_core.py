import ast
import operator
import re
from fractions import Fraction

import pytest
from pydantic import ValidationError

from assessments.models import PlanRequest
from assessments.planner import build_plan, catalog
from assessments.rules import generate, replace


_TOPICS = [(7, "linear_equations"), (7, "linear_systems"), (8, "quadratic_equations")]
_DIFFICULTIES = ["basic", "standard", "advanced"]


def _request(**kwargs):
    return PlanRequest(**({
        "grade": 8,
        "topic_id": "quadratic_equations",
        "duration_minutes": 40,
        "difficulty": "advanced",
    } | kwargs))


def _evaluate(latex, values):
    text = re.sub(r"\\frac\{([^{}]+)\}\{([^{}]+)\}", r"(\1)/(\2)", latex)
    text = re.sub(r"(?<=[\dxy)])(?=[xy(])", "*", text.replace("^", "**"))
    operators = {
        ast.Add: operator.add,
        ast.Sub: operator.sub,
        ast.Mult: operator.mul,
        ast.Div: operator.truediv,
        ast.Pow: operator.pow,
    }

    def visit(node):
        if isinstance(node, ast.Constant):
            return Fraction(node.value)
        if isinstance(node, ast.Name):
            return values[node.id]
        if isinstance(node, ast.UnaryOp):
            assert isinstance(node.op, ast.USub)
            return -visit(node.operand)
        assert isinstance(node, ast.BinOp)
        return operators[type(node.op)](visit(node.left), visit(node.right))

    return visit(ast.parse(text, mode="eval").body)


def test_catalog_and_free_topic_normalization():
    assert {topic.id for topic in catalog()} == {topic_id for _, topic_id in _TOPICS}
    request = _request(topic_id=None, topic_text="  Уравнения  второй степени! ")

    plan = build_plan(request)

    assert plan.topic_id == "quadratic_equations"
    assert plan.request.topic_text == "Уравнения  второй степени!"
    assert build_plan(request) == plan


@pytest.mark.parametrize("changes", [
    {"grade": 7},
    {"topic_text": "Линейные системы"},
])
def test_unavailable_or_conflicting_topic_is_not_silently_substituted(changes):
    with pytest.raises(ValueError):
        build_plan(_request(**changes))


@pytest.mark.parametrize(("grade", "topic"), [(10, "Логарифмы"), (8, "Квадратные уравнения без Виета")])
def test_custom_topic_keeps_the_full_request(grade, topic):
    plan = build_plan(_request(grade=grade, topic_id=None, topic_text=topic))
    assert plan.topic_id == "free"
    assert plan.title == plan.request.topic_text == topic
    assert plan.task_count == sum(plan.distribution.values())
    assert plan.estimated_minutes <= 40


def test_multi_topic_plan_keeps_manual_counts_and_fills_remaining_time():
    request = _request(topic_id=None, duration_minutes=42, topics=[
        {"topic_id": "linear_equations", "task_count": 2},
        {"topic_text": "Логарифмы"},
        {"topic_text": "Квадратные уравнения без Виета"},
    ])
    plan = build_plan(request)
    assert plan.topic_id == "multi"
    assert build_plan(request) == plan
    counts = [topic.task_count for topic in plan.topic_breakdown]
    assert counts == [2, 2, 1]
    assert plan.task_count == sum(counts)
    assert plan.estimated_minutes <= 42
    assert [position.topic_ref for position in plan.positions] == ["t1", "t2", "t3", "t1", "t2"]
    assert [position.difficulty for position in plan.positions] == ["standard"] * 2 + ["advanced"] * 3


def test_multi_topic_plan_respects_manual_counts_even_when_they_exceed_the_time():
    plan = build_plan(_request(topic_id=None, duration_minutes=1, topics=[
        {"topic_id": "linear_equations", "task_count": 1},
        {"topic_id": "linear_systems", "task_count": 2},
    ]))
    assert [topic.task_count for topic in plan.topic_breakdown] == [1, 2]
    assert plan.estimated_minutes > 1
    assert plan.warnings


def test_multi_topic_plan_can_choose_the_count_for_every_topic():
    plan = build_plan(_request(topic_id=None, duration_minutes=45, difficulty="standard", topics=[
        {"topic_id": "linear_equations"}, {"topic_id": "quadratic_equations"},
    ]))
    first, second = [topic.task_count for topic in plan.topic_breakdown]
    assert first >= second >= 1 and first - second <= 1
    assert plan.estimated_minutes <= 45
    assert plan.task_count == first + second


def test_multi_topic_plan_rejects_duplicate_alias_and_enforces_total_limit():
    with pytest.raises(ValueError, match="несколько раз"):
        build_plan(_request(topic_id=None, topics=[
            {"topic_id": "quadratic_equations"}, {"topic_text": "уравнения второй степени"},
        ]))
    with pytest.raises(ValidationError, match="20 заданий"):
        _request(topic_id=None, topics=[
            {"topic_id": "linear_equations", "task_count": 20}, {"topic_id": "linear_systems"},
        ])


@pytest.mark.parametrize("changes", [
    {"topic_id": None},
    {"task_count": True},
    {"task_count": 0},
    {"duration_minutes": -1},
    {"difficulty": "unknown"},
])
def test_invalid_requests_are_rejected(changes):
    with pytest.raises(ValidationError):
        _request(**changes)


def test_recommendation_is_separate_from_manual_count_and_visible_before_generation():
    plan = build_plan(_request())
    assert plan.request.task_count is None
    assert plan.task_count == 5
    assert plan.distribution == {"basic": 0, "standard": 2, "advanced": 3}
    assert [position.difficulty for position in plan.positions] == ["standard"] * 2 + ["advanced"] * 3
    assert plan.estimated_minutes == plan.reserve_minutes + sum(position.minutes for position in plan.positions)
    assert plan.estimated_minutes <= 40
    assert not plan.warnings

    manual = build_plan(_request(task_count=7, duration_minutes=12))
    assert manual.task_count == manual.request.task_count == 7
    assert manual.estimated_minutes > manual.request.duration_minutes
    assert manual.warnings


def test_minimum_plan_warns_when_time_is_too_short():
    plan = build_plan(_request(duration_minutes=1))
    assert plan.task_count == 1
    assert plan.positions[0].difficulty == "advanced"
    assert plan.warnings


@pytest.mark.parametrize("grade,topic_id", _TOPICS)
@pytest.mark.parametrize("difficulty", _DIFFICULTIES)
def test_full_variants_have_unique_conditions_and_correct_complete_keys(grade, topic_id, difficulty):
    plan = build_plan(_request(grade=grade, topic_id=topic_id, difficulty=difficulty, task_count=5))

    variants = generate(plan, seed=103)

    assert variants == generate(plan, seed=103)
    assert [variant.number for variant in variants] == list(range(1, 16))
    assert len({variant.id for variant in variants}) == 15
    all_tasks = [task for variant in variants for task in variant.tasks]
    assert len({task.condition for task in all_tasks}) == len({task.id for task in all_tasks}) == 75
    for variant in variants:
        assert [task.position_id for task in variant.tasks] == [position.id for position in plan.positions]
    for index in range(plan.task_count):
        assert len({variant.tasks[index].template for variant in variants}) > 1
    position_levels = {position.id: position.difficulty for position in plan.positions}
    for task in all_tasks:
        problem = task.math
        assert problem is not None
        equation = task.condition.split("$")[1]
        if problem.variables == ["x", "y"]:
            first, second = problem.equations
            assert first[0] * second[1] - second[0] * first[1] != 0
            if position_levels[task.position_id] == "advanced":
                assert abs(first[0]) != abs(second[0])
                assert abs(first[1]) != abs(second[1])
            assert len(problem.solution) == 1
            assert task.answer == "$(x,y)=(" + ";".join(problem.solution[0]) + ")$"
            rows = equation.removeprefix(r"\begin{cases}").removesuffix(r"\end{cases}").split(r"\\")
        else:
            (a, b, c), = problem.equations
            assert len(problem.solution) == (2 if a else 1)
            roots = [Fraction(row[0]) for row in problem.solution]
            assert sorted(set(roots)) == roots
            if a:
                assert sum(roots) == Fraction(-b, a)
                assert roots[0] * roots[1] == Fraction(c, a)
                answer = task.answer.strip("$").split(r",\quad ")
                assert [part.partition("=")[0] for part in answer] == ["x_1", "x_2"]
                assert [_evaluate(part.partition("=")[2], {}) for part in answer] == roots
                if task.template == "quadratic_nonmonic_product":
                    left = equation.partition("=")[0]
                    assert all(_evaluate(left, {"x": root}) != 0 for root in roots)
            else:
                assert task.answer == f"$x={roots[0]}$"
            rows = [equation]
        for solution in problem.solution:
            values = dict(zip(problem.variables, map(Fraction, solution), strict=True))
            for row in rows:
                left, right = row.split("=")
                assert _evaluate(left, values) == _evaluate(right, values)


def test_maximum_basic_quadratic_pack_and_local_replacement():
    plan = build_plan(_request(difficulty="basic", task_count=20))
    variants = generate(plan, seed=762)
    first = variants[0].tasks[0]

    replacement = replace(plan, variants, variants[0].id, first.id)

    assert len({task.condition for variant in variants for task in variant.tasks}) == 300
    for variant in variants:
        assert len({tuple(row[0] for row in task.math.solution) for task in variant.tasks}) == 20
    for index in range(plan.task_count):
        assert len({tuple(row[0] for row in variant.tasks[index].math.solution) for variant in variants}) == 15
    assert replacement.math.solution not in [task.math.solution for task in variants[0].tasks]
    assert replacement.math.solution not in [variant.tasks[0].math.solution for variant in variants]
    assert replacement.id == first.id
    assert replacement.position_id == first.position_id
    assert replacement.condition not in {task.condition for variant in variants for task in variant.tasks}
    assert variants[0].tasks[0] == first
    with pytest.raises(ValueError):
        replace(plan, variants, variants[1].id, first.id)
    with pytest.raises(ValueError):
        generate(plan, variant_count=16)
