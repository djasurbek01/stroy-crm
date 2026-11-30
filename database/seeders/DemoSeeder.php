<?php

namespace Database\Seeders;

use App\Models\BudgetLine;
use App\Models\ChatMessage;
use App\Models\Deal;
use App\Models\DealEvent;
use App\Models\Estimate;
use App\Models\EstimateItem;
use App\Models\Goal;
use App\Models\Material;
use App\Models\MaterialRequest;
use App\Models\Organization;
use App\Models\PaymentPlanItem;
use App\Models\Project;
use App\Models\SiteTask;
use App\Models\SiteTaskEvent;
use App\Models\Stage;
use App\Models\StockMovement;
use App\Models\TimeEntry;
use App\Models\User;
use App\Models\Worker;
use App\Models\WorkStage;
use App\Support\Activity;
use App\Support\Audit;
use App\Support\CrmEngine;
use App\Support\DemoData;
use App\Support\ProjectAccess;
use Illuminate\Database\Seeder;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Hash;
use Illuminate\Support\Str;

/**
 * Тестовая компания «СтройДемо»: сотрудники всех ролей, два объекта, сделки, документы, график работ,
 * задачи (в том числе на проверке и с запросом продления), склад, смета, финансы, табель и чат.
 *
 * Запуск: php artisan db:seed --force (повторный запуск ничего не дублирует).
 * Пароль всех тестовых пользователей: DEMO_PASSWORD из .env или demo12345.
 */
class DemoSeeder extends Seeder
{
    public const OWNER_EMAIL = 'demo@stroyka.test';

    /** [почта, имя, роль] */
    public const PEOPLE = [
        ['demo@stroyka.test', 'Анна Ковалёва', 'owner'],
        ['manager@stroyka.test', 'Максим Орлов', 'manager'],
        ['pm@stroyka.test', 'Ирина Соколова', 'pm'],
        ['foreman@stroyka.test', 'Олег Петров', 'foreman'],
        ['buyer@stroyka.test', 'Дмитрий Волков', 'buyer'],
        ['accountant@stroyka.test', 'Елена Морозова', 'accountant'],
        ['storekeeper@stroyka.test', 'Сергей Лебедев', 'storekeeper'],
        ['director@stroyka.test', 'Виктор Белов', 'director'],
        ['contractor@stroyka.test', 'Пётр Сидоров', 'contractor'],
    ];

    /** @var array<string, User> */
    private array $u = [];

    public function run(): void
    {
        if (User::where('email', self::OWNER_EMAIL)->exists()) {
            $this->command?->warn('Тестовая компания уже есть ('.self::OWNER_EMAIL.'): ничего не добавлено.');

            return;
        }
        $password = Hash::make((string) env('DEMO_PASSWORD', 'demo12345'));

        Audit::paused(fn () => DB::transaction(function () use ($password) {
            $org = Organization::create([
                'name' => 'ООО «СтройДемо»', 'plan' => 'business', 'phone' => '+7 (343) 000-00-00', 'email' => 'info@stroyka.test',
                'details' => "ИНН 6600000000, КПП 660001001\nг. Екатеринбург, ул. Строителей, 1",
            ]);
            foreach (self::PEOPLE as [$email, $name, $role]) {
                $this->u[$role] = User::create(['organization_id' => $org->id, 'email' => $email, 'password_hash' => $password, 'name' => $name, 'role' => $role]);
            }
            CrmEngine::ensureDefault($org->id);

            $lenina = DemoData::create($this->u['owner']);
            $lenina->fill(['manager_id' => $this->u['pm']->id, 'foreman_id' => $this->u['foreman']->id, 'contract_value' => 2490000])->save();
            ProjectAccess::addMembers($lenina, [$this->u['contractor']->id, $this->u['buyer']->id, $this->u['accountant']->id, $this->u['storekeeper']->id]);

            $cottage = Project::create([
                'organization_id' => $org->id, 'name' => 'Коттедж в Сосновке', 'address' => 'Екатеринбург, пос. Сосновка, ул. Лесная, 7',
                'status' => 'in_progress', 'start_date' => today()->subDays(60), 'end_date' => today()->addDays(120),
                'contract_value' => 6500000, 'manager_id' => $this->u['pm']->id, 'foreman_id' => $this->u['foreman']->id,
                'customer_token' => Str::random(24),
            ]);
            ProjectAccess::addMembers($cottage, [$this->u['director']->id, $this->u['buyer']->id, $this->u['accountant']->id, $this->u['storekeeper']->id, $this->u['manager']->id]);

            $this->stages($lenina, [100, 40, 0, 0, 0, 0]);
            $this->stages($cottage, [100, 100, 60, 0, 0, 0]);
            $this->tasks($lenina, $cottage);
            $this->deals($org->id, $cottage);
            $this->warehouse($org->id, $lenina, $cottage);
            $this->money($org->id, $cottage);
            $this->timesheet($org->id, $cottage);
            $this->chat($cottage);
        }));

        $this->command?->info('Тестовая компания создана. Вход: '.self::OWNER_EMAIL.' / '.env('DEMO_PASSWORD', 'demo12345').' (у всех тестовых пользователей тот же пароль).');
    }

    /** Типовой график дома с готовностью этапов. */
    private function stages(Project $project, array $percents): void
    {
        $day = $project->start_date->copy();
        $previous = null;
        $template = [['Фундамент', 21], ['Стены и перекрытия', 35], ['Кровля', 14], ['Окна и двери', 7], ['Инженерные сети', 21], ['Отделка', 28]];
        foreach ($template as $position => [$name, $length]) {
            $end = $day->copy()->addDays($length - 1);
            $previous = WorkStage::create([
                'organization_id' => $project->organization_id, 'project_id' => $project->id, 'name' => $name, 'position' => $position,
                'start_date' => $day->toDateString(), 'end_date' => $end->toDateString(), 'depends_on_id' => $previous?->id,
                'percent' => $percents[$position], 'responsible_id' => $this->u['foreman']->id,
                'accepted_at' => $percents[$position] === 100 ? $end->copy()->addDay() : null,
            ]);
            $day = $end->copy()->addDay();
        }
        Activity::log($project->organization_id, $project->id, 'stage', 'Составлен график работ', $this->u['pm']->name);
    }

    private function task(Project $project, User $by, ?User $to, string $title, string $status, int $dueInDays, array $extra = []): SiteTask
    {
        $task = SiteTask::create(array_merge([
            'organization_id' => $project->organization_id, 'project_id' => $project->id, 'title' => $title, 'author' => $by->name,
            'created_by' => $by->id, 'assignee_id' => $to?->id, 'status' => $status, 'due_date' => today()->addDays($dueInDays),
            'done_at' => $status === 'done' ? now()->subDay() : null,
        ], $extra));
        SiteTaskEvent::create(['organization_id' => $project->organization_id, 'task_id' => $task->id, 'user_id' => $by->id, 'author' => $by->name,
            'kind' => 'created', 'text' => 'Задача поставлена, срок '.$task->due_date->format('d.m.Y')]);

        return $task;
    }

    /** Задачи с разным ходом: на проверке, просроченная с запросом продления, ждёт материалов, выполненная. */
    private function tasks(Project $lenina, Project $cottage): void
    {
        $owner = $this->u['owner'];
        $this->task($lenina, $owner, $this->u['contractor'], 'Залить армопояс', 'in_review', 2, ['priority' => 'high']);
        $late = $this->task($lenina, $owner, $this->u['contractor'], 'Вывезти строительный мусор', 'new', -3, [
            'extension_due' => today()->addDays(4), 'extension_reason' => 'Мусоровоз освободится только в пятницу',
            'extension_by' => $this->u['contractor']->id, 'extension_at' => now()->subHours(5),
        ]);
        SiteTaskEvent::create(['organization_id' => $lenina->organization_id, 'task_id' => $late->id, 'user_id' => $this->u['contractor']->id,
            'author' => $this->u['contractor']->name, 'kind' => 'extension', 'text' => 'Просит продлить срок. Комментарий: Мусоровоз освободится только в пятницу']);
        $this->task($lenina, $this->u['pm'], $this->u['buyer'], 'Закупить утеплитель 100 мм', 'waiting_materials', 5, ['reason' => 'Поставщик ждёт оплату счёта']);
        $this->task($lenina, $owner, $this->u['foreman'], 'Проверить отметки фундамента', 'done', -6);
        $this->task($cottage, $this->u['director'], $this->u['pm'], 'Согласовать проект кровли с заказчиком', 'in_progress', 4);
        $this->task($cottage, $this->u['pm'], $this->u['foreman'], 'Устранить трещину в стяжке 2 этажа', 'new', 2, ['kind' => 'order', 'priority' => 'critical']);
        $this->task($cottage, $this->u['pm'], null, 'Выбрать цвет фасадной штукатурки', 'new', 10, ['side' => 'customer']);
        Activity::log($cottage->organization_id, $cottage->id, 'task', 'Предписание: Устранить трещину в стяжке 2 этажа', $this->u['pm']->name);
    }

    /** Ещё сделки: заявка с сайта и успешная сделка этого месяца (видно выполнение плана продаж). */
    private function deals(int $org, Project $cottage): void
    {
        $pipeline = CrmEngine::firstPipeline($org);
        $stages = Stage::where('pipeline_id', $pipeline->id)->get()->keyBy('name');
        $client = DemoData::counterparty($org, 'Семья Захаровых', 'customer', '', '+7 900 111-22-33');
        $won = Deal::create([
            'organization_id' => $org, 'pipeline_id' => $pipeline->id, 'stage_id' => $stages['Оплачено']->id, 'title' => 'Коттедж в Сосновке',
            'counterparty_id' => $client->id, 'amount' => 6500000, 'responsible_id' => $this->u['manager']->id,
            'address' => $cottage->address, 'project_id' => $cottage->id, 'closed_at' => now()->subDays(3),
        ]);
        DealEvent::create(['organization_id' => $org, 'deal_id' => $won->id, 'user_id' => $this->u['manager']->id, 'kind' => 'moved',
            'text' => 'Этап: «Сдача» → «Оплачено»', 'to_stage_id' => $stages['Оплачено']->id]);
        $lead = DemoData::counterparty($org, 'Наталья', 'customer', '', '+7 912 345-67-89');
        $new = Deal::create([
            'organization_id' => $org, 'pipeline_id' => $pipeline->id, 'stage_id' => $stages['Заявка']->id, 'title' => 'Заявка: Наталья',
            'counterparty_id' => $lead->id, 'unsorted' => true, 'source' => 'site',
        ]);
        DealEvent::create(['organization_id' => $org, 'deal_id' => $new->id, 'kind' => 'created', 'text' => 'Заявка получена (Сайт · +7 912 345-67-89)']);
        DealEvent::create(['organization_id' => $org, 'deal_id' => $new->id, 'kind' => 'note', 'text' => 'Хотим баню 6×6 из бруса, участок в Арамиле']);
        Goal::create(['organization_id' => $org, 'month' => now()->format('Y-m'), 'amount' => 10000000]);
    }

    private function warehouse(int $org, Project $lenina, Project $cottage): void
    {
        $by = $this->u['storekeeper']->name;
        $items = [
            ['Цемент М500', 'мешок', 20, 120, 450, [[$cottage, 60], [$lenina, 50]]],
            ['Арматура А500', 'т', 1, 5, 62000, [[$cottage, 3]]],
            ['Кирпич облицовочный', 'шт', 2000, 15000, 14, [[$lenina, 12000]]],
            ['Утеплитель 100 мм', 'м²', 50, 80, 800, [[$cottage, 40]]],
        ];
        $materials = [];
        foreach ($items as [$name, $unit, $min, $in, $price, $outs]) {
            $m = Material::create(['organization_id' => $org, 'name' => $name, 'unit' => $unit, 'min_stock' => $min]);
            StockMovement::create(['organization_id' => $org, 'material_id' => $m->id, 'kind' => 'in', 'quantity' => $in, 'price' => $price,
                'moved_on' => today()->subDays(20), 'doc_number' => 'ТН-'.rand(100, 999), 'created_by' => $by]);
            foreach ($outs as [$project, $qty]) {
                StockMovement::create(['organization_id' => $org, 'material_id' => $m->id, 'kind' => 'out', 'quantity' => $qty, 'price' => $price,
                    'project_id' => $project->id, 'moved_on' => today()->subDays(rand(2, 15)), 'created_by' => $by]);
            }
            $materials[$name] = $m;
        }
        MaterialRequest::create([
            'organization_id' => $org, 'project_id' => $cottage->id, 'material_id' => $materials['Цемент М500']->id, 'item' => 'Цемент М500',
            'quantity' => 30, 'unit' => 'мешок', 'needed_by' => today()->addDays(2), 'reason' => 'Стяжка 2 этажа', 'created_by' => $this->u['foreman']->name,
        ]);

        $estimate = Estimate::create([
            'organization_id' => $org, 'project_id' => $cottage->id, 'title' => 'Основная смета', 'status' => 'approved', 'markup_pct' => 12,
            'created_by' => $this->u['pm']->name, 'approved_by' => $this->u['owner']->name, 'approved_at' => now()->subDays(55),
        ]);
        $rows = [
            ['materials', 'Цемент М500', 150, 'мешок', 450, $materials['Цемент М500']->id],
            ['materials', 'Арматура А500', 4, 'т', 62000, $materials['Арматура А500']->id],
            ['materials', 'Газобетон D500', 180, 'м³', 5200, null],
            ['work', 'Фундаментные работы', 1, 'компл.', 850000, null],
            ['work', 'Кладка стен', 180, 'м³', 3500, null],
            ['equipment', 'Аренда автокрана', 6, 'смена', 18000, null],
            ['transport', 'Доставка материалов', 12, 'рейс', 7000, null],
        ];
        foreach ($rows as $position => [$section, $title, $qty, $unit, $price, $materialId]) {
            EstimateItem::create(['organization_id' => $org, 'estimate_id' => $estimate->id, 'position' => $position, 'section' => $section,
                'title' => $title, 'quantity' => $qty, 'unit' => $unit, 'price' => $price, 'material_id' => $materialId]);
        }
    }

    private function money(int $org, Project $cottage): void
    {
        foreach (['materials' => 2100000, 'labor' => 1900000, 'equipment' => 150000, 'transport' => 120000, 'other' => 200000] as $category => $planned) {
            BudgetLine::create(['organization_id' => $org, 'project_id' => $cottage->id, 'category' => $category, 'planned' => $planned]);
        }
        foreach ([
            ['Аванс 30%', -55, 1950000, 1950000],
            ['Фундамент и стены', -5, 2275000, 1000000],
            ['Кровля и окна', 40, 1300000, 0],
            ['Окончательный расчёт', 120, 975000, 0],
        ] as [$title, $days, $amount, $received]) {
            PaymentPlanItem::create(['organization_id' => $org, 'project_id' => $cottage->id, 'title' => $title, 'due_date' => today()->addDays($days),
                'amount' => $amount, 'received' => $received, 'received_on' => $received ? today()->addDays($days) : null]);
        }
        $lenina = Project::org($org)->where('is_demo', true)->first();
        DemoData::document($this->u['foreman'], $cottage, 'Чек: бензин для генератора', 'receipt', 'signed', null, null, null, null, '', 5400, 'fuel');
        DemoData::document($this->u['foreman'], $cottage, 'Чек: саморезы и крепёж', 'receipt', 'signed', null, null, null, null, '', 3150, 'materials');
        DemoData::document($this->u['buyer'], $lenina, 'Счёт на утеплитель', 'invoice', 'in_review', null, null, 4, $this->u['accountant'], '312', 96000);
    }

    private function timesheet(int $org, Project $cottage): void
    {
        $workers = [];
        foreach ([['Иван Кузнецов', 'Каменщик', 450], ['Алексей Смирнов', 'Бетонщик', 420], ['Рустам Каримов', 'Разнорабочий', 300]] as [$name, $position, $rate]) {
            $workers[] = Worker::create(['organization_id' => $org, 'name' => $name, 'position' => $position, 'hourly_rate' => $rate]);
        }
        for ($i = 1; $i <= 10; $i++) {
            $day = today()->subDays($i);
            if ($day->isSunday()) {
                continue;
            }
            foreach ($workers as $w) {
                TimeEntry::create(['organization_id' => $org, 'worker_id' => $w->id, 'project_id' => $cottage->id, 'work_date' => $day->toDateString(),
                    'hours' => $day->isSaturday() ? 6 : 8, 'rate' => $w->hourly_rate, 'created_by' => $this->u['foreman']->id]);
            }
        }
    }

    private function chat(Project $cottage): void
    {
        foreach ([
            ['customer', null, 'Сергей Захаров', 'Добрый день! Когда начнёте кровлю?', 26],
            ['staff', 'pm', null, 'Здравствуйте! По графику через две недели, сейчас заканчиваем стены второго этажа.', 25],
            ['customer', null, 'Сергей Захаров', 'Хорошо. Пришлите, пожалуйста, фото армирования.', 2],
        ] as [$side, $role, $author, $body, $hoursAgo]) {
            $user = $role ? $this->u[$role] : null;
            ChatMessage::create(['organization_id' => $cottage->organization_id, 'project_id' => $cottage->id, 'side' => $side, 'user_id' => $user?->id,
                'author' => $user?->name ?? $author, 'body' => $body, 'created_at' => now()->subHours($hoursAgo)]);
        }
    }
}
