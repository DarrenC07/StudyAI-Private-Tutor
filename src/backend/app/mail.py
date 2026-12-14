"""Sending email: confirmation links for new email + password accounts, and password-reset links.

Works with any SMTP service (Gmail with an app password, Brevo, Resend, Mailgun, SendGrid, Amazon SES...).
Nothing is sent until SMTP_HOST is set; the app then treats email as unavailable (see auth.py)."""
import logging
import smtplib
import ssl
from email.message import EmailMessage

from .config import Settings

log = logging.getLogger("studyai.mail")

# Every message sent, newest last. Only filled when SMTP_HOST is "test" (the test suite reads the links from it).
outbox: list[EmailMessage] = []


def available(s: Settings) -> bool:
    return bool(s.smtp_host.strip())


def send(s: Settings, to: str, subject: str, body: str) -> None:
    msg = EmailMessage()
    msg["From"] = s.smtp_from.strip() or s.smtp_user.strip()
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)
    if s.smtp_host == "test":
        outbox.append(msg)
        return
    port = s.smtp_port
    context = ssl.create_default_context()
    try:
        if port == 465:  # implicit TLS
            with smtplib.SMTP_SSL(s.smtp_host, port, context=context, timeout=20) as smtp:
                _login_and_send(smtp, s, msg)
        else:  # 587 / 25: upgrade with STARTTLS
            with smtplib.SMTP(s.smtp_host, port, timeout=20) as smtp:
                smtp.starttls(context=context)
                _login_and_send(smtp, s, msg)
    except (smtplib.SMTPException, OSError) as e:
        log.error("Couldn't send email to %s: %s", to, e)
        raise


def _login_and_send(smtp: smtplib.SMTP, s: Settings, msg: EmailMessage) -> None:
    if s.smtp_user:
        smtp.login(s.smtp_user, s.smtp_password)
    smtp.send_message(msg)
