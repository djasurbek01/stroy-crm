<?php

namespace Database\Factories;

use App\Models\Organization;
use App\Models\User;
use Illuminate\Database\Eloquent\Factories\Factory;
use Illuminate\Support\Facades\Hash;

/**
 * Сотрудник с собственной организацией. Пароль: secret123.
 *
 * @extends Factory<User>
 */
class UserFactory extends Factory
{
    protected $model = User::class;

    protected static ?string $password;

    public function definition(): array
    {
        return [
            'organization_id' => fn () => Organization::create(['name' => fake()->company()])->id,
            'name' => fake()->name(),
            'email' => fake()->unique()->safeEmail(),
            'password_hash' => static::$password ??= Hash::make('secret123'),
            'role' => 'owner',
        ];
    }

    /** Сотрудник с выбранной ролью. */
    public function role(string $role): static
    {
        return $this->state(fn () => ['role' => $role]);
    }
}
