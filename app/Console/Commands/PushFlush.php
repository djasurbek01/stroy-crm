<?php

namespace App\Console\Commands;

use App\Support\ExpoPush;
use Illuminate\Console\Attributes\Description;
use Illuminate\Console\Attributes\Signature;
use Illuminate\Console\Command;

/** Повторная отправка push-уведомлений, которые не ушли сразу (запускается планировщиком раз в минуту). */
#[Signature('stroy:push')]
#[Description('Отправить push-уведомления в мобильное приложение (Expo)')]
class PushFlush extends Command
{
    public function handle(): int
    {
        $result = ExpoPush::flush();
        $this->info("Отправлено: {$result['sent']}, не удалось: {$result['failed']}");

        return self::SUCCESS;
    }
}
