"""Research-only condition rendering and per-task generation routing."""

from collections import Counter
from fractions import Fraction
from typing import Literal

from .hybrid_solver import solve_draft

_TEMPLATE_TEXT = {
    "price_initial": (
        "Цену товара повысили на {increase_pct}%, затем новую цену снизили на {decrease_pct}%. "
        "После этого цена составила {final_price} руб. Найдите первоначальную цену."
    ),
    "loan_total": (
        "Взяли кредит на сумму {principal} руб. под {annual_rate_pct}% годовых. Срок кредита — {years} г. "
        "В конце каждого года перед платежом проценты начисляют на остаток основного долга. "
        "Ежегодный платеж состоит из начисленных процентов и равной доли исходного долга. "
        "Других платежей нет. Найдите общую сумму выплат."
    ),
}
_FIELDS = {
    "price_initial": {"increase_pct", "decrease_pct", "final_price"},
    "loan_total": {"principal", "annual_rate_pct", "years"},
}


def _local_task(template_id: str, givens: dict) -> dict | None:
    if template_id == "equation":
        if "kind" in givens:
            return None
        result = solve_draft({"kind": "equation", **givens})
        if result.get("status") == "verified":
            return {"condition": f"Решите уравнение. $${result['latex']}$$", "answer": result["answer"]}
        return None

    if template_id not in _FIELDS or givens.keys() != _FIELDS[template_id]:
        return None
    if any(type(value) is not int for value in givens.values()):
        return None

    if template_id == "price_initial":
        up, down, final = (givens[key] for key in ("increase_pct", "decrease_pct", "final_price"))
        if not (1 <= up <= 100 and 1 <= down < 100 and 1 <= final <= 100_000_000):
            return None
        exact = Fraction(final * 10_000, (100 + up) * (100 - down))
        if exact.denominator != 1:
            return None  # This prototype keeps the price in whole rubles.
        answer = [str(exact)]
    else:
        result = solve_draft({"kind": "loan", "ask": "total_paid", **givens})
        if result["status"] != "verified":
            return None
        answer = result["answer"]

    return {"condition": _TEMPLATE_TEXT[template_id].format_map(givens), "answer": answer}


def resolve_candidates(
    expected_ids: list[str], items: list, *, accept: Literal["local", "llm", "both"],
) -> tuple[dict[str, dict], list[str]]:
    """Keep valid tasks by ID. Missing, duplicate, or unsolved IDs can go to the LLM."""
    candidates = [item for item in items if isinstance(item, dict) and isinstance(item.get("id"), str)]
    counts = Counter(item["id"] for item in candidates)
    selected = {item["id"]: item for item in candidates if counts[item["id"]] == 1}
    resolved = {}
    pending = []
    for task_id in expected_ids:
        item = selected.get(task_id, {})
        if item.get("mode") == "template" and accept in ("local", "both"):
            template_id, givens = item.get("template_id"), item.get("givens")
            if isinstance(template_id, str) and isinstance(givens, dict):
                task = _local_task(template_id, givens)
                if task is not None:
                    resolved[task_id] = {
                        "source": "local", "template_id": template_id, "givens": givens.copy(), **task,
                    }
                    continue
        if item.get("mode") == "ready" and accept in ("llm", "both"):
            condition, answer = item.get("condition"), item.get("answer")
            if (isinstance(condition, str) and 0 < len(condition.strip()) <= 3000
                    and isinstance(answer, list) and 0 < len(answer) <= 16
                    and all(isinstance(value, str) and 0 < len(value.strip()) <= 300 for value in answer)):
                resolved[task_id] = {"source": "llm", "condition": condition, "answer": answer}
                continue
        pending.append(task_id)
    return resolved, pending
