from django.core.mail.backends import smtp

from .models import SmtpConfig
from .smtp_crypto import decrypt_password


class DbSmtpEmailBackend(smtp.EmailBackend):
    """SMTP backend that prefers the SmtpConfig row, else the EMAIL_* settings.

    Values passed explicitly by the caller still win over the stored row.
    """

    def __init__(self, host=None, port=None, username=None, password=None,
                 use_tls=None, use_ssl=None, fail_silently=False,
                 use_localtime=False, timeout=None, **kwargs):
        config = SmtpConfig.active()
        if config is not None:
            if host is None:
                host = config.host
            if port is None:
                port = config.port
            if username is None:
                username = config.username
            if password is None:
                password = decrypt_password(config.password_encrypted)
            if use_tls is None:
                use_tls = config.use_tls
            if use_ssl is None:
                use_ssl = config.use_ssl
            if timeout is None:
                timeout = config.timeout
        super().__init__(
            host=host, port=port, username=username, password=password,
            use_tls=use_tls, use_ssl=use_ssl, fail_silently=fail_silently,
            use_localtime=use_localtime, timeout=timeout, **kwargs,
        )
