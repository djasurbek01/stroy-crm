<?php

namespace App\Console\Commands;

use App\Http\Controllers\AuthController;
use App\Support\MailDiagnosis;
use Illuminate\Console\Attributes\Description;
use Illuminate\Console\Attributes\Signature;
use Illuminate\Console\Command;
use Illuminate\Support\Facades\Mail;

/**
 * Проверка почты для «Забыли пароль»: показывает настройки (без пароля), отправляет тестовое письмо
 * и объясняет по-русски, если отправка не удалась.
 */
#[Signature('stroy:mail-test {email : Кому отправить тестовое письмо}')]
#[Description('Проверить отправку писем (для «Забыли пароль»)')]
class MailTest extends Command
{
    public function handle(): int
    {
        $smtp = config('mail.mailers.smtp');
        $this->line('Почтовый транспорт: '.config('mail.default'));
        $this->line('Сервер: '.($smtp['host'] ?? '—').':'.($smtp['port'] ?? '—').' ('.($smtp['scheme'] ?? 'smtp').')');
        $this->line('Логин: '.($smtp['username'] ?: '—').', пароль: '.($smtp['password'] ? 'задан' : 'НЕ задан'));
        $this->line('Отправитель: '.(config('stroy.smtp_from') ?: config('mail.from.address') ?: '—'));

        if (! AuthController::mailConfigured()) {
            $this->error('Почта не настроена: заполните STROY_SMTP_HOST и STROY_SMTP_FROM в .env и выполните php artisan config:clear.');

            return self::FAILURE;
        }

        $from = config('stroy.smtp_from') ?: (string) config('mail.from.address');
        try {
            Mail::raw("Это проверка почты «Стройки». Если письмо пришло, восстановление пароля работает.\n",
                fn ($m) => $m->to($this->argument('email'))->from($from)->subject('Проверка почты Стройки'));
        } catch (\Throwable $e) {
            $message = MailDiagnosis::redact($e->getMessage());
            $this->error('Письмо не отправлено.');
            $this->warn('Причина: '.MailDiagnosis::reason($message));
            $this->line('Ответ почтового сервера: '.mb_substr($message, 0, 600));

            return self::FAILURE;
        }

        $this->info('Письмо отправлено на '.$this->argument('email').'. Проверьте ящик и папку «Спам».');

        return self::SUCCESS;
    }
}
