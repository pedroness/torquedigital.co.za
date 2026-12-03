"""Connector handlers: the code behind our proprietary tools (OCR, video flow ...).

A handler is a callable(*, connector, credential, inputs, idempotency_key)
returning a JSON-serialisable result. Register handlers by connector name,
either with @register("OCR") in code or with settings.AGENT_CONNECTOR_HANDLERS
= {"OCR": "dotted.path.to.callable"}.

Connectors have no credential of their own. A handler gets ``credential=None``
unless it declares a ``select_service_access(agent, inputs)`` attribute that
returns one of the calling agent's AgentServiceAccess rows; the runner then
resolves that row's credential_ref from the vault server-side and passes the
value as ``credential``. It must not be returned, logged or stored.
"""

from django.conf import settings
from django.utils.module_loading import import_string

_REGISTRY = {}


class ConnectorUnavailable(Exception):
    pass


def register(name):
    def decorator(func):
        _REGISTRY[name.strip().lower()] = func
        return func

    return decorator


def unregister(name):
    _REGISTRY.pop(name.strip().lower(), None)


def get_handler(connector):
    key = connector.name.strip().lower()
    configured = {
        str(k).strip().lower(): v for k, v in (getattr(settings, "AGENT_CONNECTOR_HANDLERS", {}) or {}).items()
    }
    if key in configured:
        return import_string(configured[key])
    if key in _REGISTRY:
        return _REGISTRY[key]
    raise ConnectorUnavailable(f"No handler is registered for connector {connector.name}.")
