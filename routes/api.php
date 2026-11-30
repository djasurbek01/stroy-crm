<?php

use App\Http\Controllers\AppController;
use App\Http\Controllers\TokenAuthController;
use Illuminate\Support\Facades\Route;

/*
| Мобильное приложение: адреса /api/v1/... Вход по токену Sanctum (заголовок Authorization: Bearer <токен>).
| Приложение присылает свою версию в заголовке X-App-Version: слишком старая версия получает 426 app_update_required.
| Все остальные адреса те же, что у веб-версии (routes/stroy.php).
*/

Route::get('/app/version', [AppController::class, 'version']);

// --- вход по токену ---
Route::post('/auth/token', [TokenAuthController::class, 'login']);
Route::post('/auth/register', [TokenAuthController::class, 'register']);
Route::post('/auth/reset', [TokenAuthController::class, 'reset']);
Route::post('/auth/reset-code', [TokenAuthController::class, 'resetCode']);

Route::middleware('stroy.auth')->group(function () {
    Route::delete('/auth/token', [TokenAuthController::class, 'logout']);

    // устройства для push-уведомлений
    Route::post('/devices', [AppController::class, 'registerDevice']);
    Route::delete('/devices', [AppController::class, 'forgetDevice']);
});

require __DIR__.'/stroy.php';
