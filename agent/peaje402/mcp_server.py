"""Servidor MCP de Peaje 402: herramientas peaje_fetch y peaje_saldo.

  claude mcp add peaje -- peaje402 mcp
"""
from __future__ import annotations

import asyncio

from . import engine
from .config import NotConfigured

INSTRUCTIONS = (
    "Usa peaje_fetch para leer artículos de sitios que cobran con Peaje 402 (responden HTTP 402). "
    "Si hace falta recargar, le llega un push CoDi al celular del usuario: dile que lo apruebe en su app bancaria. "
    "Nunca pagas más que los topes que el usuario configuró."
)


def _server_class():
    try:
        from mcp.server.mcpserver import MCPServer  # mcp >= 2

        return MCPServer
    except ImportError:
        from mcp.server.fastmcp import FastMCP  # mcp 1.x

        return FastMCP


def fetch_text(url: str, max_price: str | None = None, notify=None) -> str:
    """Lógica de peaje_fetch, separada para probarla sin MCP."""
    try:
        result = engine.Peaje(on_wait=notify or (lambda msg: None)).get(url, max_price=max_price or None)
    except NotConfigured as exc:
        return f"Peaje 402 no está configurado: {exc}"
    except engine.PeajeError as exc:
        return f"No leí el artículo: {exc}"
    return f"[Peaje 402] {result.summary()}\n\n{result.text}"


def saldo_text() -> str:
    try:
        data = engine.Peaje().balance()
    except (NotConfigured, engine.PeajeError) as exc:
        return f"No pude leer el saldo: {exc}"
    lines = [f"Gastado hoy ${data['today_spent']} de ${data['limits']['daily_cap']}. "
             f"Tope por artículo ${data['limits']['max_article']}, bolsillo por sitio ${data['limits']['pocket']}."]
    lines += [f"- {p.get('site') or p['site_id']}: ${p['balance']}" for p in data["pockets"]] or ["Sin bolsillos todavía."]
    return "\n".join(lines)


def build():
    server = _server_class()("peaje402", instructions=INSTRUCTIONS)

    @server.tool()
    async def peaje_fetch(url: str, max_price: str | None = None) -> str:
        """Lee un artículo y, si el sitio responde 402 con Peaje 402, lo paga desde el bolsillo prepagado.

        Si el bolsillo de ese sitio está vacío, manda un push CoDi al celular del usuario y espera
        hasta ~6 minutos a que lo apruebe. max_price (MXN, opcional) baja el tope por artículo.
        """
        return await asyncio.to_thread(fetch_text, url, max_price)

    @server.tool()
    async def peaje_saldo() -> str:
        """Muestra los bolsillos por sitio, lo gastado hoy y los topes del agente."""
        return await asyncio.to_thread(saldo_text)

    return server


def serve() -> None:
    build().run()
