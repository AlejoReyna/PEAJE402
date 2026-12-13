#!/usr/bin/env python3
"""Verificación automatizada en navegador real (escritorio y móvil) + capturas saneadas en evidence/.

Comprueba:
- Consola sin errores ni excepciones no capturadas.
- Red sin fallos inesperados (>= 400).
- Sin desborde horizontal en escritorio (1280x800) ni móvil (390x844).
- Recorrido completo con clics reales («Dale $10 al agente» -> recarga -> «Aprobar CoDi simulado»),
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
EVIDENCE = ROOT / "evidence"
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


def main() -> None:
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        # Usa Chrome del sistema o Chromium de cache Playwright si está disponible
        launch_kwargs = {"headless": True}
        chrome_path = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
        if chrome_path.is_file():
            launch_kwargs["executable_path"] = str(chrome_path)
        browser = p.chromium.launch(**launch_kwargs)

        # ------------------------------------------------ 1. Escritorio (1280x800)
        ctx1 = browser.new_context(viewport={"width": 1280, "height": 800})
        page1 = ctx1.new_page()
        c_err, p_err, n_err = attach_monitors(page1)

        page1.goto(DEMO_URL, wait_until="networkidle")
        assert "Simulación · sin movimiento de dinero" in page1.text_content("#sim-banner")
        assert_no_overflow(page1, "desktop-initial")
        page1.screenshot(path=str(EVIDENCE / "demo-desktop-initial.png"), full_page=True)

        # Clic inicial: «Dale $10 al agente»
        page1.get_by_role("button", name="Dale $10 al agente").click()
        page1.locator("#codi-box").wait_for(state="visible", timeout=15000)
        pending_text = page1.text_content("#codi-detail") or ""
        assert "$10.00 MXN" in pending_text

        # Recargar página en medio de la recarga pendiente -> debe conservar el estado
        page1.reload(wait_until="networkidle")
        page1.locator("#codi-box").wait_for(state="visible", timeout=10000)

        # Clic: «Aprobar CoDi simulado» (webhook firmado)
        page1.get_by_role("button", name="Aprobar CoDi simulado").click()
        page1.locator("#comparison-mount .comparison-card").wait_for(state="visible", timeout=20000)
        assert page1.text_content("#metric-balance") == "$0.00"
        assert page1.text_content("#metric-spent") == "$10.00"
        comp_txt = page1.text_content("#comparison-mount") or ""
        assert "Sabores y Galerías de Barrio Antiguo" in comp_txt
        assert "Muestra Norte de Cine y Café de Especialidad" in comp_txt
        assert "Relectura verificada" in comp_txt
        assert_no_overflow(page1, "desktop-completed")
        page1.screenshot(path=str(EVIDENCE / "demo-desktop-completed-agent.png"), full_page=True)

        # Navegación por teclado entre pestañas: Agente -> Lector -> Editor
        page1.locator("#tab-agent").focus()
        page1.keyboard.press("ArrowRight")
        assert page1.get_attribute("#tab-reader", "aria-selected") == "true"
        page1.keyboard.press("ArrowRight")
        assert page1.get_attribute("#tab-editor", "aria-selected") == "true"
        assert page1.text_content("#ed-topups") == "$10.00"
        assert page1.text_content("#ed-consumed") == "$10.00"
        assert page1.text_content("#ed-pending") == "$0.00"
        page1.locator("#evidence-details summary").click()
        page1.screenshot(path=str(EVIDENCE / "demo-desktop-editor.png"), full_page=True)

        assert not c_err, f"Errores de consola en escritorio: {c_err}"
        assert not p_err, f"Excepciones de página en escritorio: {p_err}"
        assert not n_err, f"Respuestas HTTP >=400 en escritorio: {n_err}"

        # ------------------------------------------------ 2. Sesión independiente móvil + recuperación sin webhook
        ctx2 = browser.new_context(viewport={"width": 390, "height": 844})
        page2 = ctx2.new_page()
        c_err2, p_err2, n_err2 = attach_monitors(page2)

        page2.goto(DEMO_URL, wait_until="networkidle")
        # Sesión 2 debe iniciar limpia (aislada de Sesión 1)
        assert page2.text_content("#metric-spent") == "$0.00"
        assert_no_overflow(page2, "mobile-initial")

        page2.get_by_role("button", name="Dale $10 al agente").click()
        page2.locator("#codi-box").wait_for(state="visible", timeout=15000)

        # Simula recarga interrumpida: cerrar pestaña y reabrir con las mismas cookies
        page2.close()
        page2 = ctx2.new_page()
        c_err2b, p_err2b, n_err2b = attach_monitors(page2)
        page2.goto(DEMO_URL, wait_until="networkidle")
        page2.locator("#codi-box").wait_for(state="visible", timeout=10000)

        # Recuperar sin webhook (consulta de respaldo)
        page2.get_by_role("button", name="Recuperar recarga sin webhook").click()
        page2.locator("#comparison-mount .comparison-card").wait_for(state="visible", timeout=20000)
        assert page2.text_content("#metric-balance") == "$0.00"
        assert_no_overflow(page2, "mobile-completed")
        page2.screenshot(path=str(EVIDENCE / "demo-mobile-completed.png"), full_page=True)

        assert not (c_err2 + c_err2b), f"Errores consola móvil: {c_err2 + c_err2b}"
        assert not (p_err2 + p_err2b), f"Excepciones móvil: {p_err2 + p_err2b}"
        assert not (n_err2 + n_err2b), f"Errores red móvil: {n_err2 + n_err2b}"

        # ------------------------------------------------ 3. WordPress real: artículo humano gratis + panel real wp-admin
        ctx3 = browser.new_context(viewport={"width": 1280, "height": 800})
        page3 = ctx3.new_page()
        page3.goto(CATALOG["articles"]["A"]["url"], wait_until="networkidle")
        body_wp = page3.text_content("body") or ""
        assert "Sabores y Galerías de Barrio Antiguo" in body_wp
        assert "10:30 h" in body_wp
        page3.screenshot(path=str(EVIDENCE / "wordpress-article-human.png"), full_page=False)

        page3.goto(WP_URL + "/wp-login.php", wait_until="networkidle")
        page3.fill("#user_login", "editor_demo")
        page3.fill("#user_pass", _demo_env("WP_DEMO_ADMIN_PASSWORD"))
        page3.click("#wp-submit")
        page3.wait_for_url("**/wp-admin/**", timeout=15000)
        page3.goto(WP_URL + "/wp-admin/admin.php?page=peaje402", wait_until="networkidle")
        panel_txt = page3.text_content("#wpbody-content") or ""
        assert "Panel del editor" in panel_txt
        assert "Simulación · sin movimiento de dinero" in panel_txt
        assert CATALOG["site_secret"] not in panel_txt
        page3.screenshot(path=str(EVIDENCE / "wordpress-admin-panel.png"), full_page=True)

        browser.close()

    print("BROWSER_VERIFY_OK: escritorio, móvil, 2 sesiones independientes, recarga interrumpida y WordPress real verificados.")


if __name__ == "__main__":
    main()
