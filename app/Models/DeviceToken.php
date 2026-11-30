<?php

namespace App\Models;

use App\Models\Concerns\StroyModel;
use Illuminate\Database\Eloquent\Model;

/** Устройство с мобильным приложением: push-токен Expo, на который приходят уведомления. */
class DeviceToken extends Model
{
    use StroyModel;

    protected $table = 'device_tokens';

    const UPDATED_AT = null;

    protected $attributes = [
        'platform' => '',
        'app_version' => '',
    ];

    protected function casts(): array
    {
        return [
            'organization_id' => 'integer',
            'user_id' => 'integer',
            'last_seen_at' => 'datetime',
        ];
    }
}
