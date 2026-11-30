<?php

namespace App\Http\Middleware;

use App\Support\ApiError;
use Closure;
use Illuminate\Http\Request;
use Illuminate\Support\Facades\Auth;
use Symfony\Component\HttpFoundation\Response;

/**
 * Вход обязателен. Два способа:
 * - мобильное приложение: заголовок `Authorization: Bearer <токен>` (Sanctum, токен на устройство);
 * - веб-версия: сессия браузера. Версия сессии хранится у пользователя: смена пароля или «выйти везде»
 *   увеличивает её, и прежние входы перестают работать.
 */
class StroyAuth
{
    public function handle(Request $request, Closure $next): Response
    {
        if ($request->bearerToken() !== null) {
            $user = Auth::guard('sanctum')->user();
            if ($user === null) {
                ApiError::abort(401, 'not_authenticated');
            }
            // дальше весь код берёт человека из $request->user() и Auth::user(), как в веб-версии
            Auth::guard('web')->setUser($user);
            $request->setUserResolver(fn () => $user);

            return $next($request);
        }

        $user = $request->hasSession() ? Auth::user() : null;
        if ($user === null || (int) $request->session()->get('token_version', -1) !== (int) $user->token_version) {
            ApiError::abort(401, 'not_authenticated');
        }

        return $next($request);
    }
}
