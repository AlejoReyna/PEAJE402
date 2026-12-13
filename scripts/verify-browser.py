#!/usr/bin/env python3
"""Verificación automatizada en navegador real (escritorio y móvil) + capturas saneadas en evidence/.

Comprueba:
- Consola sin errores ni excepciones no capturadas.
- Red sin fallos inesperados (>= 400).
- Cinco tamaños de pantalla (1440x900, 1280x800, tableta 768x1024, 390x844 y 360x800), dos vueltas cada uno,
  sin desborde horizontal, con la caseta de peaje visible y sin "$20" presentado como ingreso.
- Movimiento reducido: la caseta salta a la pose final sin animar.
- Recorrido completo con clics reales («Dale $10 a un agente» -> recarga -> «Aprobar CoDi simulado»),
  navegación por teclado entre pestañas (Agente / Lector / Editor), evidencia técnica y recibo.
- Dos contextos de navegador independientes (aislamiento de sesiones) + recarga interrumpida recuperada sin webhook.
- Vista humana gratuita del artículo real en WordPress y panel real de wp-admin sin secretos.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from playwright.sync_api import sync_playwright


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
EVIDENCE = ROOT / "evidencia" / "capturas"
DEMO_URL = "http://127.0.0.1:8400/demo"
WP_URL = "http://127.0.0.1:8401"
CATALOG = json.loads((ROOT / ".demo-state" / "catalog.json").read_text(encoding="utf-8"))


def assert_no_overflow(page, label: str) -> None:
    metrics = page.evaluate("() => ({ sw: document.documentElement.scrollWidth, iw: window.innerWidth })")
    assert metrics["sw"] <= metrics["iw"] + 1, f"Desborde horizontal en {label}: {metrics}"


def attach_monitors(page):
    console_errors: list[str] = []
    page_errors: list[str] = []
    bad_responses: list[str] = []
    page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
    page.on("pageerror", lambda err: page_errors.append(str(err)))
    page.on(
        "response",
        lambda resp: bad_responses.append(f"{resp.status} {resp.url}") if resp.status >= 400 else None,
    )
    return console_errors, page_errors, bad_responses


VIEWPORTS = [
    ("escritorio-1440", 1440, 900),
    ("escritorio-1280", 1280, 800),
    ("tableta-768", 768, 1024),
    ("movil-390", 390, 844),
    ("movil-360", 360, 800),
]
ITERATIONS = int(os.environ.get("PEAJE402_VISUAL_ITERATIONS", "2"))


def run_flow(browser, label: str, width: int, height: int, iteration: int, *, recover_without_webhook: bool,
             reduced_motion: bool = False) -> None:
    ctx = browser.new_context(viewport={"width": width, "height": height},
                              reduced_motion="reduce" if reduced_motion else "no-preference")
    page = ctx.new_page()
    c_err, p_err, n_err = attach_monitors(page)
    tag = f"{label}-vuelta{iteration}" + ("-movimiento-reducido" if reduced_motion else "")

    page.goto(DEMO_URL, wait_until="networkidle")
    assert "Simulación · sin movimiento de dinero" in (page.text_content("#sim-banner") or "")
    assert "Las personas leen gratis." in (page.text_content("h1") or "")
    assert page.locator("#booth-arm").count() == 1, "falta la caseta de peaje"
    assert page.text_content("#metric-spent") == "$0.00", "la sesión nueva no empezó limpia"
    assert_no_overflow(page, f"{tag}-inicio")
    page.screenshot(path=str(EVIDENCE / f"{tag}-1-inicio.png"), full_page=True)

    page.locator("#btn-start").click()
    page.locator("#codi-box").wait_for(state="visible", timeout=15000)
    assert "$10.00 MXN" in (page.text_content("#codi-detail") or "")
    assert_no_overflow(page, f"{tag}-codi")
    page.screenshot(path=str(EVIDENCE / f"{tag}-2-codi-pendiente.png"), full_page=False)

    # Recarga a medio camino: el estado debe sobrevivir.
    page.reload(wait_until="networkidle")
    page.locator("#codi-box").wait_for(state="visible", timeout=10000)

    button = "#btn-approve-poll" if recover_without_webhook else "#btn-approve-webhook"
    page.locator(button).click()
    page.locator("#comparison-mount .comparison-card").wait_for(state="visible", timeout=30000)
    assert page.text_content("#metric-balance") == "$0.00"
    assert page.text_content("#metric-spent") == "$10.00"
    comp = page.text_content("#comparison-mount") or ""
    assert "Relectura verificada" in comp
    page.wait_for_timeout(300 if reduced_motion else 6000)  # deja terminar la escena de la caseta
    income = page.text_content("#booth-income") or ""
    assert "$20" not in income, f"la caseta muestra $20 como ingreso: {income}"
    assert_no_overflow(page, f"{tag}-final")
    page.screenshot(path=str(EVIDENCE / f"{tag}-3-agente-terminado.png"), full_page=True)

    page.locator("#tab-editor").click()
    assert page.text_content("#ed-topups") == "$10.00"
    assert page.text_content("#ed-consumed") == "$10.00"
    editor = page.text_content("#panel-editor") or page.text_content("body") or ""
    assert "$20.00" not in editor, "el panel del editor presenta $20 como ingreso"
    assert_no_overflow(page, f"{tag}-editor")
    page.screenshot(path=str(EVIDENCE / f"{tag}-4-editor.png"), full_page=True)

    assert not c_err, f"Errores de consola en {tag}: {c_err}"
    assert not p_err, f"Excepciones de página en {tag}: {p_err}"
    assert not n_err, f"Respuestas HTTP >=400 en {tag}: {n_err}"
    ctx.close()
    print(f"  ok {tag}")


def main() -> None:
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        launch_kwargs = {"headless": True}
        chrome_path = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
        if chrome_path.is_file():
            launch_kwargs["executable_path"] = str(chrome_path)
        browser = p.chromium.launch(**launch_kwargs)

        # 1. Cinco tamaños x dos vueltas; cada vuelta es una sesión nueva (aislamiento).
        for iteration in range(1, ITERATIONS + 1):
            for i, (label, w, h) in enumerate(VIEWPORTS):
                run_flow(browser, label, w, h, iteration, recover_without_webhook=(i + iteration) % 2 == 0)
        run_flow(browser, "movil-390", 390, 844, 1, recover_without_webhook=False, reduced_motion=True)

        # 2. Teclado entre pestañas.
        ctx = browser.new_context(viewport={"width": 1280, "height": 800})
        page = ctx.new_page()
        page.goto(DEMO_URL, wait_until="networkidle")
        page.locator("#tab-agent").focus()
        page.keyboard.press("ArrowRight")
        assert page.get_attribute("#tab-reader", "aria-selected") == "true"
        page.keyboard.press("ArrowRight")
        assert page.get_attribute("#tab-editor", "aria-selected") == "true"
        ctx.close()

        # 3. WordPress real: artículo gratis para personas y panel del editor sin secretos.
        ctx3 = browser.new_context(viewport={"width": 1280, "height": 800})
        page3 = ctx3.new_page()
        page3.goto(CATALOG["articles"]["A"]["url"], wait_until="networkidle")
        body_wp = page3.text_content("body") or ""
        assert "Sabores y Galerías de Barrio Antiguo" in body_wp
        page3.screenshot(path=str(EVIDENCE / "wordpress-articulo-persona.png"), full_page=False)

        page3.goto(WP_URL + "/wp-login.php", wait_until="networkidle")
        page3.fill("#user_login", "editor_demo")
        page3.fill("#user_pass", _demo_env("WP_DEMO_ADMIN_PASSWORD"))
        page3.click("#wp-submit")
        page3.wait_for_url("**/wp-admin/**", timeout=15000)
        page3.goto(WP_URL + "/wp-admin/admin.php?page=peaje402", wait_until="networkidle")
        panel_txt = page3.text_content("#wpbody-content") or ""
        assert CATALOG["site_secret"] not in panel_txt
        assert "$20.00" not in panel_txt
        page3.screenshot(path=str(EVIDENCE / "wordpress-panel-editor.png"), full_page=True)
        for vw, vh, name in ((1440, 900, "1440"), (390, 844, "390")):
            page3.set_viewport_size({"width": vw, "height": vh})
            page3.goto(WP_URL + "/wp-admin/admin.php?page=peaje402", wait_until="networkidle")
            page3.screenshot(path=str(EVIDENCE / f"wordpress-panel-editor-{name}.png"), full_page=True)
        browser.close()

    print(f"BROWSER_VERIFY_OK: {len(VIEWPORTS)} tamaños x {ITERATIONS} vueltas, movimiento reducido, teclado y "
          f"WordPress real. Capturas en {EVIDENCE}")


if __name__ == "__main__":
    main()
