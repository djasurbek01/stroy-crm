<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\Schema;

/*
| Push-уведомления мобильного приложения: устройства пользователей (push-токены Expo)
| и отметки об отправке у уведомлений «колокольчика».
*/
return new class extends Migration
{
    public function up(): void
    {
        Schema::create('device_tokens', function (Blueprint $table) {
            $table->id();
            $table->unsignedBigInteger('organization_id')->index();
            $table->unsignedBigInteger('user_id')->index();
            $table->string('token', 255)->unique();
            $table->string('platform', 10)->default('');
            $table->string('app_version', 20)->default('');
            $table->dateTime('last_seen_at')->nullable();
            $table->dateTime('created_at')->nullable();
        });

        Schema::table('notifications', function (Blueprint $table) {
            $table->dateTime('pushed_at')->nullable()->index();
            $table->unsignedTinyInteger('push_attempts')->default(0);
        });
    }

    public function down(): void
    {
        Schema::table('notifications', function (Blueprint $table) {
            $table->dropColumn(['pushed_at', 'push_attempts']);
        });
        Schema::dropIfExists('device_tokens');
    }
};
