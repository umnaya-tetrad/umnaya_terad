from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


Difficulty = Literal["basic", "standard", "advanced"]
TopicId = Literal["linear_equations", "linear_systems", "quadratic_equations"]
PlanTopicId = TopicId | Literal["sample", "free"]
TaskCount = Annotated[int, Field(strict=True, ge=1, le=20)]
VariantCount = Annotated[int, Field(strict=True, ge=1, le=15)]


class SampleTask(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    condition: str = Field(min_length=1, max_length=1600)
    guidance: str | None = Field(default=None, min_length=1, max_length=400)


class TopicSelection(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    topic_id: TopicId | None = None
    topic_text: str | None = Field(default=None, min_length=1, max_length=160)
    task_count: TaskCount | None = None

    @model_validator(mode="after")
    def require_one_topic_source(self):
        if (self.topic_id is None) == (self.topic_text is None):
            raise ValueError("Выберите тему из каталога или введите свою.")
        return self


class PlanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    grade: Annotated[int, Field(strict=True, ge=7, le=11)]
    topic_id: TopicId | None = None
    topic_text: str | None = Field(default=None, min_length=1, max_length=160)
    duration_minutes: Annotated[int, Field(strict=True, ge=1, le=180)]
    difficulty: Difficulty
    task_count: TaskCount | None = None
    sample: list[SampleTask] | None = Field(default=None, min_length=1, max_length=20)
    topics: list[TopicSelection] | None = Field(default=None, min_length=2, max_length=20,
                                               exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def require_topic(self):
        if self.topics is not None:
            if any(value is not None for value in (self.topic_id, self.topic_text, self.sample, self.task_count)):
                raise ValueError("Для нескольких тем задайте число заданий отдельно для каждой темы.")
            if sum(topic.task_count or 1 for topic in self.topics) > 20:
                raise ValueError("В одном варианте может быть не больше 20 заданий по всем темам.")
            return self
        if self.sample is not None:
            if self.topic_id is not None:
                raise ValueError("В режиме по образцу укажите цель в названии работы, если это нужно.")
            if self.task_count is not None and self.task_count != len(self.sample):
                raise ValueError("Для работы по образцу количество заданий должно совпадать с образцом.")
            return self
        if self.topic_id is None and self.topic_text is None:
            raise ValueError("Укажите тему работы.")
        return self


class Topic(BaseModel):
    id: TopicId
    title: str
    grades: list[int]
    aliases: list[str]


class Position(BaseModel):
    id: str
    topic_id: PlanTopicId
    difficulty: Difficulty
    minutes: int
    skill: str
    topic_ref: str | None = Field(default=None, exclude_if=lambda value: value is None)


class TopicAllocation(BaseModel):
    id: str
    title: str
    task_count: TaskCount


class Plan(BaseModel):
    request: PlanRequest
    topic_id: PlanTopicId | Literal["multi"]
    title: str
    positions: list[Position]
    task_count: TaskCount
    distribution: dict[Difficulty, int]
    estimated_minutes: int
    reserve_minutes: int
    warnings: list[str]
    topic_breakdown: list[TopicAllocation] | None = Field(default=None, exclude_if=lambda value: value is None)


class MathProblem(BaseModel):
    # Each row equals zero. The order is [x², x, constant] or [x, y, constant].
    variables: list[str]
    equations: list[list[int]]
    solution: list[list[str]]
    domain: Literal["real"] = "real"


class Task(BaseModel):
    id: str
    position_id: str
    condition: str
    answer: str
    template: str | None = None
    math: MathProblem | None = None
    source: Literal["local", "llm"] | None = None
    givens: dict | None = None


class Variant(BaseModel):
    id: str
    number: int
    tasks: list[Task]
