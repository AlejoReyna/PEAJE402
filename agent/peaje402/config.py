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


def _parse_csv(value: object) -> tuple[str, ...]:
    if not value:
        return ()
    if isinstance(value, (list, tuple)):
        return tuple(str(x).strip().rstrip("/") for x in value if str(x).strip())
    return tuple(item.strip().rstrip("/") for item in str(value).split(",") if item.strip())


@dataclass
class Config:
    api_url: str
    agent_key: str
    phone: str = ""            # enmascarado, solo para mostrar
    max_article: str = "5.00"
    pocket: str = "10.00"
    max_balance: str = ""
    daily_cap: str = "10.00"
    allowed_origins: tuple[str, ...] = ()
    allowed_sites: tuple[str, ...] = ()
    allow_insecure_local: bool = False
    pending: dict = field(default_factory=dict)  # site_id -> {request_id, poll, created}

    def __post_init__(self) -> None:
        self.allowed_origins = _parse_csv(self.allowed_origins)
        self.allowed_sites = _parse_csv(self.allowed_sites)
        if isinstance(self.allow_insecure_local, str):
            self.allow_insecure_local = self.allow_insecure_local.lower() in ("1", "true", "yes")
        if not self.max_balance:
            self.max_balance = self.pocket

    def save(self, path: Path | None = None) -> Path:
        path = path or home() / "config.toml"
        path.parent.mkdir(parents=True, exist_ok=True)
        data = asdict(self)
        data.pop("pending")
        lines = ["# Peaje 402: llave de tu agente. Trátala como una contraseña."]
        for key, value in data.items():
            if isinstance(value, tuple):
                rendered = ",".join(value)
                lines.append(f'{key} = "{_escape(rendered)}"')
            elif isinstance(value, bool):
                lines.append(f'{key} = "{str(value).lower()}"')
            else:
                lines.append(f'{key} = "{_escape(str(value))}"')
        _write_private(path, "\n".join(lines) + "\n")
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
    _write_private(path, json.dumps(state))


class NotConfigured(Exception):
    pass


def load_config(path: Path | None = None) -> Config:
    path = path or home() / "config.toml"
    env_key, env_api = os.environ.get("PEAJE402_AGENT_KEY"), os.environ.get("PEAJE402_API_URL")
    if env_key and env_api:
        return Config(
            api_url=env_api,
            agent_key=env_key,
            max_article=os.environ.get("PEAJE402_MAX_ARTICLE", "5.00"),
            pocket=os.environ.get("PEAJE402_POCKET", "10.00"),
            max_balance=os.environ.get("PEAJE402_MAX_BALANCE", ""),
            daily_cap=os.environ.get("PEAJE402_DAILY_CAP", "10.00"),
            allowed_origins=_parse_csv(os.environ.get("PEAJE402_ALLOWED_ORIGINS", "")),
            allowed_sites=_parse_csv(os.environ.get("PEAJE402_ALLOWED_SITES", "")),
            allow_insecure_local=os.environ.get("PEAJE402_ALLOW_INSECURE_LOCAL", "") in ("1", "true", "yes"),
        )
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise NotConfigured("Falta configurar Peaje 402. Corre: peaje402 init --celular TU_CELULAR --api URL_DEL_BACKEND") from None
    known = {k: str(v) for k, v in data.items() if k in Config.__dataclass_fields__ and k != "pending"}
    if not known.get("agent_key") or not known.get("api_url"):
        raise NotConfigured("config.toml incompleto: falta agent_key o api_url")
    return Config(**known)


PHONE = re.compile(r"^[0-9]{10}$")


def _write_private(path: Path, text: str) -> None:
    """Escribe con permisos 0600 desde la creación (nunca existe una copia legible por otros)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
