"""Отправка писем (сброс пароля). Без настроенной почты (STROY_SMTP_HOST) всё молча выключено."""
import logging
import smtplib
from email.message import EmailMessage

from . import config

log = logging.getLogger("stroy.mail")


def configured() -> bool:
    return bool(config.SMTP_HOST and config.SMTP_FROM)


def send(to: str, subject: str, body: str) -> bool:
    if not configured():
        return False
    message = EmailMessage()
    message["From"] = config.SMTP_FROM
    message["To"] = to
    message["Subject"] = subject
    message.set_content(body)
    try:
        if config.SMTP_PORT == 465:
            server = smtplib.SMTP_SSL(config.SMTP_HOST, config.SMTP_PORT, timeout=15)
        else:
            server = smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=15)
            server.starttls()
        with server:
            if config.SMTP_USER:
                server.login(config.SMTP_USER, config.SMTP_PASS)
            server.send_message(message)
        return True
    except Exception as exc:  # пароль и адрес сервера в журнал не пишем
        log.warning("mail send failed: %s", type(exc).__name__)
        return False


# Подменяется в тестах.
sender = send
