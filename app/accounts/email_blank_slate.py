"""Connector "Email Blank Slate": move everything in an IMAP INBOX into INBOX<delim>old.

The inbox is left empty (a blank new slate) and nothing is deleted: the mail
lives on in the "old" child folder of INBOX. Only messages currently in INBOX
are touched (not Sent, Drafts, Trash or other folders), and "old" is never
moved into itself because it is a different mailbox.

How the IMAP account is given
-----------------------------
The credentials live in the vault and are referenced from the calling agent's
service access (AgentServiceAccess.credential_ref, shown in the console as
"Service access" on the agent page). Never a password in the request and never
the connector has no credential of its own. The reference is resolved server-side by the runner; the resolved
value is either the account password as plain text, or a JSON object
``{"host": "...", "port": 993, "username": "...", "password": "...",
"security": "ssl"}`` describing the whole account. With a plain-text value the
request ``inputs`` must supply ``host`` and ``username`` (``port`` and
``security`` optional). JSON fields win over inputs, so a vaulted account
cannot be redirected by a caller.

Which grant: see select_grant(). Only the authenticated agent's own grants are
ever considered. ``dry_run: true`` reports what would move and changes nothing.

Plain-text IMAP is refused. Hosts that resolve to private, loopback or
link-local addresses are refused unless listed in
settings.EMAIL_BLANK_SLATE_ALLOWED_HOSTS.

Moving: IMAP MOVE (RFC 6851) when the server advertises it. Otherwise
UID COPY of every message, then \\Deleted is set only on the copied UIDs and
they are expunged (UID EXPUNGE when UIDPLUS exists; a plain EXPUNGE is only
used when every message in the inbox has been copied, so only copied mail can
go). If any copy fails nothing is flagged or expunged.

The result only holds counts and the folder name: no subjects, addresses or
credentials. Error messages never contain the password.
"""

import imaplib
import ipaddress
import json
import re
import socket
import ssl

from django.conf import settings

from .connectors import register
from .vault import VaultError, resolve

CONNECTOR_NAME = "Email Blank Slate"
OLD_FOLDER = "old"
BATCH_SIZE = 500
TIMEOUT = 30
SECURITY_MODES = ("ssl", "starttls")


class BlankSlateError(Exception):
    """A failure whose message is safe to show: it never holds a secret."""


# ------------------------------------------------------------------ account

def _clean_port(value, security):
    if value in (None, ""):
        return 993 if security == "ssl" else 143
    try:
        port = int(value)
    except (TypeError, ValueError):
        raise BlankSlateError("port must be a number.") from None
    if not 1 <= port <= 65535:
        raise BlankSlateError("port must be between 1 and 65535.")
    return port


def build_account(credential, inputs):
    """Combine the vaulted credential and the request inputs into an account dict."""
    inputs = inputs if isinstance(inputs, dict) else {}
    if "password" in inputs:
        raise BlankSlateError("Do not send a password. Store the account in the agent's service access (vault reference).")
    account = {k: inputs.get(k) for k in ("host", "port", "username", "security")}
    password = None
    text = (credential or "").strip()
    if text.startswith("{"):
        try:
            blob = json.loads(text)
        except ValueError:
            raise BlankSlateError("The service access credential is not valid JSON.") from None
        if not isinstance(blob, dict):
            raise BlankSlateError("The service access credential must be a JSON object.")
        for key in ("host", "port", "username", "security"):
            if blob.get(key) not in (None, ""):
                account[key] = blob[key]
        password = blob.get("password")
    elif text:
        password = credential
    host = str(account.get("host") or "").strip()
    username = str(account.get("username") or "").strip()
    security = str(account.get("security") or "ssl").strip().lower()
    if not host:
        raise BlankSlateError("host is required.")
    if not username:
        raise BlankSlateError("username is required.")
    if not password:
        raise BlankSlateError("The service access did not provide a password.")
    if security not in SECURITY_MODES:
        raise BlankSlateError("security must be 'ssl' or 'starttls'. Plain-text IMAP is not allowed.")
    return {
        "host": host,
        "port": _clean_port(account.get("port"), security),
        "username": username,
        "password": password,
        "security": security,
    }


def _resolve_addresses(host, port):
    try:
        return {info[4][0] for info in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)}
    except OSError:
        raise BlankSlateError("The IMAP host could not be resolved.") from None


def check_host(host, port):
    allowed = {str(h).strip().lower() for h in getattr(settings, "EMAIL_BLANK_SLATE_ALLOWED_HOSTS", []) or []}
    if host.lower() in allowed:
        return
    for address in _resolve_addresses(host, port):
        ip = ipaddress.ip_address(address.split("%")[0])
        if not ip.is_global:
            raise BlankSlateError("The IMAP host resolves to a non-public address and is not allowed.")


def connect(account):
    """Open and log in. Patched in tests; the only function that touches the network."""
    context = ssl.create_default_context()
    if account["security"] == "ssl":
        conn = imaplib.IMAP4_SSL(account["host"], account["port"], ssl_context=context, timeout=TIMEOUT)
    else:
        conn = imaplib.IMAP4(account["host"], account["port"], timeout=TIMEOUT)
        conn.starttls(ssl_context=context)
    try:
        conn.login(account["username"], account["password"])
    except imaplib.IMAP4.error:
        try:
            conn.shutdown()
        except Exception:
            pass
        raise BlankSlateError("The IMAP server rejected the login.") from None
    return conn


# --------------------------------------------------------------------- imap

def _text(item):
    return item.decode("utf-8", "replace") if isinstance(item, bytes) else str(item)


def _ok(result, what):
    typ, data = result
    if typ != "OK":
        raise BlankSlateError(f"The IMAP server refused {what}.")
    return data


def _quote(name):
    return '"' + name.replace("\\", "\\\\").replace('"', '\\"') + '"'


_LIST_RE = re.compile(r'^\((?P<flags>[^)]*)\)\s+(?P<delim>"(?:[^"\\]|\\.)*"|NIL)\s+(?P<name>.+)$')


def _parse_list_line(line):
    if isinstance(line, tuple):  # literal: (b'(..) "/" {n}', b'name')
        line = _text(line[0]).rsplit(" ", 1)[0] + " " + _quote(_text(line[1]))
    match = _LIST_RE.match(_text(line).strip())
    if not match:
        return None
    delim = match.group("delim")
    delim = None if delim == "NIL" else delim[1:-1].replace('\\"', '"').replace("\\\\", "\\")
    name = match.group("name").strip()
    if name.startswith('"') and name.endswith('"'):
        name = name[1:-1].replace('\\"', '"').replace("\\\\", "\\")
    return match.group("flags"), delim, name


def hierarchy_delimiter(conn):
    """The server's hierarchy delimiter for INBOX (LIST "" "INBOX")."""
    data = _ok(conn.list('""', _quote("INBOX")), "LIST")
    for line in data:
        parsed = _parse_list_line(line) if line else None
        if parsed and parsed[2].upper() == "INBOX" and parsed[1]:
            return parsed[1]
    # Some servers answer NIL for INBOX (flat namespace): ask for the root delimiter.
    data = _ok(conn.list('""', '""'), "LIST")
    for line in data:
        parsed = _parse_list_line(line) if line else None
        if parsed and parsed[1]:
            return parsed[1]
    raise BlankSlateError("The server has no folder hierarchy, so INBOX cannot have an 'old' subfolder.")


def folder_exists(conn, folder):
    data = _ok(conn.list('""', _quote(folder)), "LIST")
    for line in data:
        parsed = _parse_list_line(line) if line else None
        if parsed and parsed[2] == folder:
            return True
    return False


def ensure_folder(conn, folder):
    """Create folder if missing. Returns True if it was created."""
    if folder_exists(conn, folder):
        return False
    _ok(conn.create(_quote(folder)), "creating the old folder")
    try:
        conn.subscribe(_quote(folder))  # best effort, so clients show it
    except imaplib.IMAP4.error:
        pass
    return True


def _capabilities(conn):
    typ, data = conn.capability()
    words = " ".join(_text(d) for d in (data or []) if d).upper().split()
    return set(words)


def _inbox_uids(conn, readonly):
    _ok(conn.select("INBOX", readonly=readonly), "selecting INBOX")
    data = _ok(conn.uid("SEARCH", None, "ALL"), "searching INBOX")
    return [u for u in (data[0] or b"").split() if u] if data else []


def _batches(items, size):
    for i in range(0, len(items), size):
        yield b",".join(items[i : i + size]).decode("ascii")


def _move_with_move(conn, uids, folder):
    for batch in _batches(uids, BATCH_SIZE):
        _ok(conn.uid("MOVE", batch, _quote(folder)), "MOVE")


def _move_with_copy(conn, uids, folder, caps):
    batches = list(_batches(uids, BATCH_SIZE))
    # Copy everything first; flag and expunge only once every copy succeeded.
    for batch in batches:
        _ok(conn.uid("COPY", batch, _quote(folder)), "COPY")
    for batch in batches:
        _ok(conn.uid("STORE", batch, "+FLAGS.SILENT", r"(\Deleted)"), "flagging copied mail")
    if "UIDPLUS" in caps:
        for batch in batches:
            _ok(conn.uid("EXPUNGE", batch), "UID EXPUNGE")
    else:
        # Every message that was in INBOX has been copied, so a plain EXPUNGE
        # can only remove copied mail (plus mail already flagged \Deleted, which was copied too).
        _ok(conn.expunge(), "EXPUNGE")


def blank_slate(conn, dry_run=False):
    """Move all of INBOX into INBOX<delim>old. Returns a counts-only result."""
    delimiter = hierarchy_delimiter(conn)
    folder = f"INBOX{delimiter}{OLD_FOLDER}"
    uids = _inbox_uids(conn, readonly=dry_run)
    result = {"folder": folder, "delimiter": delimiter, "found": len(uids), "dry_run": bool(dry_run)}
    if dry_run:
        result.update(moved=0, method=None, created_folder=False, inbox_remaining=len(uids))
        return result
    created = ensure_folder(conn, folder)
    method = None
    if uids:
        caps = _capabilities(conn)
        if "MOVE" in caps:
            method = "MOVE"
            _move_with_move(conn, uids, folder)
        else:
            method = "COPY+EXPUNGE"
            _move_with_copy(conn, uids, folder, caps)
    remaining = len(_inbox_uids(conn, readonly=True))
    result.update(moved=len(uids), method=method, created_folder=created, inbox_remaining=remaining)
    return result


# ------------------------------------------------------------ service access

MAIL_SERVICE_WORDS = ("imap", "email", "e-mail", "mail")


def mail_candidates(agent):
    """The agent's own service accesses whose service name mentions imap/email/mail."""
    from .models import AgentServiceAccess

    return [
        g
        for g in AgentServiceAccess.objects.select_related("service").filter(agent=agent)
        if any(word in g.service.name.lower() for word in MAIL_SERVICE_WORDS)
    ]


def select_grant(agent, inputs):
    """Pick the AgentServiceAccess row holding the IMAP account. Raises RunError.

    * ``service_access_id`` in inputs: that grant, only if it belongs to ``agent``.
    * else ``service`` (service name, case-insensitive): the agent's grants for
      it; more than one (e.g. one per company) is ambiguous.
    * else: the agent's grants whose service name mentions imap/email/mail;
      exactly one is used.
    Missing or ambiguous: fail, nothing is moved. Another agent's grant is
    never visible: it reads as "not found".
    """
    from .models import AgentServiceAccess
    from .runner import RunError

    grants = AgentServiceAccess.objects.select_related("service").filter(agent=agent)
    access_id = inputs.get("service_access_id")
    service = str(inputs.get("service") or "").strip()
    if access_id:
        try:
            grant = grants.filter(pk=access_id).first()
        except (ValueError, TypeError, Exception) as exc:  # malformed UUID
            if exc.__class__.__name__ not in ("ValidationError", "ValueError", "TypeError"):
                raise
            grant = None
        if grant is None:
            raise RunError("No such service access for this agent.", 404)
        return grant
    if service:
        matches = list(grants.filter(service__name__iexact=service))
        if not matches:
            raise RunError(f'This agent has no service access for "{service}".', 404)
        if len(matches) > 1:
            raise RunError(
                f'This agent has {len(matches)} service accesses for "{service}"; send service_access_id to choose one.',
                409,
            )
        return matches[0]
    matches = mail_candidates(agent)
    if not matches:
        raise RunError("This agent has no email/IMAP service access. Grant one, or send service or service_access_id.", 404)
    if len(matches) > 1:
        raise RunError(
            "This agent has more than one email/IMAP service access; send service_access_id to choose one.", 409
        )
    return matches[0]


# ------------------------------------------------------------------ handler

@register(CONNECTOR_NAME)
def email_blank_slate(*, connector, credential, inputs, idempotency_key):
    account = build_account(credential, inputs)
    dry_run = bool((inputs or {}).get("dry_run"))
    check_host(account["host"], account["port"])
    conn = None
    try:
        conn = connect(account)
        return blank_slate(conn, dry_run=dry_run)
    except BlankSlateError:
        raise
    except (imaplib.IMAP4.error, OSError, ssl.SSLError) as exc:
        # Never echo the library message: it can include server text.
        raise BlankSlateError(f"IMAP error ({type(exc).__name__}).") from None
    except Exception as exc:
        raise BlankSlateError(f"Unexpected error ({type(exc).__name__}).") from None
    finally:
        if conn is not None:
            try:
                conn.logout()
            except Exception:
                pass


# The runner resolves this grant's credential_ref (vault reference) and passes it as ``credential``.
email_blank_slate.select_service_access = select_grant
