"""Prueba rápida de punta a punta con backend local + blog auxiliar (harness.php) + cliente del agente.

Usa `php` si existe en PATH, o el contenedor `wordpress:cli-php8.3` si PHP no está instalado en el host.
Nota: harness.php es una prueba rápida auxiliar; la validación de WordPress real vive en test_real_wordpress_demo.py.
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_up(url, timeout=25):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            urllib.request.urlopen(url, timeout=1)
            return
        except urllib.error.HTTPError:
            return
        except OSError:
            time.sleep(0.25)
    raise RuntimeError(f"no levantó {url}")


def http(method, url, body=None):
    req = urllib.request.Request(
        url,
        method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


@pytest.fixture(scope="module")
def stack(tmp_path_factory):
    api_port, blog_port = free_port(), free_port()
    has_php = shutil.which("php") is not None
    # Si PHP corre dentro de Docker, el backend escucha en 0.0.0.0 en loopback/host.docker.internal
    api_bind = "127.0.0.1" if has_php else "0.0.0.0"
    api = f"http://127.0.0.1:{api_port}"
    api_from_php = api if has_php else f"http://host.docker.internal:{api_port}"

    procs = [
        subprocess.Popen(
            [
                sys.executable,
                str(ROOT / "backend" / "local_server.py"),
                "--host",
                api_bind,
                "--port",
                str(api_port),
                "--public-url",
                api,
                "--allow-open-registration",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    ]
    container_name = f"peaje402-harness-{blog_port}"
    try:
        wait_up(api + "/health")
        status, site = http(
            "POST",
            api + "/sites",
            {"name": "Blog de prueba", "url": f"http://127.0.0.1:{blog_port}", "pey_api_key": "pey_local"},
        )
        assert status == 201, site
        if has_php:
            env = dict(
                os.environ,
                PEAJE402_API_URL=api_from_php,
                PEAJE402_PUBLIC_API_URL=api,
                PEAJE402_SITE_ID=site["site_id"],
                PEAJE402_SITE_SECRET=site["site_secret"],
            )
            procs.append(
                subprocess.Popen(
                    ["php", "-S", f"127.0.0.1:{blog_port}", str(ROOT / "wordpress-plugin" / "dev" / "harness.php")],
                    env=env,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            )
        else:
            procs.append(
                subprocess.Popen(
                    [
                        "docker",
                        "run",
                        "--rm",
                        "--name",
                        container_name,
                        "-p",
                        f"127.0.0.1:{blog_port}:{blog_port}",
                        "-v",
                        f"{ROOT}/wordpress-plugin:/work/wordpress-plugin:ro",
                        "-e",
                        f"PEAJE402_API_URL={api_from_php}",
                        "-e",
                        f"PEAJE402_PUBLIC_API_URL={api}",
                        "-e",
                        f"PEAJE402_SITE_ID={site['site_id']}",
                        "-e",
                        f"PEAJE402_SITE_SECRET={site['site_secret']}",
                        "wordpress:cli-php8.3",
                        "php",
                        "-S",
                        f"0.0.0.0:{blog_port}",
                        "/work/wordpress-plugin/dev/harness.php",
                    ],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            )
        blog = f"http://127.0.0.1:{blog_port}"
        wait_up(blog + "/2026/12/gratis/")
        home = tmp_path_factory.mktemp("agent-home")
        old_home = os.environ.get("PEAJE402_HOME")
        os.environ["PEAJE402_HOME"] = str(home)
        try:
            yield {"api": api, "blog": blog, "site": site, "home": home}
        finally:
            if old_home is None:
                os.environ.pop("PEAJE402_HOME", None)
            else:
                os.environ["PEAJE402_HOME"] = old_home
    finally:
        if not has_php:
            subprocess.run(["docker", "rm", "-f", container_name], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for p in procs:
            p.terminate()
            try:
                p.wait(5)
            except subprocess.TimeoutExpired:
                p.kill()


ARTICLE = "/2026/12/precios-de-la-tortilla/"


def test_human_and_crawler_see_html(stack):
    req = urllib.request.Request(stack["blog"] + ARTICLE, headers={"User-Agent": "Mozilla/5.0"})
    assert b"<h1>" in urllib.request.urlopen(req).read()
    req = urllib.request.Request(stack["blog"] + ARTICLE, headers={"User-Agent": "Googlebot/2.1"})
    assert urllib.request.urlopen(req).status == 200


def test_bot_without_key_gets_x402(stack):
    req = urllib.request.Request(stack["blog"] + ARTICLE, headers={"User-Agent": "ClaudeBot/1.0", "Accept": "text/markdown"})
    with pytest.raises(urllib.error.HTTPError) as err:
        urllib.request.urlopen(req)
    assert err.value.code == 402
    assert err.value.headers["crawler-price"] == "5.00"
    body = json.loads(err.value.read())
    assert body["accepts"][0]["scheme"] == "codi-prepaid"
    assert body["accepts"][0]["extra"]["request_endpoint"] == stack["api"] + "/agents/request"


def test_agent_pays_with_one_push_then_rereads_free(stack):
    from peaje402 import cli, engine

    assert cli.main([
        "init",
        "--celular", "81 1234 5678",
        "--api", stack["api"],
        "--origen-permitido", stack["blog"],
        "--sitio-permitido", stack["site"]["site_id"],
        "--allow-insecure-local",
    ]) == 0

    waits = []

    def approve(message):
        waits.append(message)
        status, pushes = http("GET", stack["api"] + "/dev/pey/pushes")
        tx = next(iter(pushes))
        assert pushes[tx]["phone"] == "8112345678" and pushes[tx]["amount_cents"] == 1000
        threading.Timer(0.3, lambda: http("POST", stack["api"] + f"/dev/pey/approve/{tx}")).start()

    peaje = engine.Peaje(on_wait=approve, poll_every=0.2)
    result = peaje.get(stack["blog"] + ARTICLE)
    assert waits and "8112345678"[-4:] in waits[0]
    assert result.topped_up and result.charged == "5.00" and result.balance == "5.00"
    assert result.text.startswith("# Por qué subió la tortilla en Monterrey")
    assert "## El maíz" in result.text and "- Menos agua" in result.text

    again = engine.Peaje(on_wait=lambda m: pytest.fail("no debía pedir otro push")).get(stack["blog"] + ARTICLE)
    assert again.charged == "0.00" and again.balance == "5.00"

    free = engine.Peaje().get(stack["blog"] + "/2026/12/gratis/")
    assert not free.paid

    me = engine.Peaje().balance()
    assert me["pockets"][0]["balance"] == "5.00" and me["today_spent"] == "5.00"


def test_price_over_limit_is_refused_without_paying(stack):
    from peaje402 import engine

    with pytest.raises(engine.PriceTooHigh):
        engine.Peaje().get(stack["blog"] + ARTICLE, max_price="1")


def test_mcp_tool_text(stack):
    from peaje402 import mcp_server

    text = mcp_server.fetch_text(stack["blog"] + ARTICLE)
    assert text.startswith("[Peaje 402] Ya lo habías pagado")
    assert "Blog de prueba: $5.00" in mcp_server.saldo_text()


def test_creator_stats(stack):
    sys.path.insert(0, str(ROOT / "backend" / "src"))
    from peaje import keys

    site = stack["site"]
    ts = str(int(time.time()))
    req = urllib.request.Request(
        stack["api"] + "/sites/me/stats",
        headers={
            "X-Peaje-Site": site["site_id"],
            "X-Peaje-Timestamp": ts,
            "X-Peaje-Signature": keys.sign(site["site_secret"], ts, "GET", "/sites/me/stats", b""),
        },
    )
    stats = json.loads(urllib.request.urlopen(req).read())
    assert stats["agents"] == {"total": "5.00", "charges": 1, "rereads": 2}
    assert stats["topups"] == {"total": "10.00", "count": 1}
    assert stats["pending_balance"] == "5.00"
