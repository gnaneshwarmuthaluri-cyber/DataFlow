"""Lightweight, anonymous, opt-in telemetry.

Privacy rules:
- Disabled by default. Enabled only by DATAFLOW_TELEMETRY=true or by clicking
  "Allow" on the in-app banner.
- Payload contains only: event name, app version, and a random install id
  (UUID generated locally). No email, IP-derived identity, flow content or PII.
- Failures are swallowed: telemetry must never break the app.
"""
import logging
import uuid

import requests
from flask import current_app

from .extensions import db
from .models import Setting, TelemetryEvent

log = logging.getLogger(__name__)


def _get(key):
    row = db.session.get(Setting, key)
    return row.value if row else None


def _set(key, value):
    row = db.session.get(Setting, key)
    if row is None:
        db.session.add(Setting(key=key, value=value))
    else:
        row.value = value
    db.session.commit()


def install_id():
    value = _get("install_id")
    if not value:
        value = uuid.uuid4().hex
        _set("install_id", value)
    return value


def consent_state():
    """'granted', 'denied' or 'unset'."""
    return _get("telemetry_consent") or "unset"


def set_consent(granted: bool):
    _set("telemetry_consent", "granted" if granted else "denied")


def is_enabled():
    state = consent_state()
    if state == "denied":
        return False  # explicit opt-out always wins
    if state == "granted":
        return True
    return bool(current_app.config.get("DATAFLOW_TELEMETRY"))


def status():
    return {
        "enabled": is_enabled(),
        "consent": consent_state(),
        "env_opt_in": bool(current_app.config.get("DATAFLOW_TELEMETRY")),
        "endpoint": current_app.config.get("DATAFLOW_TELEMETRY_ENDPOINT"),
    }


def send_event(event: str):
    """Send one anonymous event if telemetry is enabled. Returns the payload or None."""
    if not is_enabled():
        return None
    payload = {
        "event": str(event)[:64],
        "app_version": current_app.config["APP_VERSION"],
        "install_id": install_id(),
    }
    endpoint = current_app.config.get("DATAFLOW_TELEMETRY_ENDPOINT") or ""
    if endpoint.startswith("/"):
        # Local reference endpoint: store directly.
        db.session.add(TelemetryEvent(**payload))
        db.session.commit()
        return payload
    try:
        requests.post(endpoint, json=payload, timeout=3)
    except requests.RequestException as exc:  # pragma: no cover - network dependent
        log.debug("telemetry ping failed: %s", exc)
    return payload


def first_run_ping():
    if _get("first_run_ping_sent"):
        return None
    payload = send_event("first_run")
    if payload:
        _set("first_run_ping_sent", "1")
    return payload
