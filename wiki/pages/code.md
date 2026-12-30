# Карта реализации и проверок

Сверено — 2026-12-10. Основание — дерево исходников и тестов.

| Наблюдение | С чего начать | Следующий переход |
|---|---|---|
| Фото долго отправляется | [Хранилище браузера](../../src/pilot/uploads/storage.ts) и [очередь](../../src/pilot/uploads/queue.ts) | [Фоновый обработчик](../../app/pilot/processing/worker.py) после приема |
| Разбор не попал в сводку | [Экран разбора](../../src/pilot/screens/ReviewScreen.tsx) | [Выборка сводки](../../app/pilot/analytics/builder.py) и [валидация](../../app/pilot/analytics/validation.py) |
| Тема или вариант не создается | [Форма](../../src/assessments/AssessmentWorkspace.tsx) и [маршруты](../../app/assessments/routes.py) | [Проверки API](../../app/tests/assessment/test_api.py) |
| Печатный лист не связался с работой | [Панель бланков](../../src/assessments/AssessmentPaperPanel.tsx) | [Тираж и сканы](../../app/assessments/paper_runs.py) и [обработчик](../../app/assessments/paper_worker.py) |

## Источники

[Общие правила для изменений](../../AGENTS.md) и [карта обновления документации](../../project-context/AGENT_WORKFLOW.md). Наличие теста в дереве не подтверждает успешный прогон на выбранной версии.

## Связи

[ДЗ](homework.md) · [Генерация](generation.md) · [Бланки](paper.md) · [Окружение](operations.md)
