import pytest

from assessments.hybrid_solver import solve_draft


@pytest.mark.parametrize(
    ("left", "right", "expected"),
    [
        ("((x-1)*(x-2))/(x-1)", "x*(x-2)", ["2"]),
        ("sqrt(x+6)", "x", ["3"]),
        ("2**(x+1)+2**x", "12", ["2"]),
        ("2**(x+1)", "2**8", ["7"]),
        ("log(x-1,2)+log(x-3,2)", "3", ["5"]),
        ("x^2+1", "0", []),
        ("3*x", "1", ["1/3"]),
    ],
)
def test_solves_exact_real_equations(left, right, expected):
    result = solve_draft({"kind": "equation", "left": left, "right": right})

    assert result["status"] == "verified"
    assert result["answer"] == expected


def test_domain_conditions_survive_simplification_and_teacher_exclusions():
    draft = {
        "kind": "equation",
        "left": "((x-1)*(x-4))/(x-1)",
        "right": "x*(x-4)",
    }

    assert solve_draft(draft)["answer"] == ["4"]
    result = solve_draft({**draft, "exclude": [4]})

    assert result["status"] == "verified"
    assert result["answer"] == []
    assert "x\\ne 4" in result["latex"]


def test_logarithm_rendering_preserves_the_base_and_exponent():
    result = solve_draft({"kind": "equation", "left": "log(x,2)^2", "right": "1"})

    assert result["status"] == "verified"
    assert result["answer"] == ["1/2", "2"]
    assert r"\log_{2}" in result["latex"]
    assert "^{2}" in result["latex"]


def test_reciprocal_does_not_render_as_a_mixed_number():
    result = solve_draft({"kind": "equation", "left": "1/x**2-1/x-6", "right": "0"})

    assert result["answer"] == ["-1/2", "1/3"]
    assert r"\frac{1}{x^{2}}" in result["latex"]
    assert r"1 \frac{1}" not in result["latex"]


@pytest.mark.parametrize(
    ("left", "right", "status"),
    [
        ("log(x,x-1)", "2", "unsupported"),
        ("a*x", "1", "unsupported"),
        ("cos(x)", "2", "unsupported"),
        ("x*(x-1)/(x-1)", "x", "unsupported"),
        ("((x^4)^4)^4", "1", "unsupported"),
        ("x/(x-x)", "1", "invalid"),
    ],
)
def test_does_not_claim_a_key_when_unverifiable(left, right, status):
    result = solve_draft({"kind": "equation", "left": left, "right": right})

    assert result["status"] == status
    assert result["answer"] == []
    assert result["reason"]


def test_computes_annual_equal_principal_loan_with_exact_interest():
    draft = {"kind": "loan", "principal": 150000, "annual_rate_pct": 8, "years": 3}

    assert solve_draft({**draft, "ask": "total_paid"})["answer"] == ["174000"]
    assert solve_draft({**draft, "ask": "total_interest"})["answer"] == ["24000"]


def test_refuses_a_different_loan_schedule():
    result = solve_draft({
        "kind": "loan", "principal": 150000, "annual_rate_pct": 8, "years": 3,
        "schedule": "monthly_annuity", "ask": "total_paid",
    })

    assert result["status"] == "unsupported"
    assert result["answer"] == []


@pytest.mark.parametrize(("center", "expected"), [(4, ["(2;10/3)"]), (0, [])])
def test_parameter_must_give_two_distinct_roots_strictly_inside_interval(center, expected):
    result = solve_draft({
        "kind": "parameter_abs", "center": center, "coefficient": -3,
        "constant": 10, "open_bounds": [0, 9],
    })

    assert result["status"] == "verified"
    assert result["answer"] == expected
