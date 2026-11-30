<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\Schema;

/**
 * Код из письма для сброса пароля: его вводят в приложении или на сайте вместо перехода по ссылке.
 * Хранится только хэш; после 5 неверных попыток код перестаёт действовать.
 */
return new class extends Migration
{
    public function up(): void
    {
        Schema::table('password_resets', function (Blueprint $table) {
            $table->string('code_hash', 64)->nullable()->after('token_hash');
            $table->unsignedTinyInteger('code_attempts')->default(0)->after('code_hash');
        });
    }

    public function down(): void
    {
        Schema::table('password_resets', function (Blueprint $table) {
            $table->dropColumn(['code_hash', 'code_attempts']);
        });
    }
};
