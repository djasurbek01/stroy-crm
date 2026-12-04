<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light">
<title>Код подтверждения</title>
</head>
<body style="margin:0;padding:0;background:#f4f1ec;font-family:-apple-system,'Segoe UI',Roboto,Arial,sans-serif;color:#1f2937;">
<div style="display:none;max-height:0;overflow:hidden;">Ваш код подтверждения: {{ $code }}. Действителен 1 час.</div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f4f1ec;">
<tr><td align="center" style="padding:32px 16px;">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:480px;background:#ffffff;border-radius:16px;overflow:hidden;box-shadow:0 2px 8px rgba(0,0,0,0.06);">
        <tr><td style="background:#f59e0b;background-image:linear-gradient(135deg,#fbbf24,#f59e0b,#ea580c);padding:24px 32px;">
            <table role="presentation" cellpadding="0" cellspacing="0"><tr>
                <td style="width:40px;height:40px;background:#ffffff;border-radius:10px;text-align:center;vertical-align:middle;font-size:22px;font-weight:700;color:#ea580c;">С</td>
                <td style="padding-left:12px;font-size:20px;font-weight:700;color:#ffffff;">Стройка</td>
            </tr></table>
        </td></tr>
        <tr><td style="padding:32px 32px 8px;">
            <p style="margin:0 0 16px;font-size:18px;font-weight:600;">Здравствуйте, {{ $name }}!</p>
            <p style="margin:0 0 24px;font-size:15px;line-height:1.5;color:#4b5563;">Вы запросили восстановление доступа. Введите этот код в приложении «Стройка» или на сайте:</p>
        </td></tr>
        <tr><td align="center" style="padding:0 32px;">
            <div style="background:#fff7ed;border:1px solid #fed7aa;border-radius:12px;padding:20px 12px 20px 22px;font-size:36px;font-weight:700;letter-spacing:10px;color:#c2410c;font-family:'SF Mono',Consolas,'Courier New',monospace;">{{ $code }}</div>
            <p style="margin:12px 0 0;font-size:13px;color:#6b7280;">Код действителен 1 час</p>
        </td></tr>
        <tr><td style="padding:28px 32px 32px;">
            <p style="margin:0;padding:14px 16px;background:#f9fafb;border-radius:10px;font-size:13px;line-height:1.5;color:#6b7280;">Если вы не запрашивали код, просто проигнорируйте это письмо — ваш пароль останется прежним. Никому не сообщайте этот код.</p>
        </td></tr>
    </table>
    <p style="margin:20px 0 0;font-size:12px;color:#9ca3af;">Команда «Стройка» · письмо отправлено автоматически, отвечать на него не нужно</p>
</td></tr>
</table>
</body>
</html>
