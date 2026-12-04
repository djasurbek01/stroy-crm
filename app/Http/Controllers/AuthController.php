<?php

namespace App\Http\Controllers;

use App\Models\Organization;
use App\Models\PasswordReset;
use App\Models\User;
use App\Support\ApiError;
use App\Support\Audit;
use App\Support\MailDiagnosis;
use App\Support\Perm;
use App\Support\RateLimit;
use Illuminate\Http\Request;
use Illuminate\Support\Facades\Auth;
use Illuminate\Support\Facades\Hash;
use Illuminate\Support\Facades\Log;
use Illuminate\Support\Facades\Mail;
use Illuminate\Support\Str;

class AuthController extends Controller
{
    private const LOGIN_WINDOW = 15 * 60;

    private const LOGIN_LIMIT_EMAIL = 5;

    private const LOGIN_LIMIT_IP = 30;

    private const RESET_TTL = 3600;

    public static function userOut(User $user): array
    {
        $org = Organization::find($user->organization_id);

        return [
            'id' => $user->id,
            'email' => $user->email,
            'name' => $user->name,
            'role' => $user->role,
            'organization_id' => $user->organization_id,
            'plan' => $org->plan,
            'can' => Perm::capsForUser($user),
        ];
    }

    /** Текст проблемы или null, если пароль подходит. */
    public static function passwordProblem(string $password, string $email = ''): ?string
    {
        if (mb_strlen($password) < 8) {
            return 'Пароль не короче 8 символов';
        }
        if (! preg_match('/\p{L}/u', $password) || ! preg_match('/\d/', $password)) {
            return 'В пароле нужны и буквы, и цифры';
        }
        if ($email !== '' && mb_strtolower($password) === mb_strtolower($email)) {
            return 'Пароль не должен совпадать с почтой';
        }

        return null;
    }

    private function weak(string $password, string $email): void
    {
        if (self::passwordProblem($password, $email)) {
            ApiError::abort(422, 'weak_password');
        }
    }

    /** Вход в эту сессию браузера. Версия сессии запоминается: при её смене вход перестаёт работать. */
    private function signIn(Request $request, User $user): void
    {
        Auth::login($user);
        $request->session()->regenerate();
        $request->session()->put('token_version', $user->token_version);
    }

    /**
     * Можно ли отправлять письма: заданы STROY_SMTP_* или обычная почта Laravel (MAIL_MAILER не «log» и не «array»)
     * с адресом отправителя.
     */
    public static function mailConfigured(): bool
    {
        if (config('stroy.smtp_host') !== '' && config('stroy.smtp_from') !== '') {
            return true;
        }

        return ! in_array(config('mail.default'), ['log', 'array'], true) && (string) config('mail.from.address') !== '';
    }

    private static function mailFrom(): string
    {
        return config('stroy.smtp_from') ?: (string) config('mail.from.address');
    }

    public function config()
    {
        return ['email_reset' => self::mailConfigured()];
    }

    public const REGISTER_RULES = [
        'email' => 'required|email|max:200',
        'password' => 'required|string|min:8|max:64',
        'name' => 'required|string|min:1|max:200',
        'org_name' => 'required|string|min:1|max:200',
    ];

    public function register(Request $request)
    {
        $user = self::createAccount($request->validate(self::REGISTER_RULES), RateLimit::ip($request));
        $this->signIn($request, $user->fresh());

        return response()->json(self::userOut($user), 201);
    }

    /** Новая организация и её владелец. Общая для веб-версии и мобильного приложения. */
    public static function createAccount(array $data, string $ip): User
    {
        RateLimit::check('register:ip', $ip, 10, 3600);
        $email = mb_strtolower($data['email']);
        if (self::passwordProblem($data['password'], $email)) {
            ApiError::abort(422, 'weak_password');
        }
        if (User::where('email', $email)->exists()) {
            RateLimit::hit('register:ip', $ip);
            ApiError::abort(409, 'email_taken');
        }
        $org = Organization::create(['name' => $data['org_name']]);
        $user = User::create([
            'organization_id' => $org->id,
            'email' => $email,
            'password_hash' => Hash::make($data['password']),
            'name' => $data['name'],
            'role' => 'owner',
        ]);
        RateLimit::hit('register:ip', $ip);
        Audit::log($user, 'create', 'organization', $org->id, "Зарегистрирована организация «{$org->name}»");

        return $user;
    }

    public function login(Request $request)
    {
        $data = $request->validate(['email' => 'required|email', 'password' => 'required|string']);
        $email = mb_strtolower($data['email']);
        $ip = RateLimit::ip($request);
        RateLimit::check('login:email', $email, self::LOGIN_LIMIT_EMAIL, self::LOGIN_WINDOW);
        RateLimit::check('login:ip', $ip, self::LOGIN_LIMIT_IP, self::LOGIN_WINDOW);
        $user = User::where('email', $email)->first();
        if ($user === null || ! Hash::check($data['password'], $user->password_hash)) {
            RateLimit::hit('login:email', $email);
            RateLimit::hit('login:ip', $ip);
            if ($user !== null) {
                Audit::log($user, 'login_failed', 'user', $user->id, 'Неудачная попытка входа', null, ['ip' => $ip]);
            }
            ApiError::abort(401, 'bad_credentials');
        }
        RateLimit::clear('login:email', $email);
        $this->signIn($request, $user);

        return self::userOut($user);
    }

    public function logout(Request $request)
    {
        Auth::logout();
        $request->session()->invalidate();
        $request->session()->regenerateToken();

        return $this->noContent();
    }

    /** Завершает вход на всех устройствах, кроме этого. */
    public function logoutAll(Request $request)
    {
        $user = $this->user();
        $user->token_version++;
        $user->save();
        Audit::log($user, 'update', 'user', $user->id, 'Выход со всех устройств');
        if ($request->hasSession()) {
            $request->session()->put('token_version', $user->token_version);
        }

        return $this->noContent();
    }

    public function me()
    {
        return self::userOut($this->user());
    }

    public function password(Request $request)
    {
        $data = $request->validate(['old_password' => 'required|string', 'new_password' => 'required|string|min:8|max:64']);
        $user = $this->user();
        $ip = RateLimit::ip($request);
        RateLimit::check('password:user', (string) $user->id, 5, self::LOGIN_WINDOW);
        if (! Hash::check($data['old_password'], $user->password_hash)) {
            RateLimit::hit('password:user', (string) $user->id);
            ApiError::abort(403, 'wrong_password');
        }
        $this->weak($data['new_password'], $user->email);
        $user->password_hash = Hash::make($data['new_password']);
        $user->token_version++;  // все прежние входы перестают работать
        $user->save();
        Audit::log($user, 'update', 'user', $user->id, 'Пароль изменён', null, ['ip' => $ip]);
        if ($request->hasSession()) {
            $request->session()->put('token_version', $user->token_version);
        }

        return $this->noContent();
    }

    /** Сколько раз можно ошибиться в коде из письма, прежде чем он перестанет действовать. */
    public const CODE_ATTEMPTS = 5;

    /**
     * Письмо для сброса пароля: код из 6 цифр (для приложения и сайта) и ссылка (для сайта). Действуют 1 час.
     * Сам себе пароль восстанавливает любой сотрудник, в том числе владелец.
     * Ответ всегда один и тот же, чтобы по нему нельзя было узнать, есть ли такая почта.
     */
    public function forgot(Request $request)
    {
        $data = $request->validate(['email' => 'required|email']);
        $email = mb_strtolower($data['email']);
        $ip = RateLimit::ip($request);
        RateLimit::check('forgot:ip', $ip, 10, 3600);
        RateLimit::hit('forgot:ip', $ip);
        $user = User::where('email', $email)->first();
        // Посетителю ответ всегда один и тот же; почему письмо не ушло — только в журнал сервера (адрес скрыт).
        $masked = mb_substr($email, 0, 2).'***'.mb_strstr($email, '@');
        if ($user === null) {
            Log::info("forgot: адреса $masked нет среди пользователей — письмо не отправлялось");
        } elseif (! self::mailConfigured()) {
            Log::warning('forgot: почта на сервере не настроена (STROY_SMTP_*) — письмо не отправлялось');
        } elseif (RateLimit::count('forgot:email', $email, 3600) >= 3) {
            Log::info("forgot: для $masked уже отправлено 3 письма за час — новое не отправлялось");
        } else {
            $token = Str::random(43);
            $code = (string) random_int(100000, 999999);
            $reset = PasswordReset::create([
                'user_id' => $user->id, 'token_hash' => hash('sha256', $token), 'code_hash' => hash('sha256', $user->id.':'.$code),
                'expires_at' => now()->addSeconds(self::RESET_TTL),
            ]);
            // адрес сайта: из STROY_BASE_URL, а если он не задан — тот, на который пришёл запрос
            $site = config('stroy.base_url') ?: rtrim($request->getSchemeAndHttpHost(), '/');
            $link = "$site/#/reset/$token";
            $body = "Здравствуйте, {$user->name}!\n\n"
                ."Код для нового пароля: $code\n\n"
                ."Введите этот код в приложении «Стройка» или на сайте на экране «Забыли пароль?». Код действует 1 час.\n\n"
                ."Если вы на компьютере, можно просто перейти по ссылке и задать новый пароль на сайте:\n$link\n\n"
                ."Если вы не просили новый пароль, ничего не делайте — пароль останется прежним.\n\n"
                .'— Стройка, '.preg_replace('#^https?://#', '', $site);
            try {
                Mail::raw($body, fn ($m) => $m->to($user->email)->from(self::mailFrom())->subject("Код для нового пароля: $code"));
                // в лимит идут только ушедшие письма: сбой почты не должен лишать человека попыток
                RateLimit::hit('forgot:email', $email);
            } catch (\Throwable $e) { // пароль почты в журнал не попадает
                $reset->delete();
                Log::warning('mail send failed: '.MailDiagnosis::explain($e));
            }
        }

        return response()->json(['sent' => true], 202);
    }

    public const RESET_CODE_RULES = ['email' => 'required|email', 'code' => 'required|string|size:6', 'password' => 'required|string|min:8|max:64'];

    /** Новый пароль по коду из письма (сайт): сразу вход. */
    public function resetCode(Request $request)
    {
        $user = self::resetPasswordByCode($request->validate(self::RESET_CODE_RULES), RateLimit::ip($request));
        $this->signIn($request, $user);

        return $this->noContent();
    }

    /**
     * Проверка кода из письма. Берётся последний действующий запрос сброса этого человека;
     * после CODE_ATTEMPTS неверных попыток он гасится, и нужно запросить новый код.
     */
    public static function resetPasswordByCode(array $data, string $ip): User
    {
        RateLimit::check('reset:ip', $ip, 20, 3600);
        $user = User::where('email', mb_strtolower($data['email']))->first();
        $row = $user ? PasswordReset::where('user_id', $user->id)->whereNull('used_at')->whereNotNull('code_hash')
            ->where('expires_at', '>', now())->where('code_attempts', '<', self::CODE_ATTEMPTS)->orderByDesc('id')->first() : null;
        if ($row === null || ! hash_equals($row->code_hash, hash('sha256', $user->id.':'.trim($data['code'])))) {
            RateLimit::hit('reset:ip', $ip);
            $row?->increment('code_attempts');
            ApiError::abort(400, 'bad_reset_code');
        }

        return self::applyNewPassword($user, $row, $data['password'], $ip, 'Пароль сброшен по коду из письма');
    }

    public const RESET_RULES = ['token' => 'required|string|min:20|max:200', 'password' => 'required|string|min:8|max:64'];

    public function reset(Request $request)
    {
        $user = self::resetPassword($request->validate(self::RESET_RULES), RateLimit::ip($request));
        $this->signIn($request, $user);

        return $this->noContent();
    }

    /** Новый пароль по ссылке из письма. Все прежние входы (и токены приложения) перестают работать. */
    public static function resetPassword(array $data, string $ip): User
    {
        RateLimit::check('reset:ip', $ip, 20, 3600);
        $row = PasswordReset::where('token_hash', hash('sha256', $data['token']))->first();
        if ($row === null || $row->used_at !== null || $row->expires_at->lt(now())) {
            RateLimit::hit('reset:ip', $ip);
            ApiError::abort(400, 'bad_reset_token');
        }

        return self::applyNewPassword(User::find($row->user_id), $row, $data['password'], $ip, 'Пароль сброшен по ссылке из письма');
    }

    /** Ставит новый пароль: прежние входы и токены приложения закрываются, остальные запросы сброса удаляются. */
    private static function applyNewPassword(User $user, PasswordReset $row, string $password, string $ip, string $note): User
    {
        if (self::passwordProblem($password, $user->email)) {
            ApiError::abort(422, 'weak_password');
        }
        $user->password_hash = Hash::make($password);
        $user->token_version++;
        $user->save();
        $row->used_at = now();
        $row->save();
        PasswordReset::where('user_id', $user->id)->where('id', '!=', $row->id)->delete();
        RateLimit::clear('login:email', $user->email);
        Audit::log($user, 'update', 'user', $user->id, $note, null, ['ip' => $ip]);

        return $user;
    }
}
