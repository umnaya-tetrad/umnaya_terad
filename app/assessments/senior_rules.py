"""Research-only generator for three written problem families in grades 10–11."""

from dataclasses import dataclass
from fractions import Fraction
from random import Random

from .rules import _number, _shift, _terms


@dataclass(frozen=True)
class SeniorItem:
    variant: int
    position: int
    subtype: str
    condition: str
    answer: str
    facts: dict[str, int]
    grade: int


def _money(amount: int) -> str:
    return f"${amount:,}$".replace(",", r"\,") + " руб."


def _percent(value: int | Fraction) -> str:
    fraction = Fraction(value)
    if fraction.denominator == 1:
        return f"${fraction.numerator}\\%$"
    hundredths = fraction * 100
    if hundredths.denominator != 1:
        return f"${_number(fraction)}\\%$"
    whole, decimals = divmod(hundredths.numerator, 100)
    decimal_tail = f"{decimals:02d}".rstrip("0")
    return rf"${whole}{{,}}{decimal_tail}\%$"


def _change(rate: int) -> str:
    return f"{'повысили' if rate > 0 else 'снизили'} на {_percent(abs(rate))}"


def _percent_task(variant: int, shape: int, rng: Random) -> SeniorItem:
    first = rng.choice((8, 10, 12, 15, 16, 20, 24, 25))
    second = -rng.choice((6, 8, 12, 15, 18, 20, 22))
    if shape == 2:
        first, second = -first, -second
    ratio = Fraction(100 + first, 100) * Fraction(100 + second, 100)
    if shape == 2 and ratio == 1:
        second += 1
        ratio = Fraction(100 + first, 100) * Fraction(100 + second, 100)
    unit = ratio.denominator
    initial = unit * rng.randint(20_000 // unit + 1, 60_000 // unit)
    final = int(initial * ratio)
    facts = {"start": initial, "end": final, "p1": first, "p2": second}

    if shape == 0:
        subtype = "initial_value"
        subject = rng.choice(("абонемента", "ноутбука", "велосипеда"))
        condition = (
            f"Цену {subject} сначала {_change(first)}, а затем новую цену {_change(second)}. "
            f"После обоих изменений цена составила {_money(final)} Какой была цена первоначально?"
        )
        answer = _money(initial)
    elif shape == 1:
        subtype = "second_rate"
        subject = rng.choice(("планшета", "телевизора", "фотоаппарата"))
        condition = (
            f"Первоначальная цена {subject} составляла {_money(initial)} "
            f"Ее {_change(first)}, затем полученную цену снизили. Итоговая цена составила {_money(final)} "
            "На сколько процентов снизили цену при втором изменении?"
        )
        answer = _percent(-second)
    else:
        subtype = "equivalent_rate"
        subject = rng.choice(("комплекта учебников", "проектора", "музыкального инструмента"))
        condition = (
            f"Цену {subject} сначала {_change(first)}, а затем новую цену {_change(second)}. "
            "На сколько процентов и в какую сторону изменилась цена по сравнению с первоначальной?"
        )
        total_rate = (ratio - 1) * 100
        answer = f"{'Повысилась' if total_rate > 0 else 'Снизилась'} на {_percent(abs(total_rate))}."
    return SeniorItem(variant, 1, subtype, condition, answer, facts, 10)


def _loan_task(variant: int, shape: int, rng: Random) -> SeniorItem:
    years = rng.choice((3, 4))
    principal = years * 10_000 * rng.randint(3, 12)
    rate = rng.choice((7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 18))
    principal_part = principal // years
    total = principal + principal_part * years * (years + 1) // 2 * rate // 100
    facts = {"principal": principal, "annual_rate": rate, "years": years, "total": total}
    duration = f"на {years} года"
    terms = (
        "В конце каждого года сначала начисляют проценты на остаток основного долга. "
        "Затем заемщик одним платежом вносит начисленные проценты и одинаковую каждый год часть "
        "основного долга. После последнего платежа долг полностью погашен. Дополнительных платежей нет."
    )
    if shape == 0:
        subtype = "total_paid"
        opening = f"Заемщик взял кредит {duration} на сумму {_money(principal)} Ставка составляет {_percent(rate)} годовых."
        question = "Сколько всего заемщик выплатит банку за весь срок кредита?"
        answer = _money(total)
    elif shape == 1:
        subtype = "principal"
        opening = f"Заемщик взял кредит {duration} под {_percent(rate)} годовых."
        question = f"Сумма всех платежей составила {_money(total)} Какую сумму заемщик первоначально взял в кредит?"
        answer = _money(principal)
    else:
        subtype = "interest_rate"
        opening = f"Заемщик взял кредит {duration} на сумму {_money(principal)} Годовая ставка постоянна."
        question = f"Сумма всех платежей составила {_money(total)} Какова годовая процентная ставка?"
        answer = _percent(rate)
    return SeniorItem(variant, 2, subtype, f"{opening} {terms} {question}", answer, facts, 11)


def _parameter_task(variant: int, shape: int, rng: Random) -> SeniorItem:
    center = rng.choice((-6, -5, -4, -3, -2, -1, 1, 2, 3, 4, 5, 6))
    shorter = rng.randint(2, 5)
    longer = shorter + rng.randint(1, 3)
    left, right = (shorter, longer) if rng.randrange(2) == 0 else (longer, shorter)
    low, high = center - left, center + right
    multiplier = rng.choice((2, 3, 4))
    lift = rng.choice((-7, -5, -3, 2, 6, 8))
    intercept = rng.randint(-8, 8)
    offset = _shift(-center)
    location = f"$({low}; {high})$"
    distance_factor, power = 1, 2
    if shape == 0:
        subtype = "parabola_level"
        curve = _terms((1, f"({offset})^2"), (lift, ""))
        line = _terms((multiplier, "a"), (intercept, ""))
        condition = (
            f"Даны парабола $y={curve}$ и горизонтальная прямая $y={line}$, где $a$ – действительный параметр. "
            f"Найдите все значения $a$, при которых эти графики пересекаются в двух различных точках "
            f"и абсцисса каждой из них принадлежит интервалу {location}."
        )
        constant = intercept - lift
    elif shape == 1:
        subtype = "absolute_level"
        power, distance_factor = 1, rng.choice((2, 3))
        multiplier = -multiplier
        curve = _terms((distance_factor, f"|{offset}|"), (lift, ""))
        line = _terms((multiplier, "a"), (intercept, ""))
        condition = (
            f"Найдите все действительные значения параметра $a$, при которых уравнение "
            f"${curve}={line}$ имеет два различных корня, причем оба корня лежат в интервале {location}."
        )
        constant = intercept - lift
    else:
        subtype = "factored_level"
        radius = rng.randint(1, 4)
        first = _shift(-center - radius)
        second = _shift(-center + radius)
        line = _terms((multiplier, "a"), (intercept, ""))
        condition = (
            f"Рассматривается уравнение $({first})({second})={line}$ с действительным параметром $a$. "
            f"Определите, для каких значений $a$ уравнение имеет два различных корня "
            f"в интервале {location}."
        )
        constant = intercept + radius**2

    cap = distance_factor * shorter**power
    lower, upper = sorted((Fraction(-constant, multiplier), Fraction(cap - constant, multiplier)))
    answer = f"$a\\in ({_number(lower)}; {_number(upper)})$."
    facts = {
        "center": center, "left_endpoint": low, "right_endpoint": high,
        "distance_factor": distance_factor, "power": power,
        "parameter_coefficient": multiplier, "constant": constant,
    }
    return SeniorItem(variant, 3, subtype, condition, answer, facts, 11)


def generate_senior(variant_count: int = 15, seed: int | None = 42) -> list[SeniorItem]:
    """Return unique printed conditions in variant and position order."""
    if type(variant_count) is not int or not 1 <= variant_count <= 15:
        raise ValueError("Укажите от 1 до 15 вариантов.")
    rng = Random(seed)
    used_conditions: set[str] = set()
    items = []
    for variant in range(1, variant_count + 1):
        for index, build_task in enumerate((_percent_task, _loan_task, _parameter_task)):
            shape = (variant + index - 1) % 3
            for _ in range(128):
                task = build_task(variant, shape, rng)
                if task.condition not in used_conditions:
                    items.append(task)
                    used_conditions.add(task.condition)
                    break
            else:
                raise ValueError("Не удалось подобрать разные условия готового комплекта.")
    return items
