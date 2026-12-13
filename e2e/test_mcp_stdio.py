"""Prueba el servidor MCP real de Peaje 402 por su transporte stdio oficial.

Lanza `peaje402 mcp` como subproceso con PEAJE402_HOME aislado (sin tocar ~/.peaje402 ni
configuraciones globales), se conecta con el cliente oficial de MCP y llama a las herramientas
reales `peaje_fetch` y `peaje_saldo` contra el WordPress real local.
"""
from __future__ import annotations

import asyncio
import json
import secrets
import os
import sys
import urllib.request
from pathlib import Path

import pytest


def _demo_env(name: str) -> str:
    """Lee credenciales sintéticas locales de .demo-state/demo.env (generadas por make demo)."""
    if os.environ.get(name):
        return os.environ[name]
    env_file = Path(__file__).resolve().parents[1] / ".demo-state" / "demo.env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            if line.startswith(name + "="):
                return line.split("=", 1)[1].strip()
    return ""


ROOT = Path(__file__).resolve().parents[1]
CATALOG_PATH = ROOT / ".demo-state" / "catalog.json"
SIM_TOKEN = _demo_env("PEAJE402_SIM_TOKEN")


def _http_json(method: str, url: str, body: dict | None = None, headers: dict | None = None):
    raw = json.dumps(body).encode() if body is not None else None
    hdrs = {"Accept": "application/json", **(headers or {})}
    if raw is not None:
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=raw, method=method, headers=hdrs)
    with urllib.request.urlopen(req, timeout=10) as r:
        return r.status, json.loads(r.read() or b"{}")


def test_mcp_stdio_client_invokes_real_tools_against_wordpress(tmp_path):
    mcp = pytest.importorskip("mcp")
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    if not CATALOG_PATH.is_file():
        pytest.fail("Falta .demo-state/catalog.json: ejecuta `make demo` antes de la suite completa.")

    catalog = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    api = catalog["api_public_url"]
    site_id = catalog["site_id"]
    art_a = catalog["articles"]["A"]
    art_c = catalog["articles"]["C"]

    # 1. Crear un agente aislado en el backend real y precargar $10 vía webhook firmado
    st, ag = _http_json(
        "POST",
        f"{api}/agents",
        {"phone": "55" + str(secrets.randbelow(10**8)).zfill(8), "max_article": "5.00", "max_topup": "10.00", "max_balance": "10.00", "daily_cap": "10.00"},
    )
    assert st == 201
    st_req, req_data = _http_json(
        "POST",
        f"{api}/agents/request",
        {"site_id": site_id, "amount": "10.00"},
        headers={"Authorization": "Bearer " + ag["agent_key"]},
    )
    assert st_req == 202
    st_sim, sim_out = _http_json(
        "POST",
        f"{api}/_sim/request/{req_data['request_id']}/approve-webhook",
        headers={"X-Peaje-Sim-Token": SIM_TOKEN},
    )
    assert st_sim == 200 and sim_out.get("credited") is True

    # 2. Guardar configuración en un PEAJE402_HOME temporal completamente aislado
    isolated_home = tmp_path / "mcp-home"
    sys.path.insert(0, str(ROOT / "agent"))
    from peaje402.config import Config

    Config(
        api_url=api,
        agent_key=ag["agent_key"],
        phone=ag["phone"],
        max_article="5.00",
        pocket="10.00",
        max_balance="10.00",
        daily_cap="10.00",
        allowed_origins=(catalog["wp_url"],),
        allowed_sites=(site_id,),
        allow_insecure_local=True,  # stack local de la demo (loopback)
    ).save(isolated_home / "config.toml")

    # 3. Invocar el servidor real `peaje402 mcp` por transporte stdio
    async def run_mcp():
        env = dict(os.environ, PEAJE402_HOME=str(isolated_home))
        env.pop("PEAJE402_AGENT_KEY", None)
        env.pop("PEAJE402_API_URL", None)
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "peaje402.cli", "mcp"],
            env=env,
        )
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = await session.list_tools()
                names = {t.name for t in tools.tools}
                assert {"peaje_fetch", "peaje_saldo"}.issubset(names)

                # Leer saldo inicial ($10.00)
                saldo_before = await session.call_tool("peaje_saldo", {})
                text_before = "\n".join(c.text for c in saldo_before.content if hasattr(c, "text"))
                assert "$10.00" in text_before

                # Comprar Artículo A ($5.00) desde WordPress real
                fetch_a = await session.call_tool("peaje_fetch", {"url": art_a["url"]})
                text_a = "\n".join(c.text for c in fetch_a.content if hasattr(c, "text"))
                assert "Cobrado $5.00 MXN" in text_a
                assert "Sabores y Galerías de Barrio Antiguo" in text_a
                assert "INICIO DATOS DEL ARTÍCULO" in text_a

                # Releer Artículo A ($0.00)
                reread_a = await session.call_tool("peaje_fetch", {"url": art_a["url"]})
                text_re = "\n".join(c.text for c in reread_a.content if hasattr(c, "text"))
                assert "Ya lo habías pagado" in text_re

                # Intentar Artículo C ($8.00) -> rechazado por tope de $5.00
                fetch_c = await session.call_tool("peaje_fetch", {"url": art_c["url"]})
                text_c = "\n".join(c.text for c in fetch_c.content if hasattr(c, "text"))
                assert "No leí el artículo" in text_c and "$8.00" in text_c

                # Verificar saldo restante ($5.00)
                saldo_after = await session.call_tool("peaje_saldo", {})
                text_after = "\n".join(c.text for c in saldo_after.content if hasattr(c, "text"))
                assert "$5.00" in text_after

    asyncio.run(run_mcp())
