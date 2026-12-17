"""Signature checks for the Colleen proposal, matching the wsg agreement pad."""

import base64
import binascii
from datetime import datetime
from zoneinfo import ZoneInfo

JOHANNESBURG = ZoneInfo("Africa/Johannesburg")
PNG_PREFIX = "data:image/png;base64,"
MAX_SIGNATURE_BYTES = 500_000


class SignError(Exception):
    def __init__(self, message):
        self.message = message
        super().__init__(message)


def signature_png(value):
    text = "".join(value.split()) if isinstance(value, str) else ""
    if not text.startswith(PNG_PREFIX):
        raise SignError("Please sign before confirming.")
    try:
        raw = base64.b64decode(text[len(PNG_PREFIX):], validate=True)
    except binascii.Error as exc:
        raise SignError("Please sign before confirming.") from exc
    if len(raw) > MAX_SIGNATURE_BYTES or not raw.startswith(b"\x89PNG\r\n\x1a\n"):
        raise SignError("Please sign before confirming.")
    return raw


def johannesburg_today(now=None):
    moment = now or datetime.now(JOHANNESBURG)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=JOHANNESBURG)
    return moment.astimezone(JOHANNESBURG).date()
