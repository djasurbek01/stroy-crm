<?php

namespace App\Http\Controllers;

use App\Models\DeviceToken;
use App\Models\User;
use App\Support\ApiError;
use App\Support\Audit;
use App\Support\RateLimit;
use Illuminate\Http\Request;
use Illuminate\Support\Facades\Hash;

/**
 * Вход мобильного приложения по токену (Laravel Sanctum). Один токен на устройство:
 * приложение хранит его в защищённом хранилище и шлёт в заголовке `Authorization: Bearer <токен>`.
 */
class TokenAuthController extends Controller
{
    private const LOGIN_WINDOW = 15 * 60;

    private const LOGIN_LIMIT_EMAIL = 5;

    /**
     * У мобильных операторов много людей выходят в интернет с одного адреса,
     * поэтому лимит по адресу для приложения мягче, чем для браузера (30).
     */
    private const LOGIN_LIMIT_IP = 120;

    private const DEVICE_RULE = 'required|string|min:1|max:100';

    /** Токен для устройства и данные пользователя (как в GET /auth/me). */
    private static function issue(User $user, string $device, int $status = 200)
    {
        $token = $user->createToken(mb_substr(trim($device), 0, 100) ?: 'Устройство');

        return response()->json(['token' => $token->plainTextToken, 'user' => AuthController::userOut($user)], $status);
    }

    public function login(Request $request)
    {
        $data = $request->validate(['email' => 'required|email', 'password' => 'required|string', 'device_name' => self::DEVICE_RULE]);
        $email = mb_strtolower($data['email']);
        $ip = RateLimit::ip($request);
        RateLimit::check('login:email', $email, self::LOGIN_LIMIT_EMAIL, self::LOGIN_WINDOW);
        RateLimit::check('login:app-ip', $ip, self::LOGIN_LIMIT_IP, self::LOGIN_WINDOW);
        $user = User::where('email', $email)->first();
        if ($user === null || ! Hash::check($data['password'], $user->password_hash)) {
            RateLimit::hit('login:email', $email);
            RateLimit::hit('login:app-ip', $ip);
            if ($user !== null) {
                Audit::log($user, 'login_failed', 'user', $user->id, 'Неудачная попытка входа в приложение', null, ['ip' => $ip]);
            }
            ApiError::abort(401, 'bad_credentials');
        }
        RateLimit::clear('login:email', $email);

        return self::issue($user, $data['device_name']);
    }

    public function register(Request $request)
    {
        $data = $request->validate(AuthController::REGISTER_RULES + ['device_name' => self::DEVICE_RULE]);
        $user = AuthController::createAccount($data, RateLimit::ip($request));

        return self::issue($user->fresh(), $data['device_name'], 201);
    }

    /** Новый пароль по ссылке из письма: прежние входы закрываются, это устройство получает новый токен. */
    public function reset(Request $request)
    {
        $data = $request->validate(AuthController::RESET_RULES + ['device_name' => self::DEVICE_RULE]);
        $user = AuthController::resetPassword($data, RateLimit::ip($request));

        return self::issue($user, $data['device_name']);
    }

    /** Новый пароль по коду из письма: прежние входы закрываются, это устройство получает новый токен. */
    public function resetCode(Request $request)
    {
        $data = $request->validate(AuthController::RESET_CODE_RULES + ['device_name' => self::DEVICE_RULE]);
        $user = AuthController::resetPasswordByCode($data, RateLimit::ip($request));

        return self::issue($user, $data['device_name']);
    }

    /** Выход на этом устройстве: токен отзывается, push-уведомления на устройство (если передан push_token) больше не идут. */
    public function logout(Request $request)
    {
        $data = $request->validate(['push_token' => 'sometimes|nullable|string|max:255']);
        if (! empty($data['push_token'])) {
            DeviceToken::where('user_id', $request->user()->id)->where('token', $data['push_token'])->delete();
        }
        $request->user()->currentAccessToken()?->delete();

        return $this->noContent();
    }
}
