"""Outgoing email through any SMTP provider. If SMTP is not configured, messages are logged instead."""
import logging
import smtplib
import ssl
from email.message import EmailMessage

log = logging.getLogger("garrison.mail")


def send(config, to, subject, body, attachments=()):
    """attachments: iterable of (filename, bytes, 'type/subtype'). Returns True if sent."""
    if not config.smtp_configured:
        log.warning("SMTP not configured; email not sent. To: %s | Subject: %s\n%s", to, subject, body)
        return False
    msg = EmailMessage()
    msg["From"] = config.MAIL_FROM
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)
    for filename, data, mime in attachments:
        maintype, subtype = mime.split("/", 1)
        msg.add_attachment(data, maintype=maintype, subtype=subtype, filename=filename)
    ctx = ssl.create_default_context()
    if int(config.SMTP_PORT) == 465:
        with smtplib.SMTP_SSL(config.SMTP_HOST, config.SMTP_PORT, context=ctx, timeout=30) as s:
            if config.SMTP_USER:
                s.login(config.SMTP_USER, config.SMTP_PASSWORD)
            s.send_message(msg)
    else:
        with smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=30) as s:
            s.starttls(context=ctx)
            if config.SMTP_USER:
                s.login(config.SMTP_USER, config.SMTP_PASSWORD)
            s.send_message(msg)
    return True
