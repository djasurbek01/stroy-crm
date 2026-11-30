<?php

namespace App\Http\Controllers;

use App\Models\DeviceToken;
use Illuminate\Http\Request;

/** Служебное для мобильного приложения: проверка версии и устройства для push-уведомлений. */
class AppController extends Controller
{
    /** Какую версию приложения сервер поддерживает. Приложение спрашивает это при запуске. */
    public function version(Request $request)
    {
        $mobile = config('stroy.mobile');
        $current = (string) $request->header('X-App-Version', $request->query('version', ''));

        return [
            'api_version' => 'v1',
            'min_version' => $mobile['min_version'],
            'latest_version' => $mobile['latest_version'],
            'update_required' => $current !== '' && version_compare($current, $mobile['min_version'], '<'),
            'update_available' => $current !== '' && version_compare($current, $mobile['latest_version'], '<'),
            'store' => ['ios' => $mobile['ios_url'], 'android' => $mobile['android_url']],
        ];
    }

    /** Запомнить push-токен Expo этого устройства. Если токен был у другого человека, он переходит к текущему. */
    public function registerDevice(Request $request)
    {
        $data = $request->validate([
            'token' => ['required', 'string', 'max:255', 'regex:/^Expo(nent)?PushToken\[.+\]$/'],
            'platform' => 'required|in:ios,android',
            'app_version' => 'sometimes|string|max:20',
        ]);
        $user = $this->user();
        $device = DeviceToken::updateOrCreate(['token' => $data['token']], [
            'organization_id' => $user->organization_id, 'user_id' => $user->id, 'platform' => $data['platform'],
            'app_version' => $data['app_version'] ?? '', 'last_seen_at' => now(),
        ]);

        return response()->json(['id' => $device->id, 'platform' => $device->platform], $device->wasRecentlyCreated ? 201 : 200);
    }

    /** Больше не присылать push на это устройство (например, при выходе). */
    public function forgetDevice(Request $request)
    {
        $data = $request->validate(['token' => 'required|string|max:255']);
        DeviceToken::where('user_id', $this->user()->id)->where('token', $data['token'])->delete();

        return $this->noContent();
    }
}
