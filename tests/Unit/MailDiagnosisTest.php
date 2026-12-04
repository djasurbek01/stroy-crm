<?php

namespace Tests\Unit;

use App\Support\MailDiagnosis;
use RuntimeException;
use Tests\TestCase;

/** Причина сбоя почты понятна по журналу, а пароль туда не попадает. */
class MailDiagnosisTest extends TestCase
{
    public function test_explains_common_smtp_failures(): void
    {
        $this->assertStringContainsString('закрыл исходящий порт', MailDiagnosis::reason('Connection could not be established with host "ssl://smtp.yandex.ru:465": Connection timed out'));
        $this->assertStringContainsString('пароль приложения', MailDiagnosis::reason('Expected response code "235" but got code "535", with message "535 5.7.8 Error: authentication failed"'));
        $this->assertStringContainsString('STROY_SMTP_FROM', MailDiagnosis::reason('Expected response code "250" but got code "553", with message "553 5.7.1 Sender address rejected"'));
    }

    public function test_password_never_reaches_the_log(): void
    {
        config(['stroy.smtp_pass' => 'S3cret-App-Pass']);
        $line = MailDiagnosis::explain(new RuntimeException('Failed to authenticate: password "S3cret-App-Pass" rejected (535)'));

        $this->assertStringNotContainsString('S3cret-App-Pass', $line);
        $this->assertStringContainsString('***', $line);
    }
}
