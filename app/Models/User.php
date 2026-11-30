<?php

namespace App\Models;

use App\Models\Concerns\StroyModel;
use Illuminate\Database\Eloquent\Factories\HasFactory;
use Illuminate\Foundation\Auth\User as Authenticatable;
use Laravel\Sanctum\HasApiTokens;

/**
 * Сотрудник организации. Роль задаёт права (см. App\Support\Perm).
 * Веб-версия входит через сессию, мобильное приложение — через токен Sanctum (по одному на устройство).
 */
class User extends Authenticatable
{
    use HasApiTokens, HasFactory, StroyModel;

    protected $table = 'users';

    const UPDATED_AT = null;

    protected $attributes = [
        'role' => 'owner',
        'token_version' => 0,
    ];

    protected $hidden = ['password_hash'];

    protected function casts(): array
    {
        return [
            'organization_id' => 'integer',
            'token_version' => 'integer',
            'telegram_chat_id' => 'integer',
        ];
    }

    /**
     * Смена пароля, сброс пароля и «выйти везде» увеличивают token_version: веб-сессии перестают действовать,
     * а токены приложения отзываются. Токен устройства, с которого это сделано, остаётся.
     */
    protected static function booted(): void
    {
        static::updated(function (User $user) {
            if ($user->wasChanged('token_version')) {
                $keep = $user->currentAccessToken()?->getKey();
                $user->tokens()->when($keep, fn ($q) => $q->whereKeyNot($keep))->delete();
            }
        });
    }

    public function getAuthPassword(): string
    {
        return $this->password_hash;
    }

    public function getRememberTokenName(): ?string
    {
        return null;
    }
}
