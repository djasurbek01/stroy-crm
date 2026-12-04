<?php

namespace App\Support;

use Throwable;

/**
 * Понятное объяснение, почему письмо не ушло. Пароль почты в текст не попадает никогда.
 */
class MailDiagnosis
{
    /** Причина по-русски и сам ответ почтового сервера (без пароля). */
    public static function explain(Throwable $error): string
    {
        $message = self::redact($error->getMessage());

        return self::reason($message).' | '.mb_substr($message, 0, 400);
    }

    public static function reason(string $message): string
    {
        $text = mb_strtolower($message);

        return match (true) {
            str_contains($text, 'connection could not be established'), str_contains($text, 'timed out'), str_contains($text, 'unable to connect'),
            str_contains($text, 'connection refused'), str_contains($text, 'network is unreachable') => 'Нет соединения с почтовым сервером: хостинг, скорее всего, закрыл исходящий порт SMTP (465/587) или неверен адрес STROY_SMTP_HOST',
            str_contains($text, 'getaddrinfo'), str_contains($text, 'name or service not known'), str_contains($text, 'no such host') => 'Не найден адрес почтового сервера: проверьте STROY_SMTP_HOST',
            str_contains($text, 'certificate'), str_contains($text, 'ssl'), str_contains($text, 'tls') => 'Ошибка шифрования: для порта 465 нужен SSL, для 587 — STARTTLS; проверьте пару хост/порт',
            str_contains($text, '535'), str_contains($text, 'authenticat'), str_contains($text, 'invalid user'), str_contains($text, 'password') => 'Почтовый сервер не принял логин или пароль: нужен пароль приложения (не обычный пароль) и полный адрес ящика в STROY_SMTP_USER',
            str_contains($text, 'spam'), str_contains($text, '554') => 'Почтовый сервер принял письмо за спам и не отправил его. Если повторяется — подключите почту на своём домене (с SPF и DKIM)',
            str_contains($text, '553'), str_contains($text, '550'), str_contains($text, 'sender'), str_contains($text, 'from') => 'Почтовый сервер не разрешает отправку от этого адреса: STROY_SMTP_FROM должен совпадать со STROY_SMTP_USER',
            default => 'Почтовый сервер отказал в отправке',
        };
    }

    /** Убирает пароли почты из текста ошибки. */
    public static function redact(string $message): string
    {
        foreach (array_filter([config('stroy.smtp_pass'), config('mail.mailers.smtp.password')]) as $secret) {
            $message = str_replace((string) $secret, '***', $message);
        }

        return $message;
    }
}
