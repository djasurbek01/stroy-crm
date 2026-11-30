<?php

namespace Tests\Feature;

use Illuminate\Foundation\Testing\RefreshDatabase;
use Tests\TestCase;

/** Табель: часы рабочего на объекте за день можно ставить и исправлять. */
class TimesheetTest extends TestCase
{
    use RefreshDatabase;

    private string $token;

    private int $workerId;

    private int $projectId;

    protected function setUp(): void
    {
        parent::setUp();
        $this->token = $this->postJson('/api/v1/auth/register', [
            'email' => 'boss@example.com', 'password' => 'secret-pass-123', 'name' => 'Владелец', 'org_name' => 'СтройДом', 'device_name' => 'Телефон',
        ])->assertCreated()->json('token');
        $this->workerId = $this->api()->postJson('/api/v1/workers', ['name' => 'Иван Кузнецов', 'position' => 'Каменщик', 'hourly_rate' => 500])->assertCreated()->json('id');
        $this->projectId = $this->api()->postJson('/api/v1/projects', ['name' => 'Дом на Лесной'])->assertCreated()->json('id');
    }

    private function api(): static
    {
        $this->app['auth']->forgetGuards();

        return $this->withToken($this->token);
    }

    /** @return array<int, array{hours: float, work_date: string}> */
    private function today(): array
    {
        $day = today()->toDateString();

        return $this->api()->getJson("/api/v1/timesheet?project_id={$this->projectId}&date_from=$day&date_to=$day")->assertOk()->json();
    }

    /** @return array{hours?: float} */
    private function last(): array
    {
        return $this->today()[0] ?? [];
    }

    private function setHours(float $hours): void
    {
        $this->api()->putJson('/api/v1/timesheet', [
            'worker_id' => $this->workerId, 'project_id' => $this->projectId, 'work_date' => today()->toDateString(), 'hours' => $hours,
        ])->assertOk();
        $this->assertEquals($hours, $this->last()['hours'] ?? 0);
    }

    public function test_hours_for_the_same_day_can_be_corrected(): void
    {
        $this->setHours(8);
        $this->setHours(9);

        $entries = $this->today();
        $this->assertCount(1, $entries);
        $this->assertSame(9, (int) $entries[0]['hours']);
        $this->assertSame(today()->toDateString(), $entries[0]['work_date']);

        $this->setHours(0);
        $this->assertSame([], $this->today());
    }

    public function test_more_than_24_hours_a_day_and_future_days_are_rejected(): void
    {
        $other = $this->api()->postJson('/api/v1/projects', ['name' => 'Баня'])->assertCreated()->json('id');
        $this->setHours(16);
        $this->api()->putJson('/api/v1/timesheet', ['worker_id' => $this->workerId, 'project_id' => $other, 'work_date' => today()->toDateString(), 'hours' => 9])
            ->assertStatus(422)->assertExactJson(['detail' => 'day_over_24']);
        $this->api()->putJson('/api/v1/timesheet', ['worker_id' => $this->workerId, 'project_id' => $this->projectId, 'work_date' => today()->addDay()->toDateString(), 'hours' => 8])
            ->assertStatus(422)->assertExactJson(['detail' => 'future_date']);
    }
}
