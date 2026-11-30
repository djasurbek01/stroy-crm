<?php

namespace App\Support;

use App\Models\DeviceToken;
use App\Models\Notification;
use Illuminate\Support\Facades\Http;
use Illuminate\Support\Facades\Log;

/**
 * Push-уведомления в мобильное приложение через Expo Push API.
 *
 * Каждое уведомление «колокольчика» уходит на все устройства человека. Отправка идёт сразу после ответа
 * сервера (Notify::push) и повторяется планировщиком раз в минуту (php artisan stroy:push), до 5 попыток.
 * Если Expo сообщает, что приложение удалено с устройства (DeviceNotRegistered), токен устройства удаляется.
 */
class ExpoPush
{
    public const API_URL = 'https://exp.host/--/api/v2/push/send';

    public const MAX_ATTEMPTS = 5;

    /** Expo принимает до 100 сообщений за один запрос. */
    public const BATCH = 100;

    /** Запланировать отправку после ответа сервера (не задерживает запрос). */
    public static function soon(): void
    {
        defer(fn () => self::flush(), 'stroy-expo-push');
    }

    /** Отправить то, что ещё не ушло. Возвращает [sent, failed]. */
    public static function flush(int $limit = 200): array
    {
        $users = DeviceToken::query()->distinct()->pluck('user_id');
        if ($users->isEmpty()) {
            return ['sent' => 0, 'failed' => 0];
        }
        $pending = Notification::whereNull('pushed_at')->whereIn('user_id', $users)
            ->where('push_attempts', '<', self::MAX_ATTEMPTS)->where('created_at', '>=', now()->subDay())
            ->orderBy('id')->limit($limit)->get();
        if ($pending->isEmpty()) {
            return ['sent' => 0, 'failed' => 0];
        }
        $devices = DeviceToken::whereIn('user_id', $pending->pluck('user_id')->unique())->get()->groupBy('user_id');

        $messages = [];
        foreach ($pending as $notification) {
            foreach ($devices[$notification->user_id] ?? [] as $device) {
                $messages[] = [$notification, $device, [
                    'to' => $device->token,
                    'title' => 'Стройка',
                    'body' => $notification->text,
                    'sound' => 'default',
                    'data' => ['notification_id' => $notification->id, 'link' => $notification->link, 'target' => Deeplink::target($notification->link), 'project_id' => $notification->project_id],
                ]];
            }
        }

        $sent = 0;
        $failed = 0;
        $retry = [];
        foreach (array_chunk($messages, self::BATCH) as $chunk) {
            try {
                $response = Http::timeout(10)->acceptJson()
                    ->when(config('stroy.expo_access_token'), fn ($http) => $http->withToken(config('stroy.expo_access_token')))
                    ->post(self::API_URL, array_column($chunk, 2))->throw()->json('data') ?? [];
            } catch (\Throwable $e) {
                Log::warning('expo push failed: '.class_basename($e));
                $failed += count($chunk);
                foreach ($chunk as [$notification]) {
                    $retry[$notification->id] = true;
                }

                continue;
            }
            foreach ($chunk as $i => [$notification, $device]) {
                $ticket = $response[$i] ?? null;
                if (($ticket['status'] ?? null) === 'ok') {
                    $sent++;
                } elseif (($ticket['details']['error'] ?? null) === 'DeviceNotRegistered') {
                    $device->delete();  // приложение удалено с устройства
                } else {
                    $failed++;
                    $retry[$notification->id] = true;
                }
            }
        }

        foreach ($pending as $notification) {
            if (! isset($retry[$notification->id])) {
                $notification->forceFill(['pushed_at' => now()])->save();
            } else {
                $notification->increment('push_attempts');
            }
        }

        return ['sent' => $sent, 'failed' => $failed];
    }
}
