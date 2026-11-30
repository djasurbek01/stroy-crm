<?php

namespace Tests\Feature;

use App\Models\Notification;
use App\Models\User;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Http\UploadedFile;
use Tests\TestCase;

/** Проектная документация и чат: сотрудник узнаёт, что дошла его виза, и что пишет или решает заказчик. */
class ProjectDocsAndChatTest extends TestCase
{
    use RefreshDatabase;

    private string $ownerToken;

    private string $foremanToken;

    private User $foreman;

    private int $projectId;

    private string $customerToken;

    protected function setUp(): void
    {
        parent::setUp();
        $this->ownerToken = $this->postJson('/api/v1/auth/register', [
            'email' => 'boss@example.com', 'password' => 'secret-pass-123', 'name' => 'Анна Владелец', 'org_name' => 'СтройДом', 'device_name' => 'Телефон',
        ])->assertCreated()->json('token');
        $this->as($this->ownerToken)->postJson('/api/v1/team', ['email' => 'foreman@example.com', 'name' => 'Олег Прораб', 'password' => 'secret123', 'role' => 'foreman'])->assertCreated();
        $this->foreman = User::where('email', 'foreman@example.com')->first();
        $this->foremanToken = $this->postJson('/api/v1/auth/token', ['email' => 'foreman@example.com', 'password' => 'secret123', 'device_name' => 'Телефон'])->json('token');
        $this->projectId = $this->as($this->ownerToken)->postJson('/api/v1/projects', ['name' => 'Дом на Лесной', 'foreman_id' => $this->foreman->id])->assertCreated()->json('id');
        $this->customerToken = $this->as($this->ownerToken)->postJson("/api/v1/projects/{$this->projectId}/customer-link")->assertOk()->json('token');
    }

    private function as(string $token): static
    {
        $this->app['auth']->forgetGuards();

        return $this->withToken($token);
    }

    /** @return list<string> */
    private function notificationsOf(User $user): array
    {
        return Notification::where('user_id', $user->id)->orderBy('id')->pluck('text')->all();
    }

    public function test_staff_member_is_notified_when_their_visa_is_next_and_when_customer_decides(): void
    {
        $chain = json_encode([
            ['label' => 'Прораб', 'side' => 'staff', 'user_id' => $this->foreman->id],
            ['label' => 'Заказчик', 'side' => 'customer'],
        ]);
        $doc = $this->as($this->ownerToken)->post("/api/v1/projects/{$this->projectId}/proj-docs", [
            'title' => 'Фасады, лист 3', 'chain' => $chain, 'file' => UploadedFile::fake()->createWithContent('fasad.pdf', '%PDF-1.4 test'),
        ], ['Accept' => 'application/json'])->assertCreated()->json();

        $this->assertSame(['Нужна ваша виза «Прораб»: документ «Фасады, лист 3» («Дом на Лесной»)'], $this->notificationsOf($this->foreman));
        $this->as($this->foremanToken)->getJson('/api/v1/notifications')->assertOk()
            ->assertJsonPath('items.0.target', ['screen' => 'project', 'id' => $this->projectId, 'tab' => 'projdocs']);

        $visas = $doc['visas'];
        $this->as($this->foremanToken)->postJson("/api/v1/proj-docs/{$doc['id']}/visas/{$visas[0]['id']}/decide", ['decision' => 'approved'])
            ->assertOk()->assertJsonPath('active_visa_id', $visas[1]['id']);
        $this->assertCount(1, $this->notificationsOf($this->foreman), 'очередь заказчика — сотрудникам не пишем');

        $this->postJson("/public/customer/{$this->customerToken}/docs/{$doc['id']}/visas/{$visas[1]['id']}/decide", ['decision' => 'approved', 'name' => 'Пётр'])
            ->assertOk()->assertJsonPath('status', 'approved');
        $this->assertContains('Пётр (заказчик) согласовал документ «Фасады, лист 3» по объекту «Дом на Лесной»', $this->notificationsOf($this->foreman));
    }

    public function test_customer_chat_message_notifies_staff_of_the_object(): void
    {
        $this->postJson("/public/customer/{$this->customerToken}/chat", ['body' => 'Когда привезут окна?', 'name' => 'Пётр'])->assertCreated();

        $this->assertSame(['Пётр (заказчик) пишет в чате объекта «Дом на Лесной»: Когда привезут окна?'], $this->notificationsOf($this->foreman));
        $this->as($this->foremanToken)->getJson('/api/v1/notifications')->assertOk()
            ->assertJsonPath('items.0.target', ['screen' => 'project', 'id' => $this->projectId, 'tab' => 'chat']);
        $this->as($this->foremanToken)->getJson("/api/v1/projects/{$this->projectId}/chat")->assertOk()->assertJsonPath('unread', 1);
    }
}
