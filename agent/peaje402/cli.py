"""peaje402 init | precio URL | get URL | saldo | mcp"""
from __future__ import annotations

import argparse
import json
import re
import sys

from . import engine
from .config import PHONE, Config, NotConfigured, load_config


def _init(args) -> int:
    phone = re.sub(r"\D", "", args.celular)[-10:]
    if not PHONE.match(phone):
        print("El celular debe tener 10 dígitos.", file=sys.stderr)
        return 2
    api = args.api.rstrip("/")
    try:
        engine.validate_url(api, allow_insecure_local=args.allow_insecure_local, require_allowed_origin=False)
    except engine.DestinationNotAllowed as exc:
        print(str(exc), file=sys.stderr)
        return 2
    body = {
        "phone": phone,
        "max_article": args.tope_articulo,
        "max_topup": args.bolsillo,
        "max_balance": args.saldo_maximo or args.bolsillo,
        "daily_cap": args.tope_dia,
    }
    resp = engine._http(
        "POST",
        api + "/agents",
        {"Content-Type": "application/json", "Accept": "application/json", "User-Agent": engine.USER_AGENT},
        json.dumps(body).encode(),
        allow_insecure_local=args.allow_insecure_local,
        require_allowed_origin=False,
    )
    data = resp.json()
    if resp.status != 201:
        print("No pude dar de alta el agente: " + str(data.get("message", resp.status)), file=sys.stderr)
        return 1
    limits = data["limits"]
    path = Config(
        api_url=api,
        agent_key=data["agent_key"],
        phone=data["phone"],
        max_article=limits["max_article"],
        pocket=limits["pocket"],
        max_balance=limits.get("max_balance", limits["pocket"]),
        daily_cap=limits["daily_cap"],
        allowed_origins=tuple(args.origen_permitido or ()),
        allowed_sites=tuple(args.sitio_permitido or ()),
        allow_insecure_local=args.allow_insecure_local,
    ).save()
    print(f"Listo. Guardé tu llave de agente en {path}.")
    print(
        f"Topes: ${limits['max_article']} por artículo, ${limits['pocket']} por recarga, "
        f"${limits.get('max_balance', limits['pocket'])} de saldo máximo, ${limits['daily_cap']} al día."
    )
    print("La primera vez que leas un sitio te llegará un push CoDi a tu celular para cargar el bolsillo de ese sitio.")
    print("Para Claude Code: claude mcp add peaje -- peaje402 mcp")
    return 0


def _get(args) -> int:
    peaje = engine.Peaje(on_wait=lambda msg: print("⏳ " + msg, file=sys.stderr))
    try:
        result = peaje.get(args.url, max_price=args.max_price, accept="application/json" if args.json else "text/markdown")
    except engine.PeajeError as exc:
        print("✋ " + str(exc), file=sys.stderr)
        return 1
    print("✅ " + result.summary(), file=sys.stderr)
    sys.stdout.write(result.text if result.text.endswith("\n") else result.text + "\n")
    return 0


def _precio(args) -> int:
    try:
        q = engine.Peaje().quote(args.url)
    except engine.PeajeError as exc:
        print("✋ " + str(exc), file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(q, ensure_ascii=False, indent=2))
    else:
        print(("✅ " if q.get("within_limit") else "✋ ") + q["message"])
    return 0


def _saldo(args) -> int:
    try:
        data = engine.Peaje().balance()
    except engine.PeajeError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(f"Celular {data['phone']} · gastado hoy ${data['today_spent']} de ${data['limits']['daily_cap']}")
    if not data["pockets"]:
        print("Aún no tienes bolsillos. Se crean solos la primera vez que pagas en un sitio.")
    for p in data["pockets"]:
        print(f"  ${p['balance']:>8}  {p.get('site') or p['site_id']}  {p.get('url') or ''}")
    return 0


def _mcp(args) -> int:
    from .mcp_server import serve

    serve()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="peaje402", description="Tu agente paga artículos en pesos con CoDi.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("init", help="da de alta tu agente con tu celular y tus topes")
    p.add_argument("--celular", required=True)
    p.add_argument("--api", required=True, help="URL del backend de Peaje 402")
    p.add_argument("--tope-articulo", default="5")
    p.add_argument("--bolsillo", default="10", help="máximo por recarga CoDi")
    p.add_argument("--saldo-maximo", default=None, help="saldo máximo acumulado por sitio")
    p.add_argument("--tope-dia", default="10")
    p.add_argument("--origen-permitido", action="append", help="origen HTTPS autorizado (repetible)")
    p.add_argument("--sitio-permitido", action="append", help="site_id autorizado (repetible)")
    p.add_argument("--allow-insecure-local", action="store_true", help="solo para redes locales aisladas (Docker)")
    p.set_defaults(fn=_init)
    p = sub.add_parser("get", help="lee un artículo y paga si hace falta")
    p.add_argument("url")
    p.add_argument("--max-price", default=None, help="tope para este artículo (no puede pasar el de tu cuenta)")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=_get)
    p = sub.add_parser("precio", help="consulta el precio de un artículo sin pagar ni recargar")
    p.add_argument("url")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=_precio)
    sub.add_parser("saldo", help="tus bolsillos por sitio").set_defaults(fn=_saldo)
    sub.add_parser("mcp", help="servidor MCP por stdio (Claude Code, Claude Desktop, Cursor)").set_defaults(fn=_mcp)
    args = parser.parse_args(argv)
    try:
        if args.cmd != "init":
            load_config()
        return args.fn(args)
    except NotConfigured as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
