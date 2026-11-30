<?php

namespace Database\Seeders;

use Illuminate\Database\Seeder;

class DatabaseSeeder extends Seeder
{
    /**
     * Тестовые данные: компания «СтройДемо» со всеми ролями и примерами по всем разделам.
     * Запуск на сервере: php artisan db:seed --force
     */
    public function run(): void
    {
        $this->call(DemoSeeder::class);
    }
}
