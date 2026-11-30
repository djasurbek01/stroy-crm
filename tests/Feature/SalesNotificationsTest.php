<?php

namespace Tests\Feature;

use App\Models\Notification;
use App\Models\User;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Tests\TestCase;

/** Продажи: новая заявка с сайта приходит владельцу и менеджеру в колокольчик и push, ссылка ведёт в сделку. */
class SalesNotificationsTest extends TestCase
{
    use RefreshDatabase;

    private string $ownerToken;

    private User $owner;

    private User $manager;

    private User $foreman;

    protected function setUp(): void
    {
        parent::setUp();
        $this->ownerToken = $this->postJson('/api/v1/auth/register', [
            'email' => 'boss@example.com', 'password' => 'secret-pass-123', 'name' => 'Анна Владелец', 'org_name' => 'СтройДом', 'device_name' => 'Телефон',
        ])->assertCreated()->json('token');
        $this->owner = User::where('email', 'boss@example.com')->first();
        foreach ([['sales@example.com', 'Максим Менеджер', 'manager'], ['foreman@example.com', 'Олег Прораб', 'foreman']] as [$email, $name, $role]) {
            $this->as()->postJson('/api/v1/team', ['email' => $email, 'name' => $name, 'password' => 'secret123', 'role' => $role])->assertCreated();
        }
        $this->manager = User::where('email', 'sales@example.com')->first();
        $this->foreman = User::where('email', 'foreman@example.com')->first();
    }

    private function as(): static
    {
        $this->app['auth']->forgetGuards();

        return $this->withToken($this->ownerToken);
    }

    public function test_new_site_lead_notifies_owner_and_manager_with_link_to_the_deal(): void
    {
        $key = $this->as()->getJson('/api/v1/leads/settings')->assertOk()->json('key');
        $this->postJson("/public/leads/$key", ['name' => 'Пётр', 'phone' => '+7 900 111-22-33', 'message' => 'Нужна баня 6×4'])->assertStatus(202);

        $dealId = $this->as()->getJson('/api/v1/deals?unsorted=true')->assertOk()->json('0.id');
        foreach ([$this->owner, $this->manager] as $user) {
            $notification = Notification::where('user_id', $user->id)->sole();
            $this->assertSame('Новая заявка: Пётр. Нужна баня 6×4', $notification->text);
            $this->assertSame("#/deal/$dealId", $notification->link);
        }
        $this->assertSame(0, Notification::where('user_id', $this->foreman->id)->count(), 'прорабу о заявках не пишем');
    }
}
