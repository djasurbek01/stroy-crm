<?php

namespace App\Support;

/**
 * Документация API (OpenAPI 3.1) для страницы /docs.
 *
 * Основа — схема прежней версии (resources/openapi/base.json): адреса, ответы и коды ошибок в Laravel те же.
 * Здесь к ней добавляются адреса, появившиеся после переноса (участники объекта, ход задачи, права ролей),
 * и обновляется описание входа: вместо cookie `token` теперь сессия Laravel.
 */
class ApiDocs
{
    public const BASE = 'openapi/base.json';

    /** Полная схема. */
    public static function spec(): array
    {
        $spec = json_decode(file_get_contents(resource_path(self::BASE)), true);
        $cookie = config('session.cookie');

        $spec['info']['version'] = '2.0.0';
        $spec['info']['description'] = str_replace(
            'В ответ сервер ставит cookie **`token`**: подписанный токен на 7 суток',
            "В ответ сервер ставит cookie сессии **`$cookie`** на 7 суток",
            $spec['info']['description'] ?? '',
        )."\n\n**Права ролей настраиваются владельцем** (раздел «Команда» → «Права ролей», адрес `/team/permissions`). "
            .'В описаниях операций указаны стандартные права; итоговые права сотрудника приходят в поле `can` ответа `GET /auth/me`.'
            ."\n\n**Доступ к объектам.** Владелец видит все объекты компании, остальные — только объекты, где они участники "
            .'(или назначены руководителем проекта либо прорабом). Записи чужих объектов отвечают 404.';
        $spec['components']['securitySchemes']['cookieAuth'] = [
            'type' => 'apiKey',
            'in' => 'cookie',
            'name' => $cookie,
            'description' => "Cookie сессии `$cookie` ставится при входе (`POST /auth/login`, `POST /auth/register`). Живёт 7 суток.",
        ];
        $spec['components']['securitySchemes']['bearerAuth'] = [
            'type' => 'http',
            'scheme' => 'bearer',
            'description' => 'Токен мобильного приложения (Laravel Sanctum) из `POST /api/v1/auth/token`. Заголовок `Authorization: Bearer <токен>`.',
        ];
        $spec['info']['description'] .= "\n\n## Мобильное приложение (`/api/v1`)\n\n"
            .'Все адреса API доступны и с префиксом **`/api/v1`**: например, `GET /api/v1/projects` отвечает так же, как `GET /projects`. '
            .'Приложение входит по токену, а не по cookie: `POST /api/v1/auth/token` (или `/api/v1/auth/register`, `/api/v1/auth/reset`) '
            .'возвращает `token`, его нужно хранить в защищённом хранилище (expo-secure-store) и слать в заголовке `Authorization: Bearer <токен>`. '
            ."Выход на устройстве — `DELETE /api/v1/auth/token`; «Выйти везде» и смена пароля закрывают и токены других устройств.\n\n"
            .'**Версия приложения.** Каждый запрос приложения шлёт заголовок `X-App-Version: 1.2.0`. Если версия ниже минимальной, '
            .'сервер отвечает `426 {"detail": "app_update_required"}` — приложение показывает экран обновления. '
            ."Текущие версии и ссылки на магазины — `GET /api/v1/app/version`.\n\n"
            .'**Push-уведомления (Expo).** После входа приложение регистрирует Expo push-токен: `POST /api/v1/devices`. '
            .'В данных push приходят `notification_id`, `project_id`, `link` и `target` — экран для перехода (`{"screen": "project", "id": 5, "tab": "tasks"}`). '
            .'То же поле `target` есть у записей `GET /notifications`.';
        $spec['servers'] = [['url' => '/', 'description' => 'Этот сервер']];

        foreach (self::additions() + self::mobile() as $path => $operations) {
            foreach ($operations as $method => $operation) {
                $spec['paths'][$path][$method] = $operation;
            }
        }
        self::amendSiteTasks($spec);
        ksort($spec['paths']);

        return $spec;
    }

    /** Ответы-ошибки в формате прежней схемы: [статус => [код => пояснение]]. */
    private static function errors(array $byStatus): array
    {
        $titles = [
            400 => 'Неверный запрос', 401 => 'Нет входа или вход истёк', 403 => 'Нет права на действие', 404 => 'Не найдено или принадлежит другой организации',
            409 => 'Действие невозможно в текущем состоянии', 422 => 'Ошибка в данных запроса', 429 => 'Слишком много попыток',
        ];
        $out = [];
        foreach ($byStatus as $status => $codes) {
            $examples = [];
            foreach ($codes as $code => $text) {
                $examples[$code] = ['summary' => $code, 'description' => $text, 'value' => ['detail' => $code]];
            }
            $out[(string) $status] = [
                'description' => $titles[$status] ?? 'Ошибка',
                'content' => ['application/json' => ['schema' => ['$ref' => '#/components/schemas/ErrorOut'], 'examples' => $examples]],
            ];
        }

        return $out;
    }

    private static function ok(array $example, string $description = 'Успешный ответ', string $status = '200'): array
    {
        return [$status => ['description' => $description, 'content' => ['application/json' => ['example' => $example]]]];
    }

    private static function json(array $schema, array $example): array
    {
        return ['required' => true, 'content' => ['application/json' => ['schema' => $schema, 'example' => $example]]];
    }

    private static function id(string $name, string $title): array
    {
        return ['name' => $name, 'in' => 'path', 'required' => true, 'schema' => ['type' => 'integer', 'title' => $title]];
    }

    private static function op(string $tag, string $summary, string $description, string $access, array $extra): array
    {
        return array_merge([
            'tags' => [$tag],
            'summary' => $summary,
            'description' => $description."\n\n".$access,
            'security' => [['cookieAuth' => []]],
        ], $extra);
    }

    /** Пример задачи объекта в кабинете (с полями хода работ). */
    private static function taskExample(array $override = []): array
    {
        return array_merge([
            'id' => 5, 'kind' => 'task', 'side' => 'contractor', 'source' => 'staff', 'title' => 'Залить фундамент', 'note' => '',
            'author' => 'Анна Владелец', 'due_date' => '2026-11-25', 'done' => false, 'done_at' => null, 'overdue' => false,
            'status' => 'in_progress', 'priority' => 'normal', 'assignee_id' => 2, 'assignee_name' => 'Пётр Подрядчик',
            'start_date' => null, 'reason' => '', 'requires_review' => false, 'stage_id' => null,
            'created_by' => 1, 'created_by_name' => 'Анна Владелец', 'extension' => null,
            'can_decide' => true, 'can_edit' => true, 'needs_extension' => false,
        ], $override);
    }

    /** Адреса, которых не было в прежней версии. */
    private static function additions(): array
    {
        $anyRole = '**Нужен вход.** Подходит любая роль; объект должен быть доступен человеку.';
        $notFoundTask = [404 => ['task_not_found' => 'Задача не найдена или объект недоступен.']];
        $member = ['id' => 2, 'name' => 'Пётр Подрядчик', 'role' => 'contractor', 'role_name' => 'Подрядчик', 'via' => 'member'];

        return [
            '/projects/{id}/members' => [
                'get' => self::op('projects', 'Участники объекта', 'Кто видит объект. `via`: `owner` (владелец видит все объекты), `manager` (руководитель проекта), `foreman` (прораб), `member` (добавлен участником).', $anyRole, [
                    'operationId' => 'project_members',
                    'parameters' => [self::id('id', 'Project Id')],
                    'responses' => self::ok([['id' => 1, 'name' => 'Анна Владелец', 'role' => 'owner', 'role_name' => 'Владелец', 'via' => 'owner'], $member])
                        + self::errors([401 => ['not_authenticated' => 'Войдите в систему заново.'], 404 => ['project_not_found' => 'Объект не найден или недоступен.']]),
                ]),
                'put' => self::op('projects', 'Задать участников объекта', 'Список участников целиком: кого нет в списке, у того объект пропадает. Владелец, руководитель проекта и прораб объекта видят его всегда.', '**Нужен вход и право `projects.write`** (стандартно: владелец, руководитель проекта).', [
                    'operationId' => 'set_project_members',
                    'parameters' => [self::id('id', 'Project Id')],
                    'requestBody' => self::json(['type' => 'object', 'required' => ['user_ids'], 'properties' => ['user_ids' => ['type' => 'array', 'items' => ['type' => 'integer'], 'maxItems' => 200]]], ['user_ids' => [2, 3]]),
                    'responses' => self::ok([$member]) + self::errors([403 => ['forbidden' => 'У вашей роли нет прав на это действие.'], 404 => ['project_not_found' => 'Объект не найден.', 'assignee_not_found' => 'Такого сотрудника нет в компании.']]),
                ]),
            ],
            '/auth/reset-code' => [
                'post' => [
                    'tags' => ['auth'], 'summary' => 'Новый пароль по коду из письма', 'operationId' => 'reset_password_code', 'security' => [],
                    'description' => 'Код из 6 цифр приходит в письме после `POST /auth/forgot` (вместе со ссылкой). Действует 1 час, 5 попыток. '
                        .'Восстановить пароль сам может любой сотрудник. После сброса сразу выполняется вход (cookie сессии), прежние входы закрываются.',
                    'requestBody' => self::json(['type' => 'object', 'required' => ['email', 'code', 'password'], 'properties' => ['email' => ['type' => 'string', 'format' => 'email'], 'code' => ['type' => 'string', 'minLength' => 6, 'maxLength' => 6], 'password' => ['type' => 'string', 'minLength' => 8]]], ['email' => 'foreman@stroyka.test', 'code' => '482913', 'password' => 'новый-пароль-123']),
                    'responses' => ['204' => ['description' => 'Пароль изменён, вход выполнен']] + self::errors([400 => ['bad_reset_code' => 'Код неверный, устарел или уже использован.'], 422 => ['weak_password' => 'Слишком простой пароль.']]),
                ],
            ],
            '/site-tasks/{id}' => [
                'get' => self::op('site-tasks', 'Карточка задачи с историей', 'Задача со всеми полями и историей: создание, смены статуса с комментариями, запросы на продление и решения по ним, комментарии.', $anyRole, [
                    'operationId' => 'site_task_card',
                    'parameters' => [self::id('id', 'Task Id')],
                    'responses' => self::ok(self::taskExample(['events' => [
                        ['id' => 1, 'kind' => 'created', 'text' => 'Задача поставлена, срок 25.11.2026', 'author' => 'Анна Владелец', 'created_at' => '2026-11-20T09:00:00'],
                        ['id' => 2, 'kind' => 'comment', 'text' => 'Бетон привезут в среду', 'author' => 'Пётр Подрядчик', 'created_at' => '2026-11-20T10:15:00'],
                    ]])) + self::errors($notFoundTask),
                ]),
            ],
            '/site-tasks/{id}/comments' => [
                'post' => self::op('site-tasks', 'Комментарий в задаче', 'Пишет любой, кому доступен объект. Уведомление получают исполнитель и поставивший задачу (кроме автора комментария). Ответ — карточка задачи с историей.', $anyRole, [
                    'operationId' => 'site_task_comment',
                    'parameters' => [self::id('id', 'Task Id')],
                    'requestBody' => self::json(['type' => 'object', 'required' => ['text'], 'properties' => ['text' => ['type' => 'string', 'minLength' => 1, 'maxLength' => 1000]]], ['text' => 'Бетон привезут в среду']),
                    'responses' => self::ok(self::taskExample(['events' => []]), 'Комментарий добавлен', '201') + self::errors($notFoundTask),
                ]),
            ],
            '/site-tasks/{id}/extension' => [
                'post' => self::op('site-tasks', 'Попросить продление срока', 'Только исполнитель задачи. Новая дата позже текущего срока и не раньше сегодня, комментарий обязателен. Срок меняется, когда ЛПР согласует запрос. По просроченной задаче исполнитель не может менять статус, пока продление не согласовано.', $anyRole, [
                    'operationId' => 'site_task_request_extension',
                    'parameters' => [self::id('id', 'Task Id')],
                    'requestBody' => self::json(['type' => 'object', 'required' => ['due_date', 'comment'], 'properties' => ['due_date' => ['type' => 'string', 'format' => 'date'], 'comment' => ['type' => 'string', 'minLength' => 1, 'maxLength' => 500]]], ['due_date' => '2026-11-28', 'comment' => 'Поставщик бетона сдвинул отгрузку на 3 дня']),
                    'responses' => self::ok(self::taskExample(['can_decide' => false, 'can_edit' => false, 'extension' => ['due_date' => '2026-11-28', 'reason' => 'Поставщик бетона сдвинул отгрузку на 3 дня', 'requested_by' => 'Пётр Подрядчик', 'requested_at' => '2026-11-20T10:20:00']]))
                        + self::errors([403 => ['not_your_task' => 'Просить продление может только исполнитель.'], 409 => ['task_closed' => 'Задача уже выполнена.'], 422 => ['extension_date_invalid' => 'Новый срок должен быть позже текущего.']] + $notFoundTask),
                ]),
            ],
            '/site-tasks/{id}/extension/decide' => [
                'post' => self::op('site-tasks', 'Согласовать или отклонить продление', 'Решает ЛПР по задаче: поставивший её или руководство объекта (право `tasks.review`). При согласовании новый срок вступает в силу. Отказ — только с комментарием.', $anyRole, [
                    'operationId' => 'site_task_decide_extension',
                    'parameters' => [self::id('id', 'Task Id')],
                    'requestBody' => self::json(['type' => 'object', 'required' => ['decision'], 'properties' => ['decision' => ['type' => 'string', 'enum' => ['approved', 'rejected']], 'comment' => ['type' => 'string', 'maxLength' => 500]]], ['decision' => 'approved', 'comment' => 'Согласовано']),
                    'responses' => self::ok(self::taskExample(['due_date' => '2026-11-28']))
                        + self::errors([403 => ['not_decider' => 'Это решает тот, кто поставил задачу, или руководитель объекта.'], 409 => ['no_extension_request' => 'Запроса на продление нет.'], 422 => ['comment_required' => 'Для отказа нужен комментарий.']] + $notFoundTask),
                ]),
            ],
            '/team/permissions' => [
                'get' => self::op('team', 'Права ролей компании', 'Каталог настраиваемых прав по группам, текущие права каждой роли (`matrix`) и стандартные (`defaults`). Владелец в списке ролей не участвует: у него всегда все права.', '**Нужен вход и право `team.manage`** (владелец).', [
                    'operationId' => 'role_permissions',
                    'responses' => self::ok([
                        'roles' => [['key' => 'foreman', 'name' => 'Прораб', 'people' => 1]],
                        'groups' => [['title' => 'Разделы меню', 'caps' => [['key' => 'crm.read', 'label' => 'Сделки (просмотр)'], ['key' => 'money.read', 'label' => 'Платежи и траты']]]],
                        'matrix' => ['foreman' => ['crm.read' => false, 'money.read' => true]],
                        'defaults' => ['foreman' => ['crm.read' => true, 'money.read' => false]],
                        'counts' => ['owner' => 1, 'foreman' => 1],
                    ]) + self::errors([403 => ['forbidden' => 'Настраивать права может только владелец.']]),
                ]),
                'put' => self::op('team', 'Сохранить права ролей', 'Присылаются нужные значения `роль → право → true/false`; не присланные остаются как есть. В базе хранятся только отличия от стандарта, поэтому прислать стандартные значения — значит вернуть права по умолчанию. Закреплённые права и права владельца не меняются.', '**Нужен вход и право `team.manage`** (владелец).', [
                    'operationId' => 'save_role_permissions',
                    'requestBody' => self::json(['type' => 'object', 'required' => ['matrix'], 'properties' => ['matrix' => ['type' => 'object', 'additionalProperties' => ['type' => 'object', 'additionalProperties' => ['type' => 'boolean']]]]], ['matrix' => ['foreman' => ['crm.read' => false, 'money.read' => true]]]),
                    'responses' => self::ok(['roles' => [], 'groups' => [], 'matrix' => ['foreman' => ['crm.read' => false, 'money.read' => true]], 'defaults' => [], 'counts' => []])
                        + self::errors([403 => ['forbidden' => 'Настраивать права может только владелец.']]),
                ]),
            ],
        ];
    }

    /** Адреса только мобильного приложения: вход по токену, версия, устройства для push. */
    private static function mobile(): array
    {
        $bearer = [['bearerAuth' => []]];
        $device = ['device_name' => ['type' => 'string', 'minLength' => 1, 'maxLength' => 100, 'description' => 'Название устройства, видно в списке входов (например, «iPhone 15 Анны»).']];
        $user = ['id' => 1, 'email' => 'anna@stroyka.test', 'name' => 'Анна Владелец', 'role' => 'owner', 'organization_id' => 1, 'plan' => 'start', 'can' => ['projects.write', 'sitetasks.read', 'reports.write']];
        $tokenOut = ['token' => '1|Hq3Zp…', 'user' => $user];
        $tooMany = [429 => ['too_many_attempts' => 'Слишком много попыток, подождите.']];
        $unauth = [401 => ['not_authenticated' => 'Токен неверный или отозван — войдите заново.']];
        $pushToken = ['type' => 'string', 'pattern' => '^Expo(nent)?PushToken\\[.+\\]$', 'description' => 'Токен из `Notifications.getExpoPushTokenAsync()`.'];

        return [
            '/api/v1/app/version' => [
                'get' => [
                    'tags' => ['mobile'], 'summary' => 'Версии приложения', 'operationId' => 'mobile_app_version', 'security' => [],
                    'description' => "Без входа. Минимальная и последняя версии приложения и ссылки на магазины. С заголовком `X-App-Version` в ответе есть `update_required` и `update_available`.\n\nЭтот адрес отвечает даже устаревшему приложению (без 426).",
                    'parameters' => [['name' => 'X-App-Version', 'in' => 'header', 'required' => false, 'schema' => ['type' => 'string', 'example' => '1.0.0']]],
                    'responses' => self::ok(['api_version' => 'v1', 'min_version' => '1.0.0', 'latest_version' => '1.2.0', 'update_required' => false, 'update_available' => true, 'store' => ['ios' => 'https://apps.apple.com/…', 'android' => 'https://play.google.com/…']]),
                ],
            ],
            '/api/v1/auth/token' => [
                'post' => [
                    'tags' => ['mobile'], 'summary' => 'Вход в приложение (токен)', 'operationId' => 'mobile_login', 'security' => [],
                    'description' => 'Выдаёт токен для устройства. Лимит: 5 неудачных попыток на email и 120 на IP-адрес за 15 минут (у операторов связи много людей за одним адресом).',
                    'requestBody' => self::json(['type' => 'object', 'required' => ['email', 'password', 'device_name'], 'properties' => ['email' => ['type' => 'string', 'format' => 'email'], 'password' => ['type' => 'string']] + $device], ['email' => 'anna@stroyka.test', 'password' => 'demo12345', 'device_name' => 'iPhone 15']),
                    'responses' => self::ok($tokenOut) + self::errors([401 => ['bad_credentials' => 'Неверный email или пароль.']] + $tooMany),
                ],
                'delete' => [
                    'tags' => ['mobile'], 'summary' => 'Выход на этом устройстве', 'operationId' => 'mobile_logout', 'security' => $bearer,
                    'description' => 'Отзывает текущий токен. Если передан `push_token`, устройство больше не получает push.',
                    'requestBody' => ['required' => false, 'content' => ['application/json' => ['schema' => ['type' => 'object', 'properties' => ['push_token' => ['type' => 'string']]], 'example' => ['push_token' => 'ExponentPushToken[xxxxxxxx]']]]],
                    'responses' => ['204' => ['description' => 'Вышли']] + self::errors($unauth),
                ],
            ],
            '/api/v1/auth/register' => [
                'post' => [
                    'tags' => ['mobile'], 'summary' => 'Регистрация компании из приложения', 'operationId' => 'mobile_register', 'security' => [],
                    'description' => 'Поля те же, что у `POST /auth/register`, плюс `device_name`. Вместо cookie возвращает токен.',
                    'requestBody' => self::json(['type' => 'object', 'required' => ['org_name', 'name', 'email', 'password', 'device_name'], 'properties' => ['org_name' => ['type' => 'string'], 'name' => ['type' => 'string'], 'email' => ['type' => 'string', 'format' => 'email'], 'password' => ['type' => 'string', 'minLength' => 8]] + $device], ['org_name' => 'СтройДом', 'name' => 'Анна', 'email' => 'anna@example.com', 'password' => 'надёжный-пароль', 'device_name' => 'iPhone 15']),
                    'responses' => self::ok($tokenOut, 'Компания создана', '201') + self::errors([409 => ['email_taken' => 'Этот email уже зарегистрирован.'], 422 => ['weak_password' => 'Слишком простой пароль.']] + $tooMany),
                ],
            ],
            '/api/v1/auth/reset-code' => [
                'post' => [
                    'tags' => ['mobile'], 'summary' => 'Новый пароль по коду из письма', 'operationId' => 'mobile_reset_code', 'security' => [],
                    'description' => 'Сначала `POST /api/v1/auth/forgot` с email: на почту придёт код из 6 цифр (действует 1 час). '
                        .'Любой сотрудник восстанавливает пароль сам. После 5 неверных попыток код перестаёт действовать — нужно запросить новый. '
                        .'Все прежние входы закрываются, это устройство получает новый токен.',
                    'requestBody' => self::json(['type' => 'object', 'required' => ['email', 'code', 'password', 'device_name'], 'properties' => ['email' => ['type' => 'string', 'format' => 'email'], 'code' => ['type' => 'string', 'minLength' => 6, 'maxLength' => 6], 'password' => ['type' => 'string', 'minLength' => 8]] + $device], ['email' => 'foreman@stroyka.test', 'code' => '482913', 'password' => 'новый-пароль-123', 'device_name' => 'iPhone 15']),
                    'responses' => self::ok($tokenOut) + self::errors([400 => ['bad_reset_code' => 'Код неверный, устарел или уже использован.'], 422 => ['weak_password' => 'Слишком простой пароль.']] + $tooMany),
                ],
            ],
            '/api/v1/auth/reset' => [
                'post' => [
                    'tags' => ['mobile'], 'summary' => 'Новый пароль по ссылке из письма', 'operationId' => 'mobile_reset', 'security' => [],
                    'description' => 'Поля те же, что у `POST /auth/reset`, плюс `device_name`. Все прежние входы закрываются, это устройство получает новый токен.',
                    'requestBody' => self::json(['type' => 'object', 'required' => ['token', 'password', 'device_name'], 'properties' => ['token' => ['type' => 'string'], 'password' => ['type' => 'string', 'minLength' => 8]] + $device], ['token' => 'ссылка-из-письма', 'password' => 'новый-пароль-123', 'device_name' => 'iPhone 15']),
                    'responses' => self::ok($tokenOut) + self::errors([400 => ['bad_reset_token' => 'Ссылка недействительна или устарела.'], 422 => ['weak_password' => 'Слишком простой пароль.']] + $tooMany),
                ],
            ],
            '/api/v1/devices' => [
                'post' => [
                    'tags' => ['mobile'], 'summary' => 'Подключить push на устройстве', 'operationId' => 'mobile_register_device', 'security' => $bearer,
                    'description' => 'Вызывайте после входа и при каждом запуске (токен Expo может смениться). Один push-токен принадлежит одному пользователю: при входе другого человека на том же телефоне токен переходит к нему. Ответ 201 — новое устройство, 200 — обновлено.',
                    'requestBody' => self::json(['type' => 'object', 'required' => ['token', 'platform'], 'properties' => ['token' => $pushToken, 'platform' => ['type' => 'string', 'enum' => ['ios', 'android']], 'app_version' => ['type' => 'string', 'maxLength' => 20]]], ['token' => 'ExponentPushToken[xxxxxxxx]', 'platform' => 'ios', 'app_version' => '1.0.0']),
                    'responses' => self::ok(['id' => 7, 'platform' => 'ios']) + self::errors($unauth),
                ],
                'delete' => [
                    'tags' => ['mobile'], 'summary' => 'Отключить push на устройстве', 'operationId' => 'mobile_forget_device', 'security' => $bearer,
                    'description' => 'Например, когда пользователь выключил уведомления в настройках приложения.',
                    'requestBody' => self::json(['type' => 'object', 'required' => ['token'], 'properties' => ['token' => $pushToken]], ['token' => 'ExponentPushToken[xxxxxxxx]']),
                    'responses' => ['204' => ['description' => 'Отключено']] + self::errors($unauth),
                ],
            ],
        ];
    }

    /** Новые правила хода задач в описаниях прежних операций. */
    private static function amendSiteTasks(array &$spec): void
    {
        $rules = "\n\n**Ход задачи после доработки:** исполнитель, не являющийся ЛПР, вместо «выполнено» отправляет задачу на проверку (`in_review`). "
            .'ЛПР (поставивший задачу или руководство объекта) может вернуть даже выполненную задачу на доработку (`rejected`, нужна причина). '
            .'По просроченной задаче исполнитель получает `409 extension_required`, пока продление не согласовано.';
        foreach (['/site-tasks/{task_id}/status' => 'post', '/site-tasks/{task_id}' => 'patch'] as $path => $method) {
            if (isset($spec['paths'][$path][$method])) {
                $spec['paths'][$path][$method]['description'] .= $rules;
            }
        }
        if (isset($spec['paths']['/site-tasks/{task_id}/status']['post']['responses']['409']['content']['application/json']['examples'])) {
            $spec['paths']['/site-tasks/{task_id}/status']['post']['responses']['409']['content']['application/json']['examples']['extension_required'] = [
                'summary' => 'extension_required', 'description' => 'Срок прошёл: сначала согласуйте продление.', 'value' => ['detail' => 'extension_required'],
            ];
        }
        if (isset($spec['paths']['/projects/{project_id}/site-tasks']['post'])) {
            $spec['paths']['/projects/{project_id}/site-tasks']['post']['description'] .= "\n\nСтавить задачи может любой участник объекта (право `sitetasks.create`). Исполнитель — только участник объекта, иначе `422 assignee_not_member`.";
        }
    }
}
