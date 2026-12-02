from collections import Counter
from fractions import Fraction
import re

import pytest

from assessments.senior_rules import generate_senior


_MATH = re.compile(r"\$([^$]+)\$")


def _read_number(text: str) -> Fraction:
    stripped = text.strip().replace(r"\,", "").replace(r"\%", "").replace("{,}", ".")
    stripped = re.sub(r"\\frac\{([0-9]+)\}\{([0-9]+)\}", r"\1/\2", stripped)
    return Fraction(stripped)


def test_senior_pack_covers_three_positions_and_all_nine_forms():
    items = generate_senior()
    assert items == generate_senior(seed=42)
    assert len({item.condition for item in items}) == 45
    assert Counter((item.variant, item.position) for item in items) == Counter(
        (number, position) for number in range(1, 16) for position in range(1, 4)
    )
    assert Counter(Counter(item.subtype for item in items).values()) == {5: 9}
    assert all(item.grade == (10 if item.position == 1 else 11) for item in items)
    for bad_count in (0, 16, True):
        with pytest.raises(ValueError):
            generate_senior(bad_count)


def test_percent_answers_follow_the_rates_and_amounts_in_print():
    for item in generate_senior():
        if item.position != 1:
            continue
        given = [_read_number(token) for token in _MATH.findall(item.condition)]
        answer = _read_number(_MATH.findall(item.answer)[0])
        if item.subtype == "initial_value":
            increase, drop, final = given
            assert answer * (1 + increase / 100) * (1 - drop / 100) == final
        elif item.subtype == "second_rate":
            initial, increase, final = given
            assert initial * (1 + increase / 100) * (1 - answer / 100) == final
        else:
            drop, increase = given
            sign = 1 if item.answer.startswith("Повысилась") else -1
            assert (1 - drop / 100) * (1 + increase / 100) == 1 + sign * answer / 100


def test_credit_keys_match_the_printed_payment_sequence():
    for item in generate_senior():
        if item.position != 2:
            continue
        (years_text,) = re.findall(r"кредит на ([34]) года", item.condition)
        years = int(years_text)
        first, second = (_read_number(token) for token in _MATH.findall(item.condition))
        answer = _read_number(_MATH.findall(item.answer)[0])
        if item.subtype == "total_paid":
            principal, rate, total = first, second, answer
        elif item.subtype == "principal":
            principal, rate, total = answer, first, second
        else:
            principal, rate, total = first, answer, second
        balance = principal
        payments = []
        for _ in range(years):
            interest = balance * rate / 100
            payments.append(interest + principal / years)
            balance -= principal / years
        assert balance == 0
        assert sum(payments) == total
        assert total > principal > 0


def test_parameter_boundaries_give_one_eligible_root_and_are_excluded():
    for item in generate_senior():
        if item.position != 3:
            continue
        (answer,) = _MATH.findall(item.answer)
        assert answer.startswith(r"a\in (") and answer.endswith(")")
        lower, upper = (_read_number(token) for token in answer[6:-1].split(";"))
        facts = item.facts
        span = [
            facts["center"] - facts["left_endpoint"],
            facts["right_endpoint"] - facts["center"],
        ]
        threshold = [distance ** facts["power"] for distance in span]

        def count_roots(value: Fraction) -> int:
            level = (facts["parameter_coefficient"] * value + facts["constant"]) / facts["distance_factor"]
            if level < 0:
                return 0
            if level == 0:
                return 1
            return sum(level < limit for limit in threshold)

        assert threshold[0] != threshold[1]
        assert lower < upper
        assert count_roots((lower + upper) / 2) == 2
        assert count_roots(lower) == count_roots(upper) == 1
        assert count_roots(lower - 1) < 2 and count_roots(upper + 1) < 2
