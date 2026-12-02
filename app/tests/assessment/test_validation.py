from fractions import Fraction

import pytest

from assessments.math_input import parse_equations, render_condition
from assessments.models import PlanRequest, Task, Variant
from assessments.planner import build_plan
from assessments.rules import generate
from assessments.validation import evaluate, parse_answer


@pytest.mark.parametrize(("topic", "grade"), [
    ("linear_equations", 7), ("linear_systems", 7), ("quadratic_equations", 8),
])
def test_equivalent_answers_for_rule_generated_variants(topic, grade):
    plan = build_plan(PlanRequest(
        grade=grade, topic_id=topic, duration_minutes=40, difficulty="advanced", task_count=5,
    ))
    report = evaluate(plan, generate(plan, 15, seed=42))
    assert report["outcomes"]["match"] == 75
    assert report["answer_accuracy"] == 1


def test_validation_detects_wrong_full_key_and_checks_printed_condition():
    plan = build_plan(PlanRequest(
        grade=8, topic_id="quadratic_equations", duration_minutes=15, difficulty="standard", task_count=1,
    ))
    source = ("x**2-5*x+6=0",)
    condition = render_condition(parse_equations(source, ("x",)))
    task = Task(id="task", position_id=plan.positions[0].id, condition=condition, answer="$x_1=2, x_2=4$")
    variant = Variant(id="v1", number=1, tasks=[task])
    report = evaluate(plan, [variant], {task.id: source})
    assert report["outcomes"]["mismatch"] == 1
    assert report["issues"][0]["expected"] == [["2"], ["3"]]
    assert task.answer == "$x_1=2, x_2=4$"
    report = evaluate(plan, [variant], {task.id: ("x**2-6*x+8=0",)})
    assert report["outcomes"]["invalid_condition"] == 1
    assert report["issues"][0]["reason"] == "wrong_condition_source"


@pytest.mark.parametrize("unsupported", ["x//3=2", "(x**2)**2=16", "(3*x)/0=1", "3/x=1", "2**64+x=5"])
def test_condition_rejects_unsupported_syntax(unsupported):
    with pytest.raises(ValueError):
        parse_equations((unsupported,), ("x",))


def test_latex_answer_formats_keep_order_of_system_coordinates():
    assert parse_answer(r"$x_1=-2,\quad x_2=\frac{3}{2}$", ("x",)) == {
        (Fraction(-2),), (Fraction(3, 2),),
    }
    assert parse_answer(r"$(x,y)=(-2;\frac{3}{2})$", ("x", "y")) == {(Fraction(-2), Fraction(3, 2))}


def test_render_keeps_grouping_and_system_rows():
    equations = ("2*(x-(y+1))=6", "(x+y)/2=5")
    condition = render_condition(parse_equations(equations, ("x", "y")))
    assert r"\begin{cases}" in condition
    assert r"\frac{x + y}{2}" in condition
    assert r"\left(y + 1\right)" in condition


def test_comparison_keeps_all_tasks_in_denominator_and_merges_equation_reorders():
    plan = build_plan(PlanRequest(
        grade=7, topic_id="linear_equations", duration_minutes=15, difficulty="standard", task_count=1,
    ))
    sources = {"t1": ("2*x+3=7",), "t2": ("7=3+x*2",)}
    variants = [
        Variant(id=f"v{number}", number=number, tasks=[
            Task(
                id=task_id,
                position_id=plan.positions[0].id,
                condition=render_condition(parse_equations(source, ("x",))),
                answer=answer,
            ),
        ])
        for number, (task_id, source, answer) in enumerate(
            (("t1", sources["t1"], "$x=2$"), ("t2", sources["t2"], "неразобранная запись")), start=1,
        )
    ]
    report = evaluate(plan, variants, sources)
    assert report["answer_accuracy"] == 1
    assert report["matches_over_all_tasks"] == report["compared_fraction"] == 0.5
    assert report["duplicate_conditions"] == 1
    assert report["structural_forms_per_position"] == {plan.positions[0].id: 1}
