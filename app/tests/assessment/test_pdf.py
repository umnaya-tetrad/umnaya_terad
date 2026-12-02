from io import BytesIO
from types import SimpleNamespace

import pytest
from pypdf import PdfReader
from reportlab.lib.pagesizes import A4

from assessments.paper_pdf import render_papers
from assessments.pdf import render_pdf


@pytest.fixture
def assessment():
    return SimpleNamespace(
        plan=SimpleNamespace(
            title="Уравнения и системы",
            request=SimpleNamespace(grade=8, duration_minutes=25),
        ),
        variants=[
            SimpleNamespace(
                number=number,
                tasks=[
                    SimpleNamespace(
                        condition=r"Решите уравнение $\frac{x}{3} + 2 = 4$.",
                        answer="Краткий ответ $x=6$",
                    ),
                    SimpleNamespace(
                        condition=r"Решите систему $\begin{cases}2x+y=7\\x-y=2\end{cases}$",
                        answer="Краткий ответ $(3;1)$",
                    ),
                ],
            )
            for number in range(1, 16)
        ],
    )


def _read(assessment, document):
    reader = PdfReader(BytesIO(render_pdf(assessment, document)))
    assert tuple(map(float, reader.pages[0].mediabox[2:])) == pytest.approx(A4)
    return reader


def test_student_pdf_has_a4_and_no_answers(assessment):
    reader = _read(assessment, "student")
    assert len(reader.pages) == 15
    for number, page in enumerate(reader.pages, start=1):
        text = page.extract_text()
        assert f"Вариант {number}\n" in text
        assert "Решите уравнение" in text and "Решите систему" in text
        assert "Краткий ответ" not in text
        assert "." not in text.splitlines()
        assert any(operator == b"c" for _, operator in page.get_contents().operations)


def test_key_includes_every_variant_and_short_answers(assessment):
    reader = _read(assessment, "key")
    pages = [page.extract_text() for page in reader.pages]
    text = "\n".join(pages)
    assert text.count("Краткий ответ") == 30
    assert "Ответы · Уравнения и системы" in text
    assert "Вариант 15\n" in text
    assert "Решите" not in text
    assert all(not page.rstrip().splitlines()[-1].startswith("Вариант ") for page in pages)
    assert all(
        group.count("Краткий ответ") == 2
        for page in pages for group in page.split("Вариант ")[1:]
    )


def test_punctuation_stays_with_formula_before_following_instruction(assessment):
    assessment.variants[0].tasks[0].condition = r"Решите уравнение $x=3$. Укажите корни на $[0;4]$."
    text = _read(assessment, "student").pages[0].extract_text()
    assert "\nУкажите корни на\n" in text
    assert "\n. Укажите" not in text


def test_standalone_numbers_in_word_problem_stay_in_the_sentence(assessment):
    assessment.variants[0].tasks[0].condition = "Температура была $-15$ °C. Она выросла на $7$ °C."

    text = _read(assessment, "student").pages[0].extract_text()

    assert "Температура была −15 °C. Она выросла на 7 °C." in text


def test_incomplete_formula_uses_safe_text_and_preserves_export(assessment):
    assessment.variants[0].tasks[0].condition = r"Условие $\frac{1}$"
    reader = _read(assessment, "student")
    assert r"\frac{1}" in reader.pages[0].extract_text()
    assert "Решите систему" in reader.pages[0].extract_text()
    assert len(reader.pages) == 15


def test_twenty_equations_fit_a4_with_one_instruction_per_variant(assessment):
    assessment.variants = assessment.variants[:2]
    for variant in assessment.variants:
        variant.tasks = [
            SimpleNamespace(condition=rf"Решите уравнение $\frac{{x}}{{3}} + {n} = 4$.", answer=f"$x={12 - 3*n}$")
            for n in range(20)
        ]
    reader = _read(assessment, "student")
    assert len(reader.pages) == 2
    for page in reader.pages:
        text = page.extract_text()
        assert text.count("Решите уравнения") == 1
        assert "20." in text
    key = _read(assessment, "key")
    assert len(key.pages) <= 2
    assert "Решите" not in "\n".join(page.extract_text() for page in key.pages)


def test_paper_preserves_long_condition_and_places_solution_on_its_own_page(assessment):
    task = assessment.variants[0].tasks[0]
    lines = [f"Строка {index}. Условия." for index in range(1, 67)]
    task.condition = "\n".join(lines)
    assessment.variants[0].tasks = [task]
    assessment.variants = assessment.variants[:1]

    content, _, manifest = render_papers(assessment, copies=1, spares=0)
    pages = [page.extract_text() for page in PdfReader(BytesIO(content)).pages]
    assert len(pages) == len(manifest) == 3
    assert all(line in "".join(pages) for line in lines)
    assert "Задание 1. Место для решения" in pages[-1]
    assert "Уравнения и системы" not in "".join(pages)
    assert all(page.task_numbers == (1,) for page in manifest)
