# Текущий этап проекта

02.12.2026 в ветке `feat/assessment-generation` реализован и проверен бэкенд составления контрольных и самостоятельных работ по трем темам 7–9 классов. Создает до 15 вариантов по правилам, сохраняет правки и выдает два PDF A4. Сравнение с Gemini и результаты независимой проверки – в [отчете](assessment-generation/BACKEND_REPORT.md). [API](assessment-generation/BACKEND_API.md) готов для подключения интерфейса после согласования. [Объем первого выпуска](assessment-generation/README.md) также включает многостраничный образец, свободный ввод и расширение каталога.

Дополнительная [проверка повышенных комплектов](assessment-generation/ADVANCED_BENCHMARK.md) охватила 40 и 80 минут и эксперимент с 20 короткими заданиями. Для квадратных уравнений улучшены шаблон с произведением и проверка разнообразия по корням. Стандартный план предупреждает о перегрузке для 20 полных задач на 40 минут. Короткий профиль пока доступен только для экспериментов.

Срез 20.11.2026. **Application, processing и release первоначально объединены в main `a7a7454` (база аудита); локальный учительский путь до сохраненной сводки реализован. После независимого аудита в изолированной `fix/release-audit` исправлены recovery/launcher, HEIC и staff history; повторная локальная fixture-приемка исправлений завершена.** Точные ревизии, команды, результаты и границы проверки — в [RELEASE_REPORT](../docs/pilot/RELEASE_REPORT.md).

Учительский пилот: готовый личный аккаунт, именованная проверка, условные тетради без ФИО, совместный комплект фото, фоновый checker, отдельные отзывы. Два этапа завершения R84/R86: ожидание/просмотр с редактированием, затем окончательное согласие фиксирует состав и запускает LLM-сводку. Контракт Q49 закрыт shared v1; обязательных rule_id в checker нет.

## Отдельная UX-ветка для ручного просмотра

Внешний live, 20.11.2026: приложение `4bd9042` развернуто на [umnaya-tetrad.ru](https://umnaya-tetrad.ru) / VPS `135.106.216.99`. Четыре сервиса healthy, frontend переведен на собранную статику, исправлены HTTPS origin/cookie, сохранена Polza и cap 500 RUB. Через Playwright проверены вход/выход и сохранение сессии двух тестовых ролей: teacher и staff. Платных запросов и полного внешнего сценария в этом выпуске не было. Приватные файлы, команды и границы — [VPS_LIVE](../docs/pilot/VPS_LIVE.md).

20.11.2026 по запросу пользователя подготовлен отдельный fixture-стенд в `ux/pilot-workbench` от `0392336`: [как пользоваться и запускать](../docs/pilot/UX_WORKBENCH.md). В нем пять подготовленных сценариев и dev-панель; сейчас этот стенд остановлен с сохранением данных. На `http://127.0.0.1:5173` работает локальный `smartnote-pilot-live` с настоящей Polza, текущим UI и без dev-панели. Обновлялся только frontend, backend и сохраненные работы не заменялись.

Ветка содержит оформление разбора и отчета, отдельные цветные результаты и отзывы учителя, счетчики фото, закрепленные навигацию и кнопки оценки, обновленный логотип со ссылкой в историю и `server.allowedHosts` для домена. В UX-стенде ключ модели пустой; панель включается только совместными fixture/dev-флагами. Env и пароль лежат вне Git. Первоначальный UX-стенд прошел 47 frontend-тестов/build и описанный ручной браузерный объем; последующие UI-итерации собирались для live без новых тестов и автоматических LLM-запросов по решению пользователя. Это не новый результат проверки качества ИИ или внешнего выпуска. 20.11.2026 UX-изменения включены в main fast-forward из `9d36edb` по прямому поручению пользователя; конфликтов не было, новых изменений кода при слиянии нет.

## Что реализовано и проверено

[Application HANDOFF](pilot/planning/application/HANDOFF.md) фиксирует общую сборку из processing в main `0f8460d`, миграции, seed, проверку доступа, приватные фото и браузерный прогон двух тетрадей до сохранённой сводки. [BOOTSTRAP](../docs/pilot/BOOTSTRAP.md) содержит команды воспроизведения.

[Processing HANDOFF](pilot/planning/processing/HANDOFF.md) – ready. Канонический прогон на `9d788953a298ff03b7e7903a6b3015cc83f3045d`, run ID `cbc35dd744f541238ce847df507546d4`: **99 PASS,0 failed,0 skipped;32/32 PROC-Cxx**,133,01 с. Python3.12.10/PostgreSQL16.15, настоящий ASGI и дочерние OS worker; чистые HEAD/tree в начале и конце. [Матрица 12 задач/32 случаев, точная команда и ограничения](pilot/planning/processing/RUNTIME_REPORT.md).

Реализованы SQL 001–015, auth/ACL/ревизии/идемпотентность, приватные durable фото, PostgreSQL queue/lease/fencing с 2 global slots, поколения/история/отзывы/skip/delete, двухэтапный финал/snapshot, отдельная аналитика/stale/retry/refresh, события/audit и safe diagnostics. Source SQL 001–007 совпадают с pinned `d62f5ecb8c1c53b1c97faf06530b8d84e691f88d`. В тестах application-owned auth/CRUD подключены test-only ASGI adapter; production processing/events/domain/worker настоящие.

R87: общий накопительный backend cap 500 RUB на все teacher /оба kind, PostgreSQL spent/holds; trusted `python -m pilot.processing.budget set-limit --rub 500` меняет cap без restart. Это не баланс Polza/месячный reset; walletinitialize/topup и отдельный pricing-файл не prerequisites. Валидный ответ с cost=null публикуется с финансовым hold; execution unknown не повторяется вслепую.

Независимое code review:99 PASS на 746504c и C01/C32 на 9d78895, no open P1/P2. Shared gate73 остается отдельной проверкой спецификаций/типов/fixtures/frozen. Документальное ревью и публикация выполняются после doc-sync; push/merge не объявляются фактом заранее.

## Отдельная живая аналитика

Prompt v1 без изменений: small6 тетрадей/7 задач и class30=120 повторенных public/synthetic benchmark Task прошли числа/refs и смысловые группы 17/11/6. Class30:81,832 с/5,06564076 RUB. Всего 3 платных text-only попытки/6,54385092 RUB: первый ответ потерян private bridge и сверен финансово, два вывода проверены. Unknown/holds0, все стоимости finalized; новых paid photo checks0. Это отдельный разрешенный smoke-бюджет 150 RUB, не runtime cap 500. [Подробности](pilot/planning/processing/RUNTIME_REPORT.md).

## Что остается not_run

- Настоящие Android/iPhone, камера/галерея/HEIC в браузере (`mobile_layout` проходит только в эмуляции).
- Внешний сервер/HTTPS/deploy/выдача школьного доступа.
- Реальная модель Polza в release-прогоне и платные вызовы.
- Интерактивный полный `run.sh up` на Windows: Bash/Docker-stub regressions и read-only Compose config прошли, фактический launcher startup этим не подтвержден.
- Самостоятельная учительская апробация, полезность и экономия полного времени.

## Локальный выпуск (REL-01–REL-12)

Историческая приемка `release_tasks` от 19.11.2026 (49 integration /14 E2E /28 frontend /24 application /8 staff) сохранена в [RELEASE_REPORT](../docs/pilot/RELEASE_REPORT.md). Она не заменяет повторную проверку после аудита main.

20.11.2026: 63 ops-теста, 43 frontend-теста и build — PASS. Усиленные REL-C24/C15: 3 PASS, настоящая очередь/worker с синтетической HTTP-границей поставщика; 60 тетрадей/240 задач, точные два запроса при временном сбое, сохранение retry через restart. Финальный браузерный набор на пересобранном image — 15 PASS, совпадение source/image SHA256 проверено. На code/test HEAD `261bb6e` application 24/staff 8/legacy 11 — PASS; backend processing 99 и полный integration 51 — PASS. Новых платных запросов нет. Публичный API, SQL, AI-промпты и общий cap 500 RUB не менялись.

B4 принят release 19.11.2026: [HANDOFF](pilot/planning/release/HANDOFF.md). Формальный статус передачи release остается `in_progress`: отдельный формат runtime-evidence с clean-tree metadata этой задачей не создавался; это не отменяет фактические PASS локальных исправлений. Общая готовность пилота не заявляется. Операторские команды — [RELEASE_RUNBOOK](../docs/pilot/RELEASE_RUNBOOK.md); секреты только в приватном env/окружении, обычный запуск не сбрасывает пароли. Организационные сведения школы описаны в SCHOOL_PROCESS.

20.11.2026 уточнена документация env без изменения кода/сервисов: [ENVIRONMENT](../docs/pilot/ENVIRONMENT.md) — шаблоны, существующие локальные файлы, приоритеты launcher/Compose/Settings, отдельные маршруты setup и хранение аккаунтов в БД. Default `pilot.env` на этой машине не создан; действующие fixture-стенды используют свои приватные `compose.env` вне Git.
