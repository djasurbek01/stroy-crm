<?php

use App\Http\Controllers\AuthController;
use App\Http\Controllers\PageController;
use Illuminate\Support\Facades\Route;

/*
| Веб-версия: страницы и вход через сессию браузера. Адреса API те же, что у прежней версии
| (без префикса /api): интерфейс обращается к ним напрямую. Сами адреса — в routes/stroy.php.
*/

// --- страницы ---
Route::get('/', [PageController::class, 'app']);
Route::get('/customer.html', [PageController::class, 'customer']);
Route::get('/lead.html', [PageController::class, 'lead']);
Route::get('/offer.html', [PageController::class, 'offer']);
Route::get('/shell-files', [PageController::class, 'shellFiles']);
Route::get('/health', [PageController::class, 'health']);
Route::get('/docs', [PageController::class, 'docs']);
Route::get('/openapi.json', [PageController::class, 'openapi']);

// --- вход через сессию браузера ---
Route::post('/auth/register', [AuthController::class, 'register']);
Route::post('/auth/login', [AuthController::class, 'login']);
Route::post('/auth/logout', [AuthController::class, 'logout']);
Route::post('/auth/reset', [AuthController::class, 'reset']);
Route::post('/auth/reset-code', [AuthController::class, 'resetCode']);

require __DIR__.'/stroy.php';
