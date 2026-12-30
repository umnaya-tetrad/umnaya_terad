"""Catalog existing Markdown in place. The optional workspace stays private."""
from collections import defaultdict
import os
from pathlib import Path
import re
import subprocess
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
SKIP = {".git", ".cache", ".venv", "venv", "node_modules", ".pytest_cache",
        "__pycache__", "dist", "build", ".codex-cache", ".playwright-mcp", "site-packages"}


def topic(path):
    name = path.lower()
    if name.startswith("project-context/"):
        name = name[len("project-context/"):]
    if "/history/" in name:
        return "Архив решений и ранние редакции"
    for prefix, section in [
        ("assessment-control/", "Автоматизация контрольных, МФУ и оценки"),
        ("assessment-generation/", "Генерация, варианты, эксперименты и печать"),
        ("pilot/planning/shared/", "Контракты API, аналитика и мобильный UX"),
        ("pilot/planning/application/", "Разработка приложения и приемка"),
        ("pilot/planning/release/", "Релиз и интеграция"),
        ("pilot/planning/processing/", "Обработка, очередь и модели"),
        ("pilot/planning/", "Планирование пилота и передача задач"),
        ("pilot/ai", "Проверка решений и модели"),
        ("pilot/prompts/", "Проверка решений и модели"),
        ("pilot/", "Домашние работы и правила пилота"),
        ("docs/pilot/", "Эксплуатация, окружение и отчеты"),
        ("docs/", "Подготовка пилота и аудит"),
        ("research-garden/runs/2026-10", "Рынок, конкуренты и выход на пилот"),
        ("research-garden/runs/2026-11-17t14-11", "Исследования грантов и документов"),
        ("research-garden/runs/2026-11-17t14-52", "Школы, встречи и подтверждение апробации"),
        ("research-garden/", "Исследования и следующие шаги"),
        ("references/smartnotelanding/", "Архив лендинга и экспериментов"),
        ("references/product-kit/", "Архив дизайна и демонстрации"),
        ("references/", "Карта архивных источников"),
        ("datasets/", "Эталоны и наборы данных"),
        ("team/", "Методика работы команды"),
        (".agents/", "Навыки агентов"),
        ("experiments/", "Эксперименты · " + name.partition("/")[2].partition("/")[0]),
        ("student-startup-local/landing", "Материалы заявки · копии лендинга"),
        ("student-startup-local/", "Материалы заявки и исследования"),
        ("product-kit/", "Дизайн и материалы продукта"),
        ("smartnotelanding/", "Лендинг и ранние проверки"),
        ("teacher-demo", "Демонстрации для учителя"),
        ("presentation-", "Презентации и защита"),
    ]:
        if name.startswith(prefix):
            return section
    return "Проект, школа и навигация"


def walk(base):
    for directory, dirs, files in os.walk(base):
        parent = Path(directory)
        dirs[:] = sorted(d for d in dirs if d not in SKIP and not (parent / d).is_symlink()
                         and (parent / d).resolve().is_relative_to(base))
        for filename in sorted(files):
            path = parent / filename
            if path.suffix.lower() == ".md" and not path.is_symlink() and path.resolve().is_relative_to(base):
                yield path


def sources():
    if (ROOT / ".git").exists():
        names = subprocess.check_output(["git", "ls-files", "-z", "--", "*.md"], cwd=ROOT)
        paths = (ROOT / name for name in names.decode("utf8").split("\0") if name)
    else:
        paths = walk(ROOT)
    for path in paths:
        name = path.relative_to(ROOT).as_posix()
        if not name.startswith(("wiki/", "team/local/")) and path.is_file() and not path.is_symlink():
            yield path, name, topic(name)


def external(base):
    if not base.is_dir() or base == ROOT or base.is_relative_to(ROOT):
        raise SystemExit("Select the project workspace outside the repository")
    for path in walk(base):
        if path.is_relative_to(ROOT):
            continue
        name = path.relative_to(base).as_posix()
        if name.startswith(("team/", ".agents/", "wiki/")):
            continue
        checkout = base / path.relative_to(base).parts[0]
        if (checkout / ".git").exists() and (checkout / "project-context").is_dir():
            group = "Дополнения в рабочей копии · " + topic(name.split("/", 1)[1])
        else:
            group = topic(name)
        yield path, name, group


def document(path):
    return path.read_text(encoding="utf-8-sig")


def inventory(base=None):
    seen = {}
    for path, name, group in sorted(sources(), key=lambda item: item[1]):
        body = document(path)
        seen.setdefault(body.strip(), path)
        yield path, name, group, body, None
    if base:
        for path, name, group in external(base):
            body = document(path)
            alias = seen.get(body.strip()) if body.strip() else None
            if body.strip():
                seen.setdefault(body.strip(), path)
            yield path, name, group, body, alias


def render(base=None):
    dest = ROOT / ("wiki/local" if base else "wiki")
    groups = defaultdict(list)
    aliases = []
    for path, name, group, body, alias in inventory(base):
        if base and path.is_relative_to(ROOT):
            continue
        def link(p):
            return quote(Path(os.path.relpath(p, dest)).as_posix(), safe="/-._~")
        if alias:
            aliases.append(f"- [{name}]({link(path)}) → [совпадает с {alias.name}]({link(alias)})")
            continue
        heading = re.search(r"^#\s+(.+)$", body, re.M)
        title = heading[1] if heading else path.stem
        title = re.sub(r"[\[\]<>|*]", "", title).strip()[:130]
        groups[group].append(f"- [{title}]({link(path)}) · "+chr(96)+name+chr(96))
    count = sum(map(len, groups.values()))
    header = ("Локальные материалы · не передавать" if base else "Первоисточники проекта")
    out = ["# " + header, "", f"Документов — {count + len(aliases)}. Тематических групп — {len(groups)}.",
           "", "Каталог собран по исходным файлам. Версию и дату проверяй внутри документа."]
    if base:
        out += ["", f"Дополнений — {count}. Текстовых совпадений — {len(aliases)}. См. [общий каталог](../CATALOG.md)."]
    else:
        out += ["", "Включены отслеживаемые Git документы вне самой вики. [Начать с обзоров](INDEX.md)."]
    for group, items in sorted(groups.items()):
        out += ["", f"## {group} · {len(items)}", ""] + sorted(items)
    if aliases:
        out += ["", "## Совпадения после нормализации переносов и пробелов по краям", ""] + sorted(aliases)
    return "\n".join(out) + "\n"


def write_catalog(base=None):
    from wiki_edit import atomic
    dest = ROOT / ("wiki/local/CATALOG.md" if base else "wiki/CATALOG.md")
    body = render(base)
    dest.parent.mkdir(parents=True, exist_ok=True)
    atomic(dest, body)
    print(dest.relative_to(ROOT), body.splitlines()[2])
