"""Fernet encryption for the SMTP password stored in SmtpConfig."""
import logging
import os

from cryptography.fernet import Fernet, InvalidToken

logger = logging.getLogger(__name__)

KEY_ENV = "SMTP_CONFIG_ENCRYPTION_KEY"


class EncryptionUnavailable(Exception):
    """The encryption key is missing or not a valid Fernet key."""


def _fernet():
    key = os.environ.get(KEY_ENV, "").strip()
    if not key:
        raise EncryptionUnavailable("encryption key not configured")
    try:
        return Fernet(key.encode())
    except (ValueError, TypeError):
        raise EncryptionUnavailable("encryption key is not a valid Fernet key") from None


def encrypt_password(plaintext):
    if not plaintext:
        return ""
    return _fernet().encrypt(plaintext.encode()).decode()


def decrypt_password(token):
    """Return the plaintext, or '' if empty, undecryptable or no key."""
    if not token:
        return ""
    try:
        return _fernet().decrypt(token.encode()).decode()
    except EncryptionUnavailable:
        logger.warning("SMTP password cannot be decrypted: %s is unavailable", KEY_ENV)
    except InvalidToken:
        logger.warning("SMTP password cannot be decrypted: stored value does not match the key")
    return ""
