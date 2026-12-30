# Умная тетрадь / SmartNote

[LLM Wiki](wiki/INDEX.md) · [Документы по темам](wiki/CATALOG.md) · [Как искать и обновлять знания](wiki/README.md) · [Роли команды](team/README.md)

Общая база знаний, спецификация и проверенный backend processing первого учительского пилота. После обычного git clone в репозитории доступны требования, решения, технический план, исследования и сохраненные демонстрационные материалы. История чата для чтения не нужна.

## Коллеге и новому агенту

Откройте репозиторий как рабочую папку и передайте агенту:

> Прочитай AGENTS.md, используй skill smartnote-pilot и восстанови текущий контекст проекта. Затем кратко объясни, какой пилот разрабатываем, что уже готово, какие ограничения согласованы и какой следующий шаг. После этого выполняй мою задачу.

Вход — [AGENTS.md](AGENTS.md). Вся документация — [project-context/](project-context/README.md). Текущий этап — [CURRENT_STATE.md](project-context/CURRENT_STATE.md).

## Три рабочих skill

| Skill | Назначение |
|---|---|
| [smartnote-pilot](.agents/skills/smartnote-pilot/SKILL.md) | Ввести нового агента в проект и текущий этап, выбрать документы для задачи |
| [smartnote-doc-sync](.agents/skills/smartnote-doc-sync/SKILL.md) | После изменений синхронизировать требования, техническое описание и фактический статус |
| [smartnote-preflight](.agents/skills/smartnote-preflight/SKILL.md) | Перед push/merge проверить код, документацию и результаты проверок; при расхождении вызвать doc-sync |

Назначения и условия вызова закреплены в AGENTS.md. Порядок работы и карта обновлений — [AGENT_WORKFLOW.md](project-context/AGENT_WORKFLOW.md). Для другого агента без поддержки skills достаточно попросить прочитать соответствующий SKILL.md как обычную инструкцию.

## Главные документы

- [Что разрабатываем](project-context/pilot/PRODUCT.md), [сценарий учителя](project-context/pilot/TEACHER_FLOW.md), [формулы сводки](project-context/pilot/SUMMARY_METRICS.md).
- [Решения владельца](project-context/pilot/DECISIONS.md), [итоговые статусы вопросов](project-context/pilot/QUESTIONS.md).
- [Архитектура и API](project-context/pilot/TECHNICAL_PLAN.md), [этапы реализации](project-context/pilot/IMPLEMENTATION_PLAN.md), [приемка](project-context/pilot/TRIAL_AND_ACCEPTANCE.md).
- [AI-интеграция: проверенный промпт и контракт](project-context/pilot/AI_INTEGRATION.md), [reference-адаптер и поток съемки](project-context/pilot/ai/README.md).
- [AI-сводка класса](project-context/pilot/AI_ANALYTICS.md): контракт Q49 закрыт, backend и отдельный text-only live smoke проверены.
- [Роли/данные](project-context/pilot/DATA_AND_ACCESS.md), [логи и время](project-context/pilot/ANALYTICS.md).
- [Макеты, интерактивное демо и ролик](project-context/references/product-kit/START_HERE.html), [источники и ревизии](project-context/SOURCES.md).

Локальный учительский сценарий прошёл в Docker Compose на PostgreSQL 16 и отдельном fixture-worker. Начните с [какие env-файлы реально используются](docs/pilot/ENVIRONMENT.md), затем [команды запуска](docs/pilot/RELEASE_RUNBOOK.md) и [происхождение сборки](docs/pilot/BOOTSTRAP.md). [Приемка application](project-context/pilot/planning/application/HANDOFF.md); отдельная проверка processing включает 99 тестов и 32 случая: [отчет](project-context/pilot/planning/processing/RUNTIME_REPORT.md).

## Проверки приложения

[Pilot application](.github/workflows/application.yml) запускается для PR в `main` и `dev` и при push в эти ветки, включая итоговый коммит слияния. Фронтенд и бэкенд проверяются параллельно. [Проверка документации](.github/workflows/docs.yml) выполняется отдельно.

Для повтора используйте Node.js 22.23.3, npm 10.9.9 и чистое виртуальное окружение Python 3.12. На Linux для PDF нужен пакет `fonts-dejavu-core`. Из корня репозитория выполните

```sh
npm ci
npm run lint
npm test
npm run build

python -m pip install -c infra/pilot-python-constraints.txt -r app/requirements-test.txt
python -m pip check
python -m ruff check app tests scripts
python -m pytest tests/unit/pilot -q
cd app
python -m pytest --confcutdir tests/pilot/application tests/pilot/application tests/pilot/staff tests/pilot/source/test_auth.py tests/pilot/source/test_security_pilot.py -q
python -m pytest tests/assessment --ignore=tests/assessment/test_api.py -q
```

Oxlint проверяет TypeScript и React. Ошибки и превышение текущего лимита в 14 предупреждений React останавливают сборку. При устранении предупреждений снижайте лимит в `package.json`. Ruff проверяет синтаксис и правила Pyflakes. Сборка выполняет `tsc -b` и `vite build`.

Тесты работают без секретов, внешних моделей и БД. `--confcutdir` отделяет тесты API от родительских фикстур обработки. Интеграционный `tests/assessment/test_api.py` требует отдельной PostgreSQL. Браузерные проверки и развертывание в этот workflow не входят.

## Проверка комплекта

Из корня: python scripts/check_context.py. Проверка также запускается в GitHub на push/PR. Она находит структурные ошибки; актуальность смысла кода и документации дополнительно проверяет агент по smartnote-preflight.

Готовы [общий инженерный пакет](project-context/pilot/planning/shared/README.md) и [три подробных ТЗ](project-context/pilot/planning/README.md) с API/типами/примерами/мобильным UX/39 задачами/95 приемочными кейсами. Независимое ревью спецификации и кода processing PASS; полная сборка приложения и выпуск проверяются отдельно.

## Фото для ручного eval

[Полный набор финального eval v2](datasets/pilot-eval-v1/README.md): 76 комплектов / 84 исходных вложения, переносимый manifest и офлайн-проверка SHA256. Для пар фото требуется совместная отправка; прежний эталон и N07 errata лежат отдельно от входа.
