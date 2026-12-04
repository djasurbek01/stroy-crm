<?php

namespace Tests\Feature;

use App\Models\PasswordReset;
use App\Models\User;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Mail\SentMessage;
use Tests\TestCase;

/** Забыли пароль: любой сотрудник сам получает письмо с кодом и ссылкой и задаёт новый пароль. */
class PasswordResetTest extends TestCase
{
    use RefreshDatabase;

    private User $foreman;

    protected function setUp(): void
    {
        parent::setUp();
        // письма складываются в память: так видно, что именно ушло
        config(['mail.mailers.test' => ['transport' => 'array'], 'mail.default' => 'test', 'mail.from.address' => 'noreply@stroyka.test', 'stroy.smtp_host' => '', 'stroy.smtp_from' => '', 'stroy.base_url' => '']);
        $ownerToken = $this->postJson('/api/v1/auth/register', [
            'email' => 'boss@example.com', 'password' => 'secret-pass-123', 'name' => 'Анна Владелец', 'org_name' => 'СтройДом', 'device_name' => 'Телефон',
        ])->assertCreated()->json('token');
        $this->app['auth']->forgetGuards();
        $this->withToken($ownerToken)->postJson('/api/v1/team', ['email' => 'foreman@example.com', 'name' => 'Олег Прораб', 'password' => 'old-pass-123', 'role' => 'foreman'])->assertCreated();
        $this->foreman = User::where('email', 'foreman@example.com')->first();
        $this->app['auth']->forgetGuards();
        $this->withoutToken();
    }

    /** @return list<SentMessage> */
    private function sent(): array
    {
        return array_values(iterator_to_array(app('mail.manager')->mailer('test')->getSymfonyTransport()->messages()));
    }

    /** Код из последнего письма. */
    private function lastCode(): string
    {
        $messages = $this->sent();
        $this->assertNotEmpty($messages, 'письмо не отправлено');
        preg_match('/Ваш код подтверждения: (\d{6})/u', end($messages)->getOriginalMessage()->getTextBody(), $match);

        return $match[1];
    }

    public function test_any_role_resets_password_by_code_from_email_in_the_app(): void
    {
        $oldToken = $this->postJson('/api/v1/auth/token', ['email' => 'foreman@example.com', 'password' => 'old-pass-123', 'device_name' => 'Старый телефон'])->json('token');
        $this->getJson('/api/v1/auth/config')->assertOk()->assertJsonPath('email_reset', true);

        $this->postJson('/api/v1/auth/forgot', ['email' => 'Foreman@Example.com'])->assertStatus(202);
        $mail = $this->sent()[0]->getOriginalMessage();
        $this->assertSame('foreman@example.com', $mail->getTo()[0]->getAddress());
        // в письме только код, без ссылок: письма со ссылкой на сброс почтовые фильтры режут как фишинг
        $this->assertStringNotContainsString('http', $mail->getTextBody());
        $this->assertStringContainsString('Олег Прораб', $mail->getHtmlBody());
        $this->assertStringNotContainsString('http', $mail->getHtmlBody());
        $code = $this->lastCode();

        $this->postJson('/api/v1/auth/reset-code', ['email' => 'foreman@example.com', 'code' => $code, 'password' => 'new-pass-456', 'device_name' => 'Телефон'])
            ->assertOk()->assertJsonPath('user.email', 'foreman@example.com')->assertJsonStructure(['token']);

        $this->app['auth']->forgetGuards();
        $this->withToken($oldToken)->getJson('/api/v1/auth/me')->assertUnauthorized();
        $this->withoutToken();
        $this->postJson('/api/v1/auth/token', ['email' => 'foreman@example.com', 'password' => 'new-pass-456', 'device_name' => 'Телефон'])->assertOk();
        // код одноразовый
        $this->postJson('/api/v1/auth/reset-code', ['email' => 'foreman@example.com', 'code' => $code, 'password' => 'other-pass-789', 'device_name' => 'Телефон'])
            ->assertStatus(400)->assertExactJson(['detail' => 'bad_reset_code']);
    }

    public function test_owner_resets_password_by_code_on_the_website(): void
    {
        $this->postJson('/auth/forgot', ['email' => 'boss@example.com'])->assertStatus(202);
        $this->postJson('/auth/reset-code', ['email' => 'boss@example.com', 'code' => $this->lastCode(), 'password' => 'brand-new-777'])->assertNoContent();
        $this->getJson('/auth/me')->assertOk()->assertJsonPath('email', 'boss@example.com');
    }

    public function test_code_stops_working_after_five_wrong_attempts(): void
    {
        $this->postJson('/api/v1/auth/forgot', ['email' => 'foreman@example.com'])->assertStatus(202);
        $code = $this->lastCode();
        $wrong = $code === '111111' ? '222222' : '111111';
        for ($i = 0; $i < 5; $i++) {
            $this->postJson('/api/v1/auth/reset-code', ['email' => 'foreman@example.com', 'code' => $wrong, 'password' => 'new-pass-456', 'device_name' => 'Т'])->assertStatus(400);
        }
        $this->postJson('/api/v1/auth/reset-code', ['email' => 'foreman@example.com', 'code' => $code, 'password' => 'new-pass-456', 'device_name' => 'Т'])
            ->assertStatus(400)->assertExactJson(['detail' => 'bad_reset_code']);
    }

    public function test_failed_sending_does_not_use_up_the_hourly_limit(): void
    {
        // почта сломана: соединиться не с чем
        config(['mail.mailers.broken' => ['transport' => 'smtp', 'host' => '127.0.0.1', 'port' => 1, 'timeout' => 2], 'mail.default' => 'broken']);
        for ($i = 0; $i < 3; $i++) {
            $this->postJson('/api/v1/auth/forgot', ['email' => 'foreman@example.com'])->assertStatus(202);
        }
        $this->assertSame(0, PasswordReset::where('user_id', $this->foreman->id)->count(), 'неотправленные коды не хранятся');

        // почту починили — письмо уходит сразу, без ожидания часа
        app('mail.manager')->purge('broken');
        config(['mail.default' => 'test']);
        $this->postJson('/api/v1/auth/forgot', ['email' => 'foreman@example.com'])->assertStatus(202);
        $this->assertNotEmpty($this->lastCode());
    }

    public function test_unknown_email_gets_the_same_answer_and_no_letter(): void
    {
        $this->postJson('/api/v1/auth/forgot', ['email' => 'nobody@example.com'])->assertStatus(202)->assertExactJson(['sent' => true]);
        $this->assertSame([], $this->sent());
    }

    public function test_without_mail_settings_the_app_is_told_email_reset_is_off(): void
    {
        config(['mail.default' => 'log']);
        $this->getJson('/api/v1/auth/config')->assertOk()->assertJsonPath('email_reset', false);
    }
}
