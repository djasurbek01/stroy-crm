<?php

namespace App\Http\Middleware;

use App\Support\ApiError;
use Closure;
use Illuminate\Http\Request;
use Symfony\Component\HttpFoundation\Response;

/**
 * Приложение присылает свою версию в заголовке X-App-Version. Если она ниже минимальной
 * (MOBILE_MIN_VERSION), сервер отвечает 426 app_update_required: приложение показывает «Обновите приложение».
 * Адрес /api/v1/app/version работает всегда, чтобы приложение могло узнать, что делать.
 */
class CheckAppVersion
{
    public function handle(Request $request, Closure $next): Response
    {
        $version = (string) $request->header('X-App-Version', '');
        if ($version !== '' && ! $request->is('api/v1/app/version')
            && version_compare($version, (string) config('stroy.mobile.min_version'), '<')) {
            ApiError::abort(426, 'app_update_required');
        }

        return $next($request);
    }
}
