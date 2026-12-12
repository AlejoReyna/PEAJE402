"""Configuración del agente en ~/.peaje402/config.toml (o $PEAJE402_HOME)."""
from __future__ import annotations

import json
import os
import re
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - Python 3.10
    import tomli as tomllib  # type: ignore


def home() -> Path:
    return Path(os.environ.get("PEAJE402_HOME") or Path.home() / ".peaje402")


@dataclass
class Config:
    api_url: str
    agent_key: str
    phone: str = ""            # enmascarado, solo para mostrar
    max_article: str = "10.00"
    pocket: str = "50.00"
    daily_cap: str = "200.00"
    pending: dict = field(default_factory=dict)  # site_id -> {request_id, poll, created}

    def save(self, path: Path | None = None) -> Path:
        path = path or home() / "config.toml"
        path.parent.mkdir(parents=True, exist_ok=True)
        data = asdict(self)
        data.pop("pending")
        lines = ["# Peaje 402: llave de tu agente. Trátala como una contraseña."]
        for key, value in data.items():
            lines.append(f'{key} = "{_escape(str(value))}"')
        tmp = path.with_suffix(".tmp")
        tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
        os.chmod(tmp, 0o600)
        tmp.replace(path)
        return path

    # Solicitudes de recarga pendientes: para no mandar dos pushes por el mismo sitio.
    def remember_pending(self, site_id: str, request: dict) -> None:
        state = _load_state()
        state[site_id] = {"request_id": request["request_id"], "poll": request.get("poll"), "created": time.time()}
        _save_state(state)

    def pending_for(self, site_id: str, max_age: float = 360) -> dict | None:
        item = _load_state().get(site_id)
        if item and time.time() - item.get("created", 0) < max_age:
            return item
        return None

    def forget_pending(self, site_id: str) -> None:
        state = _load_state()
        if state.pop(site_id, None) is not None:
            _save_state(state)


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _load_state() -> dict:
    try:
        return json.loads((home() / "pending.json").read_text())
    except (OSError, ValueError):
        return {}


def _save_state(state: dict) -> None:
    path = home() / "pending.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state))


class NotConfigured(Exception):
    pass


def load_config(path: Path | None = None) -> Config:
    path = path or home() / "config.toml"
    env_key, env_api = os.environ.get("PEAJE402_AGENT_KEY"), os.environ.get("PEAJE402_API_URL")
    if env_key and env_api:
        return Config(api_url=env_api, agent_key=env_key)
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise NotConfigured("Falta configurar Peaje 402. Corre: peaje402 init --celular TU_CELULAR --api URL_DEL_BACKEND") from None
    known = {k: str(v) for k, v in data.items() if k in Config.__dataclass_fields__ and k != "pending"}
    if not known.get("agent_key") or not known.get("api_url"):
        raise NotConfigured("config.toml incompleto: falta agent_key o api_url")
    return Config(**known)


PHONE = re.compile(r"^[0-9]{10}$")
