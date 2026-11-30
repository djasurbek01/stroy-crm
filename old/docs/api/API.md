# Стройка CRM: справочник API

Этот файл собирается из кода автоматически (`python scripts/export_openapi.py`), поэтому он не расходится с сервером. Правки нужно вносить в тексты `backend/app/api_docs_data.py` и `api_docs_extra.py`, а не в этот файл.

Где что лежит:

| Что | Где |
|---|---|
| Интерактивная документация (Swagger UI) | `GET /docs` на любом запущенном сервере, например `http://127.0.0.1:8000/docs` |
| Схема OpenAPI 3.1 из работающего сервера | `GET /openapi.json` |
| Схема OpenAPI 3.1 файлом | `docs/api/openapi.json` (импортируется в Postman, Insomnia, генераторы клиентов) |
| Этот справочник | `docs/api/API.md` |

## Быстрый старт

Вход держится на cookie `token`. API-ключей и заголовка `Authorization` нет. В `curl` cookie сохраняется в файл (`-c`) и отправляется обратно (`-b`).

```bash
BASE=http://127.0.0.1:8000

# 1. Новая организация и владелец (или POST /auth/login для существующего пользователя)
curl -c jar.txt -H 'Content-Type: application/json' \
  -d '{"email":"owner@example.com","password":"Kirpich-2026-Dom","name":"Иван Петров","org_name":"ДомоСтрой"}' \
  $BASE/auth/register

# 2. Создать объект
curl -b jar.txt -H 'Content-Type: application/json' -d '{"name":"Дом на Лесной","address":"Екатеринбург, Лесная 5"}' $BASE/projects

# 3. Загрузить документ с цепочкой виз (multipart)
curl -b jar.txt -F title='Раздел КР' \
  -F chain='[{"label":"Главный инженер"},{"label":"Заказчик","side":"customer"}]' \
  -F file=@kr.pdf $BASE/projects/1/proj-docs

# 4. Дать заказчику ссылку и посмотреть то, что видит он (вход не нужен)
curl -b jar.txt -X POST $BASE/projects/1/customer-link
curl $BASE/public/customer/<токен из ответа>
```

Запросы из `curl` и серверного кода проходят проверку `Origin` (заголовка нет). Запросы из браузера со сторонней страницы блокируются: CORS на сервере не включён.

## Роли и права

Сервер проверяет право на каждом изменяющем адресе. Интерфейс только прячет кнопки. Свои права пользователь видит в `GET /auth/me`, поле `can`.

| Право | owner | manager | foreman | buyer | accountant | pm | storekeeper |
|---|---|---|---|---|---|---|---|
| `ai.use` | да | да |  | да | да |  |  |
| `analytics.read` | да | да |  |  |  |  |  |
| `audit.read` | да |  |  |  |  |  |  |
| `budget.write` | да |  |  |  |  | да |  |
| `camera.read` | да | да | да | да | да | да | да |
| `camera.write` | да |  | да |  |  | да |  |
| `chat.read` | да | да | да | да | да | да | да |
| `chat.write` | да | да | да | да | да | да | да |
| `contacts.write` | да | да |  | да | да |  |  |
| `contracts.write` | да |  |  | да |  |  |  |
| `deals.write` | да | да |  |  |  |  |  |
| `demo.manage` | да |  |  |  |  |  |  |
| `documents.write` | да | да | да | да | да | да | да |
| `estimates.approve` | да |  |  |  |  |  |  |
| `estimates.read` | да | да |  | да | да | да |  |
| `estimates.write` | да |  |  |  |  | да |  |
| `feed.read` | да | да | да | да | да | да | да |
| `finance.read` | да |  |  |  | да | да |  |
| `finance.write` | да |  |  |  | да |  |  |
| `goal.write` | да |  |  |  |  |  |  |
| `inspections.perform` | да |  |  |  |  | да |  |
| `inspections.read` | да | да | да | да | да | да | да |
| `inspections.request` | да |  | да |  |  | да |  |
| `leads.manage` | да | да |  |  |  |  |  |
| `materials.issue` | да |  |  |  |  |  | да |
| `materials.read` | да | да | да | да | да | да | да |
| `materials.request` | да |  | да |  |  | да |  |
| `materials.write` | да |  |  | да |  |  | да |
| `money.read` | да |  |  |  | да |  |  |
| `money.write` | да |  |  |  | да |  |  |
| `payroll.read` | да |  |  |  | да |  |  |
| `payroll.write` | да |  |  |  | да |  |  |
| `pdocs.read` | да | да | да | да | да | да | да |
| `pdocs.write` | да |  | да |  |  | да |  |
| `pipelines.admin` | да |  |  |  |  |  |  |
| `portfolio.read` | да |  |  |  | да | да |  |
| `projects.write` | да |  |  |  |  | да |  |
| `purchases.write` | да |  | да | да |  | да |  |
| `reports.read` | да | да | да | да | да | да | да |
| `reports.write` | да |  | да |  |  | да |  |
| `settings.manage` | да |  |  |  |  |  |  |
| `sitetasks.read` | да | да | да | да | да | да | да |
| `sitetasks.write` | да |  | да |  |  | да |  |
| `stages.read` | да | да | да | да | да | да | да |
| `stages.write` | да |  | да |  |  | да |  |
| `tasks.review` | да |  |  |  |  | да |  |
| `team.manage` | да |  |  |  |  |  |  |
| `timesheet.read` | да |  | да |  | да | да |  |
| `timesheet.write` | да |  | да |  |  | да |  |
| `trash.manage` | да |  |  |  |  |  |  |

Роли: `owner` владелец, `manager` менеджер по продажам, `foreman` прораб, `buyer` снабженец, `accountant` бухгалтер.

## Лимиты частоты

При превышении сервер отвечает 429 `too_many_attempts` с заголовком `Retry-After` (секунды). Счётчики хранятся в базе и переживают перезапуск. Список собран разбором кода.

| Что ограничено | Запросов | За какое время |
|---|---|---|
| Чтение чата заказчиком, на один IP | 1500 | 1 час |
| Сообщения заказчика в чат, на один IP | 60 | 1 час |
| Скачивание документов заказчиком, на один IP | 300 | 1 час |
| Закрытие задач заказчиком, на один IP | 60 | 1 час |
| Скачивание фото и видео заказчиком, на один IP | 1200 | 1 час |
| Страница заказчика, на один IP | 240 | 1 час |
| Просьбы заказчика подрядчику, на один IP | 20 | 1 час |
| Визы заказчика, на один IP | 40 | 1 час |
| Запрос сброса пароля, на один IP | 10 | 1 час |
| Заявка с сайта, на один IP | 6 | 1 час |
| Заявки на один ключ организации | 120 | 1 час |
| Вход: неудачные попытки на одну почту | 5 | 15 мин |
| Вход: неудачные попытки с одного IP | 30 | 15 мин |
| Принятие предложения клиентом, на один IP | 10 | 1 час |
| Просмотр коммерческого предложения по ссылке, на один IP | 120 | 1 час |
| Смена пароля, на пользователя | 5 | 15 мин |
| Регистрация организации, на один IP | 10 | 1 час |
| Сброс пароля по токену из письма, на один IP | 20 | 1 час |

Отдельно: распознавание документов ИИ ограничено числом в сутки на организацию (`STROY_AI_DAILY_LIMIT`, по умолчанию 30), ответ 429 `ai_limit_reached`.

## Каталог операций

### auth

Регистрация, вход, выход, пароль. Вход держится на cookie `token`.

| Метод | Адрес | Что делает | Доступ |
|---|---|---|---|
| GET | `/auth/config` | Что включено на сервере | без входа |
| POST | `/auth/register` | Регистрация организации и владельца | без входа |
| POST | `/auth/login` | Вход | без входа |
| POST | `/auth/logout` | Выход | без входа |
| POST | `/auth/logout-all` | Выйти на всех остальных устройствах | вход |
| GET | `/auth/me` | Текущий пользователь | вход |
| POST | `/auth/password` | Смена пароля | вход |
| POST | `/auth/forgot` | Запрос на сброс пароля | без входа |
| POST | `/auth/reset` | Сброс пароля по токену из письма | без входа |

### projects

Строительные объекты организации.

| Метод | Адрес | Что делает | Доступ |
|---|---|---|---|
| GET | `/projects` | Список объектов | вход |
| POST | `/projects` | Создать объект | право `projects.write` |
| GET | `/projects/{project_id}` | Объект по номеру | вход |
| PATCH | `/projects/{project_id}` | Изменить объект | право `projects.write` |

### counterparties

Контрагенты: заказчики, подрядчики, поставщики (в интерфейсе раздел «Контакты»).

| Метод | Адрес | Что делает | Доступ |
|---|---|---|---|
| GET | `/counterparties` | Список контрагентов | вход |
| POST | `/counterparties` | Создать контрагента | право `contacts.write` |
| GET | `/counterparties/{counterparty_id}` | Контрагент по номеру | вход |

### home

Рабочий стол, быстрый поиск и карточка контрагента.

| Метод | Адрес | Что делает | Доступ |
|---|---|---|---|
| PATCH | `/counterparties/{counterparty_id}` | Изменить контрагента | право `contacts.write` |
| GET | `/home` | Данные рабочего стола | вход |
| GET | `/search` | Быстрый поиск | вход |
| GET | `/counterparties/{counterparty_id}/overview` | Карточка контрагента с историей | вход |

### documents

Документы объекта: версии, согласование, поиск. Чеки тоже документы (тип `receipt`).

| Метод | Адрес | Что делает | Доступ |
|---|---|---|---|
| POST | `/projects/{project_id}/documents` | Загрузить документ | вход |
| GET | `/documents` | Список документов | вход |
| GET | `/documents/{document_id}` | Документ с версиями и историей согласования | вход |
| GET | `/documents/{document_id}/download` | Скачать файл документа | вход |
| POST | `/documents/{document_id}/versions` | Загрузить новую версию документа | вход |
| POST | `/documents/{document_id}/submit` | Отправить документ на согласование | вход |
| POST | `/documents/{document_id}/decision` | Согласовать или отклонить документ | вход |
| GET | `/tasks` | Мои документы на согласовании | вход |

### contracts

Договоры по объектам.

| Метод | Адрес | Что делает | Доступ |
|---|---|---|---|
| POST | `/projects/{project_id}/contracts` | Создать договор | право `contracts.write` |
| GET | `/contracts` | Список договоров | вход |
| GET | `/contracts/{contract_id}` | Договор по номеру | вход |
| PATCH | `/contracts/{contract_id}` | Изменить договор | право `contracts.write` |

### purchases

Закупки: что нужно купить, заказано, привезли, оплачено. Есть импорт из Excel.

| Метод | Адрес | Что делает | Доступ |
|---|---|---|---|
| POST | `/projects/{project_id}/purchases` | Добавить закупку | право `purchases.write` |
| GET | `/purchases` | Список закупок | вход |
| PATCH | `/purchases/{purchase_id}` | Изменить закупку | право `purchases.write` |
| POST | `/projects/{project_id}/purchases/import` | Импорт закупок из Excel | право `purchases.write` |

### team

Сотрудники организации и их роли.

| Метод | Адрес | Что делает | Доступ |
|---|---|---|---|
| GET | `/team` | Список сотрудников | вход |
| POST | `/team` | Добавить сотрудника | право `team.manage` |
| POST | `/team/{user_id}/password` | Задать сотруднику новый пароль | право `team.manage` |

### dashboard

Сводка по всем объектам.

| Метод | Адрес | Что делает | Доступ |
|---|---|---|---|
| GET | `/dashboard` | Сводка по объектам | вход |

### demo

Демо-объект с примерами для первого знакомства.

| Метод | Адрес | Что делает | Доступ |
|---|---|---|---|
| POST | `/demo` | Создать демо-объект | право `demo.manage` |
| DELETE | `/demo` | Удалить демо-объект | право `demo.manage` |

### payments

Банковские платежи: загрузка выписки и сверка со счетами.

| Метод | Адрес | Что делает | Доступ |
|---|---|---|---|
| POST | `/payments/import` | Загрузить банковскую выписку | право `money.write` |
| POST | `/payments/rematch` | Повторная сверка платежей | право `money.write` |
| GET | `/payments` | Список платежей | право `money.read` |
| PATCH | `/payments/{payment_id}` | Привязать платёж вручную | право `money.write` |

### export

Выгрузка данных для 1С и бухгалтерии (Excel и CSV).

| Метод | Адрес | Что делает | Доступ |
|---|---|---|---|
| GET | `/export.xlsx` | Выгрузка для 1С в Excel | право `money.read` |
| GET | `/export/{kind}.csv` | Выгрузка одного вида данных в CSV | право `money.read` |

### telegram

Привязка личного Telegram сотрудника для уведомлений.

| Метод | Адрес | Что делает | Доступ |
|---|---|---|---|
| GET | `/telegram/status` | Состояние Telegram | вход |
| POST | `/telegram/link` | Получить ссылку для привязки Telegram | вход |
| DELETE | `/telegram/link` | Отвязать Telegram | вход |

### pipelines

Воронки продаж и их этапы, автоматика этапа.

| Метод | Адрес | Что делает | Доступ |
|---|---|---|---|
| GET | `/pipelines` | Список воронок | вход |
| POST | `/pipelines` | Создать воронку | право `pipelines.admin` |
| PATCH | `/pipelines/{pipeline_id}` | Переименовать воронку | право `pipelines.admin` |
| DELETE | `/pipelines/{pipeline_id}` | Удалить воронку | право `pipelines.admin` |
| POST | `/pipelines/{pipeline_id}/stages` | Добавить этап воронки | право `pipelines.admin` |
| PATCH | `/stages/{stage_id}` | Изменить этап воронки | право `pipelines.admin` |
| DELETE | `/stages/{stage_id}` | Удалить этап воронки | право `pipelines.admin` |
| POST | `/pipelines/{pipeline_id}/stages/order` | Задать порядок этапов воронки | право `pipelines.admin` |
| PUT | `/stages/{stage_id}/automations` | Задать автоматику этапа | право `pipelines.admin` |

### deals

Сделки воронки, перенос по этапам, заметки, личные задачи.

| Метод | Адрес | Что делает | Доступ |
|---|---|---|---|
| GET | `/deals` | Список сделок | вход |
| POST | `/deals` | Создать сделку | право `deals.write` |
| GET | `/deals/{deal_id}` | Сделка с историей, задачами и расчётом | вход |
| PATCH | `/deals/{deal_id}` | Изменить сделку | право `deals.write` |
| POST | `/deals/{deal_id}/move` | Перенести сделку на другой этап | право `deals.write` |
| POST | `/deals/{deal_id}/notes` | Добавить заметку к сделке | право `deals.write` |
| GET | `/todos` | Список личных задач | вход |
| POST | `/todos` | Создать личную задачу | вход |
| PATCH | `/todos/{todo_id}` | Изменить личную задачу | вход |

### analytics

Аналитика воронки и план по сумме сделок.

| Метод | Адрес | Что делает | Доступ |
|---|---|---|---|
| GET | `/analytics/funnel` | Воронка: сколько сделок дошло до каждого этапа | право `analytics.read` |
| GET | `/analytics/goal` | План по сумме сделок на месяц | вход |
| PUT | `/analytics/goal` | Задать план на месяц | право `goal.write` |

### lifecycle

Удаление в корзину, восстановление, журнал действий.

| Метод | Адрес | Что делает | Доступ |
|---|---|---|---|
| DELETE | `/deals/{item_id}` | Удалить сделку (в корзину) | вход |
| DELETE | `/documents/{item_id}` | Удалить документ (в корзину) | вход |
| DELETE | `/contracts/{item_id}` | Удалить договор (в корзину) | вход |
| DELETE | `/purchases/{item_id}` | Удалить закупку (в корзину) | вход |
| DELETE | `/counterparties/{item_id}` | Удалить контрагента (в корзину) | вход |
| GET | `/trash` | Содержимое корзины | право `trash.manage` |
| POST | `/trash/{kind}/{item_id}/restore` | Восстановить из корзины | право `trash.manage` |
| GET | `/audit` | Журнал действий | право `audit.read` |

### leads

Приём заявок с сайта и их разбор («Неразобранное»).

| Метод | Адрес | Что делает | Доступ |
|---|---|---|---|
| POST | `/public/leads/{key}` | Принять заявку с сайта | без входа |
| GET | `/leads/settings` | Настройки приёма заявок | право `leads.manage` |
| POST | `/leads/settings/rotate` | Выдать новый ключ формы заявок | право `settings.manage` |
| POST | `/deals/{deal_id}/accept` | Принять заявку в работу | право `leads.manage` |
| POST | `/deals/{deal_id}/reject` | Отклонить заявку | право `leads.manage` |

### offers

Расчёт стоимости и коммерческое предложение по ссылке для клиента.

| Метод | Адрес | Что делает | Доступ |
|---|---|---|---|
| PUT | `/deals/{deal_id}/offer` | Сохранить расчёт стоимости | право `deals.write` |
| POST | `/deals/{deal_id}/offer/share` | Создать ссылку на коммерческое предложение | право `deals.write` |
| POST | `/deals/{deal_id}/offer/unshare` | Отключить ссылку на коммерческое предложение | право `deals.write` |
| GET | `/public/offers/{token}` | Коммерческое предложение для клиента | без входа |
| POST | `/public/offers/{token}/accept` | Клиент принимает предложение | без входа |
| GET | `/company` | Реквизиты компании для шапки предложения | право `deals.write` |
| PUT | `/company` | Изменить реквизиты компании | право `settings.manage` |

### ai

Подсказка полей документа по загруженному файлу (нужен ключ ИИ на сервере).

| Метод | Адрес | Что делает | Доступ |
|---|---|---|---|
| GET | `/ai/status` | Состояние ИИ-подсказок | право `ai.use` |
| POST | `/documents/recognize` | Подсказать поля документа по файлу | право `ai.use` |

### expenses

Траты по объектам из чеков.

| Метод | Адрес | Что делает | Доступ |
|---|---|---|---|
| GET | `/expenses/summary` | Траты по объектам из чеков | право `money.read` |

### timesheet

Табель: кто, когда и сколько часов работал на объекте, и зарплата по ставке.

| Метод | Адрес | Что делает | Доступ |
|---|---|---|---|
| GET | `/workers` | Список работников табеля | право `timesheet.read` |
| POST | `/workers` | Добавить работника | право `payroll.write` |
| PATCH | `/workers/{worker_id}` | Изменить работника | право `payroll.write` |
| GET | `/timesheet` | Записи табеля за период | право `timesheet.read` |
| PUT | `/timesheet` | Записать часы работника за день | право `timesheet.write` |
| GET | `/timesheet/summary` | Часы и зарплата за месяц | право `payroll.read` |

### stages

График работ: этапы объекта, готовность в процентах, ссылка для заказчика и его страница.

| Метод | Адрес | Что делает | Доступ |
|---|---|---|---|
| GET | `/projects/{project_id}/stages` | График работ объекта | право `stages.read` |
| POST | `/projects/{project_id}/stages` | Добавить этап графика | право `stages.write` |
| POST | `/projects/{project_id}/stages/template` | Подставить типовой график дома | право `stages.write` |
| POST | `/projects/{project_id}/stages/{stage_id}/shift` | Сдвинуть этап и все следующие | право `stages.write` |
| PATCH | `/work-stages/{stage_id}` | Изменить этап графика | право `stages.write` |
| DELETE | `/work-stages/{stage_id}` | Удалить этап графика | право `stages.write` |
| POST | `/projects/{project_id}/customer-link` | Создать ссылку для заказчика | право `projects.write` |
| DELETE | `/projects/{project_id}/customer-link` | Отключить ссылку для заказчика | право `projects.write` |
| GET | `/public/customer/{token}` | Страница заказчика: всё, что ему видно | без входа |

### site-tasks

Общие задачи и предписания по объекту. Их видит и подрядчик, и заказчик.

| Метод | Адрес | Что делает | Доступ |
|---|---|---|---|
| GET | `/projects/{project_id}/site-tasks` | Общие задачи объекта | право `sitetasks.read` |
| POST | `/projects/{project_id}/site-tasks` | Создать задачу или предписание | право `sitetasks.write` |
| PATCH | `/site-tasks/{task_id}` | Изменить задачу | право `sitetasks.write` |
| DELETE | `/site-tasks/{task_id}` | Удалить задачу | право `sitetasks.write` |
| POST | `/site-tasks/{task_id}/status` | Сменить статус задачи | вход |
| POST | `/public/customer/{token}/tasks` | Заказчик пишет подрядчику просьбу | без входа |
| POST | `/public/customer/{token}/tasks/{task_id}/done` | Заказчик закрывает свою задачу | без входа |

### reports

Фото- и видеоотчёты по этапам.

| Метод | Адрес | Что делает | Доступ |
|---|---|---|---|
| GET | `/projects/{project_id}/reports` | Фото и видео объекта | право `reports.read` |
| POST | `/projects/{project_id}/reports` | Загрузить фото или видео | право `reports.write` |
| GET | `/reports/{report_id}/file` | Файл фото или видео | право `reports.read` |
| DELETE | `/reports/{report_id}` | Удалить фото или видео | право `reports.write` |
| GET | `/public/customer/{token}/reports/{report_id}/file` | Файл фото или видео для заказчика | без входа |

### project-docs

Проектная документация с цепочкой виз и передачей в работу.

| Метод | Адрес | Что делает | Доступ |
|---|---|---|---|
| GET | `/projects/{project_id}/proj-docs` | Проектная документация объекта | право `pdocs.read` |
| POST | `/projects/{project_id}/proj-docs` | Загрузить документ и запустить визирование | право `pdocs.write` |
| POST | `/proj-docs/{doc_id}/version` | Загрузить новую версию | право `pdocs.write` |
| POST | `/proj-docs/{doc_id}/visas/{visa_id}/decide` | Поставить визу сотрудника | вход |
| POST | `/proj-docs/{doc_id}/release` | Передать документ в работу | право `pdocs.write` |
| DELETE | `/proj-docs/{doc_id}` | Удалить документ с визами | право `pdocs.write` |
| GET | `/proj-docs/{doc_id}/file` | Скачать файл документа | право `pdocs.read` |
| GET | `/public/customer/{token}/docs/{doc_id}/file` | Файл документа для заказчика | без входа |
| POST | `/public/customer/{token}/docs/{doc_id}/visas/{visa_id}/decide` | Заказчик ставит свою визу | без входа |

### chat

Чат объекта: сотрудники и заказчик по ссылке.

| Метод | Адрес | Что делает | Доступ |
|---|---|---|---|
| GET | `/projects/{project_id}/chat` | Сообщения чата объекта | право `chat.read` |
| POST | `/projects/{project_id}/chat` | Написать в чат от сотрудника | право `chat.write` |
| POST | `/projects/{project_id}/chat/seen` | Отметить чат прочитанным | право `chat.read` |
| GET | `/public/customer/{token}/chat` | Сообщения чата для заказчика | без входа |
| POST | `/public/customer/{token}/chat` | Заказчик пишет в чат | без входа |

### site-extras

Лента событий объекта и ссылка на камеру.

| Метод | Адрес | Что делает | Доступ |
|---|---|---|---|
| GET | `/projects/{project_id}/activity` | Лента событий объекта | право `feed.read` |
| GET | `/projects/{project_id}/camera` | Ссылка на камеру объекта | право `camera.read` |
| PUT | `/projects/{project_id}/camera` | Сохранить ссылку на камеру | право `camera.write` |

### notifications

Уведомления внутри системы: назначенные задачи, приёмка, просрочки, заявки.

| Метод | Адрес | Что делает | Доступ |
|---|---|---|---|
| GET | `/notifications` | Мои уведомления | вход |
| POST | `/notifications/read` | Отметить прочитанными | вход |

### inspections

Приёмка этапов: запрос проверки, результат, замечания, повторная проверка.

| Метод | Адрес | Что делает | Доступ |
|---|---|---|---|
| GET | `/projects/{project_id}/inspections` | Приёмки объекта | право `inspections.read` |
| POST | `/projects/{project_id}/inspections` | Отправить этап на приёмку | право `inspections.request` |
| POST | `/inspections/{inspection_id}/result` | Записать результат проверки | право `inspections.perform` |
| POST | `/inspections/{inspection_id}/reinspect` | Запросить повторную проверку | право `inspections.request` |

### finance

Деньги объекта: бюджет, факт, прогноз, график платежей заказчика.

| Метод | Адрес | Что делает | Доступ |
|---|---|---|---|
| GET | `/projects/{project_id}/finance` | Деньги объекта | право `finance.read` |
| PUT | `/projects/{project_id}/budget` | Задать бюджет объекта | право `budget.write` |
| POST | `/projects/{project_id}/plan-items` | Добавить платёж заказчика | право `budget.write` |
| PATCH | `/plan-items/{item_id}` | Изменить платёж заказчика | право `budget.write` |
| DELETE | `/plan-items/{item_id}` | Удалить платёж заказчика | право `budget.write` |
| POST | `/plan-items/{item_id}/receive` | Записать поступление денег | право `finance.write` |

### materials

Склад: справочник материалов, приход и выдача, заявки прорабов, закупка недостающего.

| Метод | Адрес | Что делает | Доступ |
|---|---|---|---|
| GET | `/materials` | Склад: материалы и остатки | право `materials.read` |
| POST | `/materials` | Добавить материал | право `materials.write` |
| PATCH | `/materials/{material_id}` | Изменить материал | право `materials.write` |
| GET | `/materials/{material_id}/movements` | История движения материала | право `materials.read` |
| POST | `/materials/{material_id}/movements` | Записать движение по складу | право `materials.write` |
| GET | `/material-requests` | Все заявки на материалы | право `materials.read` |
| GET | `/projects/{project_id}/material-requests` | Заявки объекта | право `materials.read` |
| POST | `/projects/{project_id}/material-requests` | Создать заявку на материал | право `materials.request` |
| POST | `/material-requests/{request_id}/issue` | Выдать по заявке | право `materials.issue` |
| POST | `/material-requests/{request_id}/to-purchase` | Превратить недостачу в закупку | право `materials.write` |
| POST | `/material-requests/{request_id}/cancel` | Отменить заявку | право `materials.request` |
| POST | `/purchases/{purchase_id}/receive` | Принять закупку на склад | право `materials.write` |
| GET | `/projects/{project_id}/materials` | Материалы объекта | право `materials.read` |

### estimates

Сметы объекта: разделы, наценка, версии, утверждение, перенос в бюджет.

| Метод | Адрес | Что делает | Доступ |
|---|---|---|---|
| GET | `/projects/{project_id}/estimates` | Сметы объекта | право `estimates.read` |
| POST | `/projects/{project_id}/estimates` | Создать смету | право `estimates.write` |
| GET | `/estimates/compare` | Сравнить две версии сметы | право `estimates.read` |
| GET | `/estimates/{estimate_id}` | Смета с позициями | право `estimates.read` |
| PUT | `/estimates/{estimate_id}` | Изменить смету | право `estimates.write` |
| DELETE | `/estimates/{estimate_id}` | Удалить черновик сметы | право `estimates.write` |
| POST | `/estimates/{estimate_id}/new-version` | Новая версия сметы | право `estimates.write` |
| POST | `/estimates/{estimate_id}/approve` | Утвердить смету | право `estimates.approve` |
| POST | `/estimates/{estimate_id}/apply-budget` | Перенести смету в бюджет | право `budget.write` |

### portfolio

Панель руководителя: все объекты, проблемы и нагрузка сотрудников.

| Метод | Адрес | Что делает | Доступ |
|---|---|---|---|
| GET | `/portfolio` | Панель руководителя | право `portfolio.read` |
| GET | `/portfolio/workload` | Нагрузка сотрудников | право `portfolio.read` |

### без группы

| Метод | Адрес | Что делает | Доступ |
|---|---|---|---|
| GET | `/health` | Проверка работоспособности | без входа |

## Справочник кодов ошибок

Бизнес-ошибка приходит как `{"detail": "код"}`. Коды и статусы найдены разбором кода обработчиков и вложенных проверок (`own_project`, проверки лимитов и т. п.). Тексты в колонке «Смысл» те же, что показывает интерфейс; пусто там, где интерфейс текст не показывает.

| Код | Статус | Смысл | Где встречается |
|---|---|---|---|
| `<вид>_not_found` | 404 |  | `DELETE /contracts/{item_id}`, `DELETE /counterparties/{item_id}`, `DELETE /deals/{item_id}` и ещё 2 |
| `ai_bad_answer` | 502 | ИИ не смог разобрать этот документ. Заполните поля вручную. | `POST /documents/recognize` |
| `ai_file_type` | 422 | ИИ читает только фото (JPG, PNG, WebP) и PDF. | `POST /documents/recognize` |
| `ai_limit_reached` | 429 | На сегодня запросы к ИИ закончились. Заполните поля вручную, завтра лимит обновится. | `POST /documents/recognize` |
| `ai_not_configured` | 503 | Подсказки ИИ не подключены. Заполните поля вручную. | `POST /documents/recognize` |
| `ai_unavailable` | 502 | ИИ сейчас не отвечает. Заполните поля вручную или попробуйте позже. | `POST /documents/recognize` |
| `already_accepted` | 409 | Этот этап уже принят. | `POST /projects/{project_id}/inspections` |
| `already_received` | 409 | Эта закупка уже поступила на склад. | `POST /purchases/{purchase_id}/receive` |
| `amount_below_received` | 422 | Сумма не может быть меньше уже полученной. | `PATCH /plan-items/{item_id}` |
| `assignee_not_found` | 404 | Такого сотрудника нет в вашей компании. | `PATCH /deals/{deal_id}`, `PATCH /projects/{project_id}`, `PATCH /site-tasks/{task_id}` и ещё 10 |
| `bad_category` | 422 | Неверная статья расхода. | `POST /projects/{project_id}/documents` |
| `bad_credentials` | 401 | Неверный email или пароль. | `POST /auth/login` |
| `bad_doc_type` | 422 | Неверный вид документа. | `POST /projects/{project_id}/documents` |
| `bad_excel_file` | 422 | Не удалось прочитать файл. Нужна таблица Excel (.xlsx). | `POST /projects/{project_id}/purchases/import` |
| `bad_month` | 422 | Месяц указан неверно. | `GET /analytics/goal`, `GET /home`, `GET /timesheet/summary` и ещё 1 |
| `bad_period` | 422 | Неверный период. | `GET /timesheet` |
| `bad_reset_token` | 400 | Ссылка для сброса недействительна или устарела. Запросите новую. | `POST /auth/reset` |
| `bad_stage_order` | 422 | Не получилось поменять порядок этапов. Обновите страницу. | `POST /pipelines/{pipeline_id}/stages/order` |
| `bad_statement_file` | 422 | Не удалось прочитать файл выписки. | `POST /payments/import` |
| `bad_transition` | 409 | Из текущего состояния сюда перейти нельзя. | `PATCH /site-tasks/{task_id}`, `POST /site-tasks/{task_id}/status` |
| `camera_url_invalid` | 422 | Ссылка на камеру должна начинаться с https:// | `PUT /projects/{project_id}/camera` |
| `chain_invalid` | 422 | Цепочка виз заполнена неверно. | `POST /projects/{project_id}/proj-docs` |
| `chain_required` | 422 | Добавьте хотя бы одну визу. | `POST /projects/{project_id}/proj-docs` |
| `chain_too_long` | 422 | Не больше 10 виз в цепочке. | `POST /projects/{project_id}/proj-docs` |
| `contact_required` | 422 | Оставьте телефон или почту, чтобы мы могли связаться. | `POST /public/leads/{key}` |
| `contract_not_found` | 404 | Договор не найден. | `GET /contracts/{contract_id}`, `PATCH /contracts/{contract_id}`, `PATCH /purchases/{purchase_id}` и ещё 2 |
| `counterparty_not_found` | 404 | Контакт не найден. | `GET /counterparties/{counterparty_id}`, `GET /counterparties/{counterparty_id}/overview`, `PATCH /contracts/{contract_id}` и ещё 11 |
| `dates_order` | 422 | Конец этапа не может быть раньше начала. | `PATCH /work-stages/{stage_id}`, `POST /projects/{project_id}/stages` |
| `day_over_24` | 422 | У человека в сумме получается больше 24 часов за день. Проверьте часы на других объектах. | `PUT /timesheet` |
| `deal_not_found` | 404 | Сделка не найдена. | `GET /deals/{deal_id}`, `PATCH /deals/{deal_id}`, `POST /deals/{deal_id}/accept` и ещё 7 |
| `demo_not_found` | 404 | Демо-объекта нет. | `DELETE /demo` |
| `depends_cycle` | 422 | Этапы не могут зависеть друг от друга по кругу. | `PATCH /work-stages/{stage_id}`, `POST /projects/{project_id}/stages` |
| `different_projects` | 422 | Сравнивать можно только сметы одного объекта. | `GET /estimates/compare` |
| `document_has_payments` | 409 | К этому счёту привязаны оплаты. Сначала отвяжите их в разделе «Платежи». | `DELETE /contracts/{item_id}`, `DELETE /counterparties/{item_id}`, `DELETE /deals/{item_id}` и ещё 2 |
| `document_not_found` | 404 | Документ не найден. | `GET /documents/{document_id}`, `GET /documents/{document_id}/download`, `PATCH /payments/{payment_id}` и ещё 3 |
| `document_signed` | 409 | Подписанный документ менять нельзя. | `POST /documents/{document_id}/versions` |
| `draft_exists` | 409 | Черновик новой версии уже есть. Сначала доработайте или удалите его. | `POST /estimates/{estimate_id}/new-version` |
| `duplicate_category` | 422 | Статья расходов указана дважды. | `PUT /projects/{project_id}/budget` |
| `email_taken` | 409 | Этот email уже занят. | `POST /auth/register`, `POST /team` |
| `empty_estimate` | 422 | В смете нет позиций. | `POST /estimates/{estimate_id}/approve` |
| `empty_excel_file` | 422 | В таблице нет данных. | `POST /payments/import`, `POST /projects/{project_id}/purchases/import` |
| `estimate_exists` | 409 | Смета с таким названием уже есть. Создайте для неё новую версию. | `POST /projects/{project_id}/estimates`, `PUT /estimates/{estimate_id}` |
| `estimate_not_found` | 404 | Смета не найдена. | `DELETE /estimates/{estimate_id}`, `GET /estimates/compare`, `GET /estimates/{estimate_id}` и ещё 4 |
| `file_empty` | 422 | Файл пустой. | `POST /documents/recognize`, `POST /documents/{document_id}/versions`, `POST /payments/import` и ещё 4 |
| `file_missing` | 404 | Файл не найден на сервере. Загрузите документ заново. | `GET /documents/{document_id}/download` |
| `file_too_large` | 413 | Файл больше 25 МБ. | `POST /documents/recognize`, `POST /documents/{document_id}/versions`, `POST /payments/import` и ещё 4 |
| `file_type_not_allowed` | 422 | Такой тип файла не подходит. Загрузите PDF, фото, Word или Excel. | `POST /documents/{document_id}/versions`, `POST /payments/import`, `POST /proj-docs/{doc_id}/version` и ещё 2 |
| `fix_by_required` | 422 | Укажите срок устранения замечаний. | `POST /inspections/{inspection_id}/result` |
| `forbidden` | 403 | У вашей роли нет прав на это действие. | `DELETE /contracts/{item_id}`, `DELETE /counterparties/{item_id}`, `DELETE /deals/{item_id}` и ещё 119 |
| `future_date` | 422 | Часы можно записать только за сегодня или за прошедшие дни. | `PUT /timesheet` |
| `inspection_closed` | 409 | Эта проверка уже проведена. | `POST /inspections/{inspection_id}/result` |
| `inspection_not_found` | 404 | Проверка не найдена. | `POST /inspections/{inspection_id}/reinspect`, `POST /inspections/{inspection_id}/result` |
| `inspection_open` | 409 | Этап уже ждёт проверки. | `POST /inspections/{inspection_id}/reinspect`, `POST /projects/{project_id}/inspections` |
| `item_required` | 422 | Напишите, что нужно, или выберите материал. | `POST /projects/{project_id}/material-requests` |
| `last_pipeline` | 409 | Это единственная воронка, её удалить нельзя. | `DELETE /pipelines/{pipeline_id}` |
| `last_stage` | 409 | Это последний этап воронки, его удалить нельзя. | `DELETE /stages/{stage_id}` |
| `lead_form_not_found` | 404 | Эта форма заявки больше не работает. | `POST /public/leads/{key}` |
| `link_not_found` | 404 | Ссылка не найдена или отключена. | `GET /public/customer/{token}`, `GET /public/customer/{token}/chat`, `POST /public/customer/{token}/chat` и ещё 2 |
| `material_exists` | 409 | Такой материал уже есть в справочнике. | `PATCH /materials/{material_id}`, `POST /materials` |
| `material_not_found` | 404 | Материал не найден. | `GET /materials/{material_id}/movements`, `PATCH /materials/{material_id}`, `POST /material-requests/{request_id}/issue` и ещё 4 |
| `material_not_linked` | 422 | Выберите материал из справочника, чтобы выдать его со склада. | `POST /material-requests/{request_id}/issue` |
| `no_item_column` | 422 | В таблице нет колонки «Наименование». Добавьте её в первую строку. | `POST /projects/{project_id}/purchases/import` |
| `no_payment_columns` | 422 | В таблице нужны колонки «Дата» и «Сумма» (или «Приход» и «Расход»). | `POST /payments/import` |
| `not_1c_statement` | 422 | Это не выписка в формате для 1С. Выгрузите из банка файл .txt «для 1С» или таблицу Excel. | `POST /payments/import` |
| `not_a_draft` | 409 | Документ уже отправлен на согласование. | `POST /documents/{document_id}/submit` |
| `not_approved` | 409 | Передать в работу можно, когда все визы подписаны. | `POST /estimates/{estimate_id}/apply-budget`, `POST /proj-docs/{doc_id}/release` |
| `not_authenticated` | 401 | Войдите в систему заново. | `DELETE /contracts/{item_id}`, `DELETE /counterparties/{item_id}`, `DELETE /deals/{item_id}` и ещё 155 |
| `not_customer_task` | 403 | Эту задачу выполняет подрядчик. | `POST /public/customer/{token}/tasks/{task_id}/done` |
| `not_customer_visa` | 403 | Эту визу ставит подрядчик. | `POST /public/customer/{token}/docs/{doc_id}/visas/{visa_id}/decide` |
| `not_draft` | 409 | Менять можно только черновик. Для утверждённой сметы создайте новую версию. | `DELETE /estimates/{estimate_id}`, `POST /estimates/{estimate_id}/approve`, `PUT /estimates/{estimate_id}` |
| `not_enough_stock` | 409 | На складе недостаточно материала. | `POST /material-requests/{request_id}/issue`, `POST /materials/{material_id}/movements`, `POST /purchases/{purchase_id}/receive` |
| `not_failed` | 409 | Повторная проверка нужна только после замечаний. | `POST /inspections/{inspection_id}/reinspect` |
| `not_in_review` | 409 | Документ сейчас не на согласовании. | `POST /documents/{document_id}/decision` |
| `not_in_trash` | 404 | Этого уже нет в корзине. | `POST /trash/{kind}/{item_id}/restore` |
| `not_unsorted` | 409 | Эта заявка уже обработана. | `POST /deals/{deal_id}/accept`, `POST /deals/{deal_id}/reject` |
| `not_your_document` | 403 | Согласовать может только назначенный сотрудник или владелец. | `POST /documents/{document_id}/decision` |
| `not_your_task` | 403 | Менять эту задачу может только её исполнитель или руководитель. | `POST /site-tasks/{task_id}/status` |
| `not_your_visa` | 403 | Эту визу ставит другой человек. | `POST /proj-docs/{doc_id}/visas/{visa_id}/decide` |
| `note_required` | 422 | Напишите причину списания. | `POST /material-requests/{request_id}/issue`, `POST /materials/{material_id}/movements`, `POST /purchases/{purchase_id}/receive` |
| `nothing_to_buy` | 409 | Закупать нечего: заявка закрыта или выдана полностью. | `POST /material-requests/{request_id}/to-purchase` |
| `offer_expired` | 409 | Срок предложения истёк. | `POST /public/offers/{token}/accept` |
| `offer_is_empty` | 409 | Сначала добавьте в расчёт хотя бы одну позицию и сохраните. | `POST /deals/{deal_id}/offer/share` |
| `offer_not_found` | 404 | Предложение не найдено или ссылка отключена. | `GET /public/offers/{token}`, `POST /public/offers/{token}/accept` |
| `over_received` | 422 | Сумма больше остатка по этому платежу. | `POST /plan-items/{item_id}/receive` |
| `payment_not_found` | 404 | Платёж не найден. | `PATCH /payments/{payment_id}` |
| `pdoc_not_found` | 404 | Документ не найден. | `DELETE /proj-docs/{doc_id}`, `GET /proj-docs/{doc_id}/file`, `GET /public/customer/{token}/docs/{doc_id}/file` и ещё 4 |
| `photo_too_large` | 413 | Фото больше 8 МБ. Сделайте снимок поменьше. | `POST /projects/{project_id}/reports` |
| `pipeline_has_deals` | 409 | В воронке есть сделки. Сначала перенесите или завершите их. | `DELETE /pipelines/{pipeline_id}` |
| `pipeline_has_no_stages` | 409 | В воронке нет этапов. Добавьте этап в настройках воронки. | `POST /deals` |
| `pipeline_limit_reached` | 403 | На пакете «Старт» доступна одна воронка. Несколько воронок есть в пакете «Бизнес». | `POST /pipelines` |
| `pipeline_not_found` | 404 | Воронка не найдена. | `DELETE /pipelines/{pipeline_id}`, `GET /analytics/funnel`, `PATCH /pipelines/{pipeline_id}` и ещё 3 |
| `plan_item_not_found` | 404 | Платёж не найден. | `DELETE /plan-items/{item_id}`, `PATCH /plan-items/{item_id}`, `POST /plan-items/{item_id}/receive` |
| `plan_item_paid` | 409 | По этому платежу уже есть поступления, удалить его нельзя. | `DELETE /plan-items/{item_id}` |
| `project_limit_reached` | 403 | На пакете «Старт» можно вести до 3 объектов. Для большего числа нужен пакет «Бизнес». | `POST /projects` |
| `project_not_found` | 404 | Объект не найден. | `DELETE /projects/{project_id}/customer-link`, `GET /export.xlsx`, `GET /export/{kind}.csv` и ещё 39 |
| `project_required` | 422 | Выберите объект, на который выдаётся материал. | `POST /material-requests/{request_id}/issue`, `POST /materials/{material_id}/movements`, `POST /purchases/{purchase_id}/receive` |
| `purchase_exists` | 409 | По этой заявке закупка уже создана. | `POST /material-requests/{request_id}/to-purchase` |
| `purchase_not_found` | 404 | Закупка не найдена. | `PATCH /purchases/{purchase_id}`, `POST /purchases/{purchase_id}/receive` |
| `reason_required` | 422 | Укажите причину. | `PATCH /site-tasks/{task_id}`, `POST /site-tasks/{task_id}/status` |
| `remarks_open` | 409 | Сначала нужно исправить все замечания. | `POST /inspections/{inspection_id}/reinspect` |
| `remarks_required` | 422 | Добавьте хотя бы одно замечание. | `POST /inspections/{inspection_id}/result` |
| `report_not_found` | 404 | Фото или видео не найдено. | `DELETE /reports/{report_id}`, `GET /public/customer/{token}/reports/{report_id}/file`, `GET /reports/{report_id}/file` и ещё 1 |
| `report_type_not_allowed` | 422 | Подходят фото (JPG, PNG, WebP) и короткое видео (MP4, WebM). | `POST /projects/{project_id}/reports` |
| `reports_storage_full` | 507 | Место под отчёты закончилось. Удалите старые фото и видео. | `POST /projects/{project_id}/reports` |
| `request_closed` | 409 | Заявка уже закрыта. | `POST /material-requests/{request_id}/cancel`, `POST /material-requests/{request_id}/issue` |
| `request_not_found` | 404 | Заявка не найдена. | `POST /material-requests/{request_id}/cancel`, `POST /material-requests/{request_id}/issue`, `POST /material-requests/{request_id}/to-purchase` |
| `review_required` | 409 | Эту задачу нужно отправить на проверку, сразу выполненной её отметить нельзя. | `PATCH /site-tasks/{task_id}`, `POST /site-tasks/{task_id}/status` |
| `stage_has_deals` | 409 | На этом этапе есть сделки. Сначала перенесите их на другой этап. | `DELETE /stages/{stage_id}` |
| `stage_has_inspections` | 409 | У этапа есть история приёмки, удалять его нельзя. | `DELETE /work-stages/{stage_id}` |
| `stage_not_complete` | 409 | Приёмка возможна, когда готовность этапа 100%. | `POST /inspections/{inspection_id}/reinspect`, `POST /projects/{project_id}/inspections` |
| `stage_not_found` | 404 | Этап не найден. | `DELETE /stages/{stage_id}`, `DELETE /work-stages/{stage_id}`, `PATCH /site-tasks/{task_id}` и ещё 11 |
| `stages_exist` | 409 | Этапы уже есть, типовой график подставляется только в пустой объект. | `POST /projects/{project_id}/stages/template` |
| `task_not_found` | 404 | Задача не найдена. | `DELETE /site-tasks/{task_id}`, `PATCH /site-tasks/{task_id}`, `POST /public/customer/{token}/tasks/{task_id}/done` и ещё 1 |
| `telegram_not_configured` | 503 | Telegram пока не подключён к системе. Скажите администратору. | `POST /telegram/link` |
| `title_required` | 422 | Напишите название документа. | `POST /projects/{project_id}/proj-docs` |
| `todo_not_found` | 404 | Задача не найдена. | `PATCH /todos/{todo_id}` |
| `too_many_attempts` | 429 | Слишком много попыток. Подождите 15 минут и попробуйте снова. | `GET /public/customer/{token}`, `GET /public/customer/{token}/chat`, `GET /public/customer/{token}/docs/{doc_id}/file` и ещё 13 |
| `too_many_automations` | 422 | Слишком много действий на одном этапе (не больше 10). | `PUT /stages/{stage_id}/automations` |
| `too_many_open` | 429 | Слишком много открытых просьб. Дождитесь ответа подрядчика. | `POST /public/customer/{token}/tasks` |
| `unknown_entity` | 404 | Неизвестный раздел. | `POST /trash/{kind}/{item_id}/restore` |
| `unknown_export` | 404 | Такой выгрузки нет. | `GET /export/{kind}.csv` |
| `use_change_password` | 409 | Свой пароль меняйте в профиле. | `POST /team/{user_id}/password` |
| `use_reinspect` | 409 | По этапу были замечания: запросите повторную проверку. | `POST /projects/{project_id}/inspections` |
| `user_limit_reached` | 403 | Достигнут лимит сотрудников вашего пакета. | `POST /team` |
| `user_not_found` | 404 | Сотрудник не найден. | `POST /team/{user_id}/password` |
| `validation` | 422 | Проверьте, что все поля заполнены правильно. | `PATCH /counterparties/{counterparty_id}` |
| `version_not_found` | 404 | Такой версии файла нет. | `GET /documents/{document_id}/download` |
| `video_too_large` | 413 | Видео больше 25 МБ. Снимите ролик покороче, до 30 секунд. | `POST /projects/{project_id}/reports` |
| `visa_not_active` | 409 | Эта виза пока не ваша очередь или уже поставлена. | `POST /proj-docs/{doc_id}/visas/{visa_id}/decide`, `POST /public/customer/{token}/docs/{doc_id}/visas/{visa_id}/decide` |
| `visa_not_found` | 404 | Виза не найдена. | `POST /proj-docs/{doc_id}/visas/{visa_id}/decide`, `POST /public/customer/{token}/docs/{doc_id}/visas/{visa_id}/decide` |
| `weak_password` | 422 | Пароль слишком простой: нужно не меньше 8 символов, буквы и цифры. | `POST /auth/password`, `POST /auth/register`, `POST /auth/reset` и ещё 2 |
| `worker_not_found` | 404 | Такого сотрудника нет. | `PATCH /workers/{worker_id}`, `PUT /timesheet` |
| `wrong_password` | 403 | Текущий пароль указан неверно. | `POST /auth/password` |

Кроме перечисленных, на любой адрес с телом запроса возможен 422 в стандартном виде FastAPI (ошибка формата поля).

## Чего не хватает и на что обратить внимание

* **Только вход по паролю.** Нет API-ключей, токенов для интеграций, OAuth. Интеграция работает от имени реального пользователя: создайте для неё отдельного сотрудника с нужной ролью и входите его почтой и паролем. Cookie живёт 7 суток, потом нужен новый вход.
* **Нет версий API.** Версия в схеме (`1.0.0`) условная: адреса могут меняться вместе с приложением. Закрепляйте интеграцию за конкретной сборкой (`GET /health`, поле `build`).
* **Нет вебхуков.** Узнать о новых событиях можно только опросом (в интерфейсе чат опрашивается раз в 8 секунд) или через Telegram-уведомления сотрудников.
* **CORS не включён.** Из браузера на стороннем сайте вызывать API нельзя, только серверным кодом.
* **Нет постраничности** у списков: `/projects`, `/tasks`, `/team`, `/dashboard`, `/pipelines`, `/trash`, `/workers`, `/timesheet`, `/projects/{project_id}/site-tasks`, `/projects/{project_id}/reports`, `/projects/{project_id}/proj-docs`, `/projects/{project_id}/inspections`, `/materials`, `/materials/{material_id}/movements`, `/material-requests`, `/projects/{project_id}/material-requests`, `/projects/{project_id}/estimates`, `/portfolio/workload`, `/projects/{project_id}/activity`. Они отдают всё сразу.
* **Схемы 91 ответов выведены из реальных примеров**, а не из моделей кода (в коде эти адреса отдают словарь без описанной модели). Поля, которых не было в примере, в схему не попали; поля со значением `null` в примере описаны как `null`; пустые списки в примере описаны без вида элементов. Список: `GET /ai/status`, `GET /analytics/funnel`, `GET /analytics/goal`, `GET /audit`, `GET /auth/config`, `GET /company`, `GET /counterparties/{counterparty_id}/overview`, `GET /estimates/compare`, `GET /estimates/{estimate_id}`, `GET /expenses/summary`, `GET /health`, `GET /home`, `GET /leads/settings`, `GET /material-requests`, `GET /materials`, `GET /materials/{material_id}/movements`, `GET /notifications`, `GET /portfolio`, `GET /portfolio/workload`, `GET /projects/{project_id}/activity`, `GET /projects/{project_id}/camera`, `GET /projects/{project_id}/chat`, `GET /projects/{project_id}/estimates`, `GET /projects/{project_id}/finance`, `GET /projects/{project_id}/inspections`, `GET /projects/{project_id}/material-requests`, `GET /projects/{project_id}/materials`, `GET /projects/{project_id}/proj-docs`, `GET /projects/{project_id}/reports`, `GET /projects/{project_id}/site-tasks`, `GET /projects/{project_id}/stages`, `GET /public/customer/{token}`, `GET /public/customer/{token}/chat`, `GET /public/offers/{token}`, `GET /search`, `GET /telegram/status`, `GET /timesheet`, `GET /timesheet/summary`, `GET /trash`, `GET /workers`, `PATCH /materials/{material_id}`, `PATCH /plan-items/{item_id}`, `PATCH /site-tasks/{task_id}`, `PATCH /work-stages/{stage_id}`, `PATCH /workers/{worker_id}`, `POST /auth/forgot`, `POST /deals/{deal_id}/offer/share`, `POST /estimates/{estimate_id}/apply-budget`, `POST /estimates/{estimate_id}/approve`, `POST /estimates/{estimate_id}/new-version`, `POST /inspections/{inspection_id}/reinspect`, `POST /inspections/{inspection_id}/result`, `POST /leads/settings/rotate`, `POST /material-requests/{request_id}/cancel`, `POST /material-requests/{request_id}/issue`, `POST /material-requests/{request_id}/to-purchase`, `POST /materials`, `POST /materials/{material_id}/movements`, `POST /payments/rematch`, `POST /plan-items/{item_id}/receive`, `POST /proj-docs/{doc_id}/release`, `POST /proj-docs/{doc_id}/version`, `POST /proj-docs/{doc_id}/visas/{visa_id}/decide`, `POST /projects/{project_id}/chat`, `POST /projects/{project_id}/customer-link`, `POST /projects/{project_id}/estimates`, `POST /projects/{project_id}/inspections`, `POST /projects/{project_id}/material-requests`, `POST /projects/{project_id}/plan-items`, `POST /projects/{project_id}/proj-docs`, `POST /projects/{project_id}/reports`, `POST /projects/{project_id}/site-tasks`, `POST /projects/{project_id}/stages`, `POST /projects/{project_id}/stages/template`, `POST /projects/{project_id}/stages/{stage_id}/shift`, `POST /public/customer/{token}/chat`, `POST /public/customer/{token}/docs/{doc_id}/visas/{visa_id}/decide`, `POST /public/customer/{token}/tasks`, `POST /public/customer/{token}/tasks/{task_id}/done`, `POST /public/leads/{key}`, `POST /public/offers/{token}/accept`, `POST /purchases/{purchase_id}/receive`, `POST /site-tasks/{task_id}/status`, `POST /telegram/link`, `POST /workers`, `PUT /analytics/goal`, `PUT /company`, `PUT /estimates/{estimate_id}`, `PUT /projects/{project_id}/budget`, `PUT /projects/{project_id}/camera`, `PUT /timesheet`.
* **Примеры собраны на пустой тестовой базе** (`scripts/capture_api_examples.py`): числа, имена и номера условные. Для адресов, которые нельзя прогнать без внешних сервисов (Telegram, ИИ, почта), пример взят из кода или отсутствует (сброс пароля, распознавание документа, скачивание файлов).
* **Список ошибок собран разбором кода.** Он может не включать ошибку, которую обработчик вызывает через динамически выбранную функцию. Если вы встретили неописанный код, смотрите `detail` в ответе: он стабилен.
* **Часовые пояса.** Время приходит то без пояса (значения в UTC), то с `+00:00`. Даты без времени (`due_date`, `work_date`) пояса не имеют.
* **Два вида «этапов».** `/stages/{id}` относится к воронке сделок, `/work-stages/{id}` к графику работ объекта. Названия схожи, но это разные сущности.
* **Уведомления и вложения вне HTTP.** Telegram-бот, письма и очередь уведомлений в этот справочник не входят: это не публичный API.
* **Документация открыта всем.** `GET /docs` и `GET /openapi.json` отдаются без входа. Чтобы закрыть их на боевом сервере, задайте переменную окружения `STROY_DOCS=0` и перезапустите приложение.

