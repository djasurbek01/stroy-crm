<?php

namespace Tests\Feature;

use App\Models\DeviceToken;
use App\Models\Notification;
use App\Models\User;
use App\Support\ExpoPush;
use App\Support\Notify;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\Http;
use Laravel\Sanctum\PersonalAccessToken;
use Tests\TestCase;

/** API мобильного приложения: вход по токену Sanctum, проверка версии, устройства и push через Expo. */
class MobileApiTest extends TestCase
{
    use RefreshDatabase;

    private const PASSWORD = 'secret-pass-123';

    private User $owner;

    protected function setUp(): void
    {
        parent::setUp();
        $this->owner = User::find($this->postJson('/api/v1/auth/register', [
            'email' => 'boss@example.com', 'password' => self::PASSWORD, 'name' => 'Владелец', 'org_name' => 'СтройДом', 'device_name' => 'Pixel',
        ])->assertCreated()->assertJsonStructure(['token', 'user' => ['id', 'can']])->json('user.id'));
        $this->app['auth']->forgetGuards();
    }

    private function login(string $device = 'iPhone'): string
    {
        $token = $this->postJson('/api/v1/auth/token', ['email' => 'boss@example.com', 'password' => self::PASSWORD, 'device_name' => $device])
            ->assertOk()->assertJsonPath('user.email', 'boss@example.com')->json('token');
        $this->app['auth']->forgetGuards();

        return $token;
    }

    /** Запрос как приложение: только токен, без cookie сессии. */
    private function bearer(string $token): static
    {
        $this->app['auth']->forgetGuards();

        return $this->withToken($token);
    }

    public function test_token_login_gives_access_to_shared_api(): void
    {
        $token = $this->login();

        $this->bearer($token)->getJson('/api/v1/auth/me')->assertOk()->assertJsonPath('email', 'boss@example.com');
        $this->bearer($token)->postJson('/api/v1/projects', ['name' => 'Дом на Лесной'])->assertCreated();
        $this->bearer($token)->getJson('/api/v1/projects')->assertOk()->assertJsonPath('0.name', 'Дом на Лесной');
        $this->assertSame(['Pixel', 'iPhone'], PersonalAccessToken::orderBy('id')->pluck('name')->all());
    }

    public function test_bad_credentials_and_bad_token_are_rejected(): void
    {
        $this->postJson('/api/v1/auth/token', ['email' => 'boss@example.com', 'password' => 'wrong', 'device_name' => 'iPhone'])
            ->assertUnauthorized()->assertExactJson(['detail' => 'bad_credentials']);
        $this->postJson('/api/v1/auth/token', ['email' => 'boss@example.com', 'password' => self::PASSWORD])->assertStatus(422);
        $this->bearer('1|not-a-real-token')->getJson('/api/v1/auth/me')->assertUnauthorized()->assertExactJson(['detail' => 'not_authenticated']);
        $this->getJson('/api/v1/auth/me')->assertUnauthorized();
    }

    public function test_app_api_accepts_any_origin_but_cookie_api_does_not(): void
    {
        $credentials = ['email' => 'boss@example.com', 'password' => self::PASSWORD, 'device_name' => 'Браузер'];
        $this->withHeader('Origin', 'http://localhost:8081')->postJson('/api/v1/auth/token', $credentials)->assertOk();
        $this->withHeader('Origin', 'http://evil.example')->postJson('/auth/login', $credentials)
            ->assertForbidden()->assertExactJson(['detail' => 'bad_origin']);
    }

    public function test_logout_revokes_only_this_device_and_its_push(): void
    {
        $phone = $this->login('iPhone');
        $tablet = $this->login('iPad');
        $this->bearer($phone)->postJson('/api/v1/devices', ['token' => 'ExponentPushToken[phone]', 'platform' => 'ios'])->assertCreated();

        $this->bearer($phone)->deleteJson('/api/v1/auth/token', ['push_token' => 'ExponentPushToken[phone]'])->assertNoContent();

        $this->bearer($phone)->getJson('/api/v1/auth/me')->assertUnauthorized();
        $this->bearer($tablet)->getJson('/api/v1/auth/me')->assertOk();
        $this->assertSame(0, DeviceToken::count());
    }

    public function test_logout_everywhere_and_password_change_revoke_other_tokens(): void
    {
        $phone = $this->login('iPhone');
        $tablet = $this->login('iPad');

        $this->bearer($phone)->postJson('/api/v1/auth/password', ['old_password' => self::PASSWORD, 'new_password' => 'another-pass-456'])->assertSuccessful();
        $this->bearer($phone)->getJson('/api/v1/auth/me')->assertOk();
        $this->bearer($tablet)->getJson('/api/v1/auth/me')->assertUnauthorized();

        $this->bearer($phone)->postJson('/api/v1/auth/logout-all')->assertSuccessful();
        $this->assertSame(1, $this->owner->tokens()->count());
    }

    public function test_old_app_version_must_update(): void
    {
        config(['stroy.mobile.min_version' => '1.2.0', 'stroy.mobile.latest_version' => '1.3.0']);
        $token = $this->login();

        $this->bearer($token)->withHeader('X-App-Version', '1.1.9')->getJson('/api/v1/auth/me')
            ->assertStatus(426)->assertExactJson(['detail' => 'app_update_required']);
        $this->bearer($token)->withHeader('X-App-Version', '1.2.0')->getJson('/api/v1/auth/me')->assertOk();
        $this->withHeader('X-App-Version', '1.1.9')->getJson('/api/v1/app/version')->assertOk()
            ->assertJsonPath('update_required', true)->assertJsonPath('update_available', true)->assertJsonPath('min_version', '1.2.0');
    }

    public function test_device_registration_moves_token_to_the_current_user(): void
    {
        $token = $this->login();
        $this->bearer($token)->postJson('/api/v1/devices', ['token' => 'not-expo', 'platform' => 'ios'])->assertStatus(422);
        $this->bearer($token)->postJson('/api/v1/devices', ['token' => 'ExponentPushToken[abc]', 'platform' => 'android', 'app_version' => '1.0.0'])->assertCreated();
        $this->bearer($token)->postJson('/api/v1/devices', ['token' => 'ExponentPushToken[abc]', 'platform' => 'android'])->assertOk();

        $this->bearer($token)->postJson('/api/v1/team', ['email' => 'foreman@example.com', 'name' => 'Прораб', 'password' => 'secret123', 'role' => 'foreman'])->assertCreated();
        $foremanToken = $this->postJson('/api/v1/auth/token', ['email' => 'foreman@example.com', 'password' => 'secret123', 'device_name' => 'Тот же телефон'])->json('token');
        $this->bearer($foremanToken)->postJson('/api/v1/devices', ['token' => 'ExponentPushToken[abc]', 'platform' => 'android'])->assertOk();

        $this->assertSame(1, DeviceToken::count());
        $this->assertSame('foreman@example.com', User::find(DeviceToken::first()->user_id)->email);

        $this->bearer($foremanToken)->deleteJson('/api/v1/devices', ['token' => 'ExponentPushToken[abc]'])->assertNoContent();
        $this->assertSame(0, DeviceToken::count());
    }

    public function test_notifications_are_pushed_to_devices_with_deeplink_target(): void
    {
        Http::fake([ExpoPush::API_URL => Http::response(['data' => [['status' => 'ok', 'id' => 'ticket-1']]])]);
        $token = $this->login();
        $this->bearer($token)->postJson('/api/v1/devices', ['token' => 'ExponentPushToken[abc]', 'platform' => 'ios'])->assertCreated();

        Notify::push($this->owner->organization_id, [$this->owner->id], 'Новая задача: Залить фундамент', null, '#/project/5/tasks');
        $this->assertSame(['sent' => 1, 'failed' => 0], ExpoPush::flush());

        Http::assertSent(fn ($request) => $request['0']['to'] === 'ExponentPushToken[abc]'
            && $request['0']['body'] === 'Новая задача: Залить фундамент'
            && $request['0']['data']['target'] === ['screen' => 'project', 'id' => 5, 'tab' => 'tasks']
            && array_key_exists('project_id', $request['0']['data']));
        $this->assertNotNull(Notification::first()->pushed_at);
        $this->assertSame(['sent' => 0, 'failed' => 0], ExpoPush::flush());

        $this->bearer($token)->getJson('/api/v1/notifications')->assertOk()
            ->assertJsonPath('items.0.target', ['screen' => 'project', 'id' => 5, 'tab' => 'tasks']);
    }

    public function test_failed_push_is_retried_and_uninstalled_app_is_forgotten(): void
    {
        Http::fakeSequence(ExpoPush::API_URL)
            ->push(['errors' => [['code' => 'INTERNAL']]], 500)
            ->push(['data' => [['status' => 'error', 'details' => ['error' => 'DeviceNotRegistered']]]]);
        DeviceToken::create(['organization_id' => $this->owner->organization_id, 'user_id' => $this->owner->id, 'token' => 'ExponentPushToken[old]', 'platform' => 'ios', 'app_version' => '', 'last_seen_at' => now()]);
        Notify::push($this->owner->organization_id, [$this->owner->id], 'Платёж просрочен');

        $this->assertSame(['sent' => 0, 'failed' => 1], ExpoPush::flush());
        $this->assertSame(1, Notification::first()->push_attempts);
        $this->assertNull(Notification::first()->pushed_at);

        $this->assertSame(['sent' => 0, 'failed' => 0], ExpoPush::flush());
        $this->assertSame(0, DeviceToken::count());
        $this->assertNotNull(Notification::first()->pushed_at);
    }
}
