import re
from collections import Counter

from .models import Difficulty, Plan, PlanRequest, Position, Topic, TopicId


DIFFICULTIES: tuple[Difficulty, ...] = ("basic", "standard", "advanced")

_TOPICS = (
    Topic(
        id="linear_equations",
        title="Линейные уравнения",
        grades=[7, 8, 9],
        aliases=["линейные уравнения с одной переменной", "линейное уравнение", "уравнения первой степени"],
    ),
    Topic(
        id="linear_systems",
        title="Системы линейных уравнений",
        grades=[7, 8, 9],
        aliases=["линейные системы", "система линейных уравнений", "системы двух линейных уравнений"],
    ),
    Topic(
        id="quadratic_equations",
        title="Квадратные уравнения",
        grades=[8, 9],
        aliases=["квадратное уравнение", "уравнения второй степени"],
    ),
)
_MINUTES: dict[TopicId, dict[Difficulty, int]] = {
    "linear_equations": dict(zip(DIFFICULTIES, (3, 5, 8))),
    "linear_systems": dict(zip(DIFFICULTIES, (4, 6, 9))),
    "quadratic_equations": dict(zip(DIFFICULTIES, (4, 5, 8))),
}
_FREE_MINUTES = dict(zip(DIFFICULTIES, (4, 6, 9)))
_SKILLS: dict[TopicId, dict[Difficulty, str]] = {
    "linear_equations": dict(zip(DIFFICULTIES, (
        "Найти единственный корень линейного уравнения одним обратным действием.",
        "Решить линейное уравнение с двумя последовательными преобразованиями.",
        "Раскрыть скобки и привести подобные в линейном уравнении с переменной с обеих сторон.",
    ))),
    "linear_systems": dict(zip(DIFFICULTIES, (
        "Найти решение системы с помощью непосредственной подстановки или сложения.",
        "Выразить и исключить одну переменную или подобрать коэффициент для одного уравнения.",
        "Привести систему к стандартному виду при необходимости и исключить переменную.",
    ))),
    "quadratic_equations": dict(zip(DIFFICULTIES, (
        "Найти оба корня неполного квадратного уравнения.",
        "Привести квадратное уравнение к стандартному виду и найти оба целых корня.",
        "Привести неприведенное квадратное уравнение к стандартному виду и найти оба рациональных корня.",
    ))),
}


def catalog() -> list[Topic]:
    return [topic.model_copy(deep=True) for topic in _TOPICS]


def _normalize(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.casefold().replace("ё", "е")))


def _resolve_topic(request: PlanRequest) -> Topic | None:
    selected = next((topic for topic in _TOPICS if topic.id == request.topic_id), None)
    if request.topic_text is not None:
        normalized = _normalize(request.topic_text)
        match = next(
            (topic for topic in _TOPICS if any(
                normalized == _normalize(alias) for alias in (topic.title, *topic.aliases)
            )),
            None,
        )
        if selected is not None and match is not None and selected != match:
            raise ValueError("Выбранная тема и введенное название относятся к разным темам.")
        if match is None or (selected is None and request.grade not in match.grades):
            return None
        selected = match
    if selected is None or request.grade not in selected.grades:
        raise ValueError("Эта тема недоступна для выбранного класса.")
    return selected


def _levels(count: int, difficulty: Difficulty) -> list[Difficulty]:
    if difficulty == "basic":
        standard = count // 4
        return ["basic"] * (count - standard) + ["standard"] * standard
    if difficulty == "standard":
        basic = max(1, count // 3) if count > 1 else 0
        return ["basic"] * basic + ["standard"] * (count - basic)

    easier = max(1, count * 2 // 5) if count > 2 else max(0, count - 1)
    basic = 1 if count >= 6 else 0
    return ["basic"] * basic + ["standard"] * (easier - basic) + ["advanced"] * (count - easier)


def build_plan(request: PlanRequest) -> Plan:
    if request.sample is not None:
        count = len(request.sample)
        reserve = max(1, request.duration_minutes // 10)
        per_task, remaining = divmod(max(count, request.duration_minutes - reserve), count)
        return Plan(
            request=request,
            topic_id="sample",
            title=request.topic_text or "Работа по образцу",
            positions=[Position(
                id=f"p{index + 1}", topic_id="sample", difficulty=request.difficulty,
                minutes=per_task + (index < remaining),
                skill=f"Сохранить проверяемое умение задания {index + 1} из образца.",
            ) for index in range(count)],
            task_count=count,
            distribution={level: count if level == request.difficulty else 0 for level in DIFFICULTIES},
            estimated_minutes=per_task * count + remaining + reserve,
            reserve_minutes=reserve,
            warnings=["Время и сложность заданий по образцу указаны ориентировочно."],
        )
    topic = _resolve_topic(request)
    reserve = max(1, request.duration_minutes // 10)
    available = request.duration_minutes - reserve
    minutes = _MINUTES[topic.id] if topic else _FREE_MINUTES
    count = request.task_count
    if count is None:
        count = next((
            size for size in range(20, 0, -1)
            if sum(minutes[level] for level in _levels(size, request.difficulty)) <= available
        ), 1)

    levels = _levels(count, request.difficulty)
    distribution = Counter(levels)
    estimated = sum(minutes[level] for level in levels) + reserve
    warnings = []
    if topic is None:
        warnings.append("Для своей темы время на задания указано ориентировочно.")
    if estimated > request.duration_minutes:
        warnings.append("По оценке задания и время на перепроверку не помещаются в выбранную длительность.")
    return Plan(
        request=request,
        topic_id=topic.id if topic else "free",
        title=topic.title if topic else request.topic_text,
        positions=[
            Position(
                id=f"p{number}",
                topic_id=topic.id if topic else "free",
                difficulty=level,
                minutes=minutes[level],
                skill=_SKILLS[topic.id][level] if topic else request.topic_text,
            )
            for number, level in enumerate(levels, start=1)
        ],
        task_count=count,
        distribution={level: distribution[level] for level in DIFFICULTIES},
        estimated_minutes=estimated,
        reserve_minutes=reserve,
        warnings=warnings,
    )
