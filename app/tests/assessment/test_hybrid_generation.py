from assessments.hybrid_generation import resolve_candidates


def _price(**givens):
    return {"id": "price", "mode": "template", "template_id": "price_initial", "givens": givens}


def test_price_edit_recalculates_both_template_and_key():
    first = _price(increase_pct=20, decrease_pct=15, final_price=5100)
    resolved, pending = resolve_candidates(["price"], [first], accept="both")
    assert not pending
    stored = resolved["price"]
    edited = {
        "id": "price", "mode": "template", "template_id": stored["template_id"],
        "givens": stored["givens"] | {"increase_pct": 25, "decrease_pct": 10, "final_price": 5400},
    }

    for candidate, literals, key in [
        (first, ("20%", "15%", "5100"), "5000"),
        (edited, ("25%", "10%", "5400"), "4800"),
    ]:
        resolved, pending = resolve_candidates(["price"], [candidate], accept="both")
        assert not pending
        assert all(value in resolved["price"]["condition"] for value in literals)
        assert resolved["price"]["answer"] == [key]
        assert "{" not in resolved["price"]["condition"]


def test_keeps_supported_tasks_and_accepts_a_model_result_for_unsupported_math():
    ids = ["price", "trig", "loan"]
    items = [
        _price(increase_pct=20, decrease_pct=15, final_price=5100),
        {"id": "trig", "mode": "template", "template_id": "equation",
         "givens": {"left": "sin(2*x)", "right": "sqrt(3)/2"}},
        {"id": "loan", "mode": "template", "template_id": "loan_total",
         "givens": {"principal": 150000, "annual_rate_pct": 8, "years": 3}},
    ]
    local, pending = resolve_candidates(ids, items, accept="both")
    assert set(local) == {"price", "loan"}
    assert local["loan"]["answer"] == ["174000"]
    assert pending == ["trig"]

    fallback = {"id": "trig", "mode": "ready", "condition": "Solve on [0;pi]", "answer": ["pi/6", "pi/3"]}
    remote, pending = resolve_candidates(pending, [fallback], accept="llm")
    assert not pending
    assert remote["trig"]["source"] == "llm"


def test_missing_duplicate_and_bad_candidates_are_recovered_by_id():
    price = _price(increase_pct=20, decrease_pct=15, final_price=5100)
    items = [
        price,
        price,
        {"id": "bad", "mode": "ready", "condition": " ", "answer": ["17"]},
        {"id": "extra", "mode": "ready", "condition": "Other", "answer": ["17"]},
        _price(increase_pct=20, decrease_pct=15, final_price=5100, clause="another rate") | {"id": "extra_field"},
    ]

    resolved, pending = resolve_candidates(["price", "bad", "missing", "extra_field"], items, accept="both")

    assert resolved == {}
    assert pending == ["price", "bad", "missing", "extra_field"]
