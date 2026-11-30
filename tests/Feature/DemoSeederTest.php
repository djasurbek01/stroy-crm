<?php

namespace Tests\Feature;

use App\Models\Deal;
use App\Models\Project;
use App\Models\SiteTask;
use App\Models\User;
use Database\Seeders\DemoSeeder;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\Storage;
use Tests\TestCase;

/** Тестовые данные: php artisan db:seed создаёт рабочую компанию «СтройДемо». */
class DemoSeederTest extends TestCase
{
    use RefreshDatabase;

    public function test_seeder_creates_demo_company_once(): void
    {
        Storage::fake('local');
        $this->seed();

        $this->assertSame(count(DemoSeeder::PEOPLE), User::count());
        $this->assertSame(2, Project::count());
        $this->assertGreaterThanOrEqual(6, Deal::count());
        $this->assertGreaterThanOrEqual(7, SiteTask::count());

        // вход тестовым паролем и рабочие разделы
        $this->postJson('/auth/login', ['email' => DemoSeeder::OWNER_EMAIL, 'password' => 'demo12345'])->assertOk()->assertJsonPath('plan', 'business');
        $this->getJson('/home')->assertOk();
        $this->getJson('/portfolio')->assertOk()->assertJsonPath('kpi.projects_total', 2);
        $cottage = Project::where('name', 'Коттедж в Сосновке')->first();
        $this->getJson("/projects/{$cottage->id}/finance")->assertOk();
        $this->getJson('/public/customer/'.$cottage->customer_token)->assertOk();

        // подрядчик видит только свой объект
        $this->postJson('/auth/logout');
        $this->postJson('/auth/login', ['email' => 'contractor@stroyka.test', 'password' => 'demo12345'])->assertOk();
        $this->getJson('/projects')->assertOk()->assertJsonCount(1);

        // повторный запуск ничего не дублирует
        $this->seed();
        $this->assertSame(count(DemoSeeder::PEOPLE), User::count());
        $this->assertSame(2, Project::count());
    }
}
