from assessments.short_quadratics import generate_short, short_plan
from assessments.validation import evaluate


def test_short_plan_keeps_twenty_ordered_positions_and_review_reserve():
    plan = short_plan()

    assert plan.request.duration_minutes == plan.estimated_minutes == 40
    assert plan.reserve_minutes == 4
    assert plan.task_count == 20
    assert plan.distribution == {"basic": 4, "standard": 4, "advanced": 12}
    assert [position.difficulty for position in plan.positions] == (
        ["basic"] * 4 + ["standard"] * 4 + ["advanced"] * 12
    )
    assert sum(position.minutes for position in plan.positions) == 36


def test_short_pack_matches_sympy_for_each_printed_equation():
    plan = short_plan()
    variants = generate_short(plan)
    report = evaluate(plan, variants)

    assert len(variants) == 15
    assert all(len(variant.tasks) == 20 for variant in variants)
    assert report["outcomes"]["match"] == 300
    assert report["duplicate_conditions"] == 0
    assert len({task.template for task in variants[0].tasks}) == 7
    for variant in variants:
        assert [task.position_id for task in variant.tasks] == [position.id for position in plan.positions]
        assert len({tuple(row[0] for row in task.math.solution) for task in variant.tasks}) == 20
    for index in range(plan.task_count):
        assert len({tuple(row[0] for row in variant.tasks[index].math.solution) for variant in variants}) == 15


def test_short_pack_has_enough_distinct_squares_for_late_positions():
    variants = generate_short(short_plan(), seed=182)
    for index in (2, 3):
        assert len({tuple(row[0] for row in variant.tasks[index].math.solution) for variant in variants}) == 15
