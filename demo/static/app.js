/* ============================================================================
   Peaje 402 · Controlador de /demo
   Deriva todo el estado estrictamente de las respuestas del servidor (/demo/api/*).
   Prohibido avanzar por temporizadores o mostrar saldos/resultados precargados.
   ============================================================================ */

(function () {
  const C = window.PEAJE_COPY;
  let state = null;
  let busy = false;

  const $ = (id) => document.getElementById(id);

  function esc(str) {
    return String(str == null ? "" : str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function setBusy(flag) {
    busy = flag;
    document.querySelectorAll("button.btn").forEach((b) => {
      b.disabled = flag;
    });
  }

  async function api(method, path, payload) {
    setBusy(true);
    try {
      const opts = {
        method,
        credentials: "same-origin",
        headers: { Accept: "application/json" },
      };
      if (payload !== undefined) {
        opts.headers["Content-Type"] = "application/json";
        opts.body = JSON.stringify(payload);
      }
      const resp = await fetch(path, opts);
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        throw new Error(data.message || `El servicio respondió HTTP ${resp.status}`);
      }
      state = data;
      hideError();
      render();
      return data;
    } catch (err) {
      showError(err.message || "Error de comunicación con el servidor local.");
      return null;
    } finally {
      setBusy(false);
    }
  }

  function showError(msg) {
    $("error-message").textContent = msg;
    $("error-box").hidden = false;
  }

  function hideError() {
    $("error-box").hidden = true;
  }

  function renderComparison(comp) {
    const mount = $("comparison-mount");
    if (!comp) {
      mount.innerHTML =
        '<p class="muted">Pulsa <strong>' +
        esc(btnStartLabel()) +
        "</strong> para que el agente consulte los artículos reales en WordPress y compare los planes dentro de su presupuesto.</p>";
      return;
    }
    const cls = comp.complete ? "comparison-card" : "comparison-card incomplete";
    let html = `<div class="${cls}">`;
    html += `<span class="badge ${comp.complete ? "badge-ok" : "badge-warn"}">${esc(comp.mode_label)}</span>`;
    html += `<h2 class="section-title" style="margin:0;">${esc(comp.headline)}</h2>`;
    html += `<p style="margin:0;">${esc(comp.summary)}</p>`;

    if (comp.plans && comp.plans.length) {
      html += '<div class="plans-grid">';
      for (const p of comp.plans) {
        html += `<article class="plan-card">
          <span class="badge badge-ok">Fuente ${esc(p.key)} · Peaje $${esc(p.peaje_cost)} MXN</span>
          <h3>${esc(p.event)}</h3>
          <p class="muted"><strong>Inicio:</strong> ${esc(p.start_time)}<br>
          <strong>Boleto:</strong> ${esc(p.ticket_price)}<br>
          <strong>Sede:</strong> ${esc(p.venue)}<br>
          <strong>Incluye:</strong> ${esc(p.includes)}</p>
          <a href="${esc(p.url)}" target="_blank" rel="noopener">Abrir fuente en WordPress</a>
        </article>`;
      }
      html += "</div>";
    }

    if (comp.skipped && comp.skipped.length) {
      html += '<div><strong>Fuentes omitidas por política o presupuesto:</strong><ul>';
      for (const s of comp.skipped) {
        html += `<li><strong>${esc(s.title)}</strong> ($${esc(s.price)} MXN): ${esc(s.reason)}</li>`;
      }
      html += "</ul></div>";
    }

    if (comp.reread) {
      html += `<p class="muted"><strong>Relectura verificada:</strong> ${esc(comp.reread.title)} se releyó con cargo <strong>$${esc(comp.reread.charged)} MXN</strong> (saldo intacto en $${esc(comp.reread.balance)}).</p>`;
    }

    html += "</div>";
    mount.innerHTML = html;
  }

  function btnStartLabel() {
    if (!state || !state.budget) return C.primaryAction;
    const topup = parseFloat(state.budget.topup || "10");
    return topup === 10 ? C.primaryAction : `Dale $${state.budget.topup} a un agente`;
  }

  function render() {
    if (!state) return;

    $("sim-banner").textContent = state.simulation_label;
    $("tagline").textContent = C.tagline;
    $("who-pays").textContent = C.whoPays;
    $("mission-quote").textContent = state.mission;

    const pill = $("phase-pill");
    pill.dataset.phase = state.phase;
    pill.textContent = C.phases[state.phase] || state.phase;

    $("metric-budget").textContent = `$${state.budget.topup}`;
    $("metric-caps").textContent = `Tope artículo $${state.budget.max_article} · Diario $${state.budget.daily_cap}`;
    $("metric-balance").textContent = `$${state.budget.balance}`;
    $("metric-site").textContent = state.site.name;
    $("metric-spent").textContent = `$${state.budget.spent}`;
    $("metric-reads").textContent = `${state.editor.charged_reads} cobradas · ${state.editor.free_rereads} relecturas`;

    if (state.catalog && state.catalog.length) {
      $("metric-prices").textContent = state.catalog.map((a) => `$${parseFloat(a.price)}`).join(" / ");
      $("btn-human-article").href = state.catalog[0].url;
    }

    // Inputs de presupuesto
    $("in-topup").value = parseFloat(state.budget.topup);
    $("in-max-article").value = parseFloat(state.budget.max_article);
    $("in-daily-cap").value = parseFloat(state.budget.daily_cap);

    // Visibilidad según fase real
    const btnStart = $("btn-start");
    btnStart.textContent = btnStartLabel();
    btnStart.hidden = state.phase !== "ready";
    $("btn-reset").hidden = state.phase === "ready";
    $("codi-box").hidden = state.phase !== "awaiting_approval";
    $("rejected-actions").hidden = state.phase !== "rejected";

    if (state.pending_request) {
      $("codi-detail").textContent =
        `Solicitud ${state.pending_request.request_ref} (tx ${state.pending_request.tx_ref}) por $${state.pending_request.amount} MXN ` +
        `para ${state.site.name}. Elige aprobar con webhook firmado, recuperar sin webhook (consulta de respaldo) o rechazar.`;
    }

    if (state.last_error) {
      showError(state.last_error);
    }

    // Perspectiva Agente
    renderComparison(state.comparison);

    const stepsList = $("steps-list");
    if (!state.steps || !state.steps.length) {
      stepsList.innerHTML = '<li class="step-item"><span>Sin pasos aún. Inicia el recorrido arriba.</span></li>';
    } else {
      stepsList.innerHTML = state.steps
        .map(
          (s, idx) => `<li class="step-item" data-status="${esc(s.status)}">
            <div>
              <strong>${idx + 1}. ${esc(s.title)}</strong><br>
              <span class="muted">${esc(s.detail)}</span>
            </div>
            <div class="step-meta">${s.cost ? `Mov: ${esc(s.cost)} · ` : ""}Saldo: $${esc(s.balance)}</div>
          </li>`
        )
        .join("");
    }

    const mdEntries = Object.entries(state.markdown_previews || {});
    $("markdown-mount").hidden = mdEntries.length === 0;
    $("markdown-items").innerHTML = mdEntries
      .map(
        ([k, txt]) => `<div class="plan-card">
          <span class="badge">Markdown · Artículo ${esc(k)}</span>
          <pre class="md-preview">${esc(txt)}</pre>
        </div>`
      )
      .join("");

    $("receipt-actions").hidden = state.phase !== "completed";

    // Prueba de contenido real (fragmento, fuente y versión firmada por WordPress)
    const proofs = Object.values(state.content_proofs || {});
    $("proofs-mount").hidden = proofs.length === 0;
    $("proofs-items").innerHTML = proofs
      .map(
        (p) => `<div class="plan-card proof-card">
          <span class="badge badge-ok">Artículo ${esc(p.key)} · cobrado $${esc(p.charged)}</span>
          <h3>${esc(p.title)}</h3>
          <p class="muted"><strong>Fuente:</strong> <a href="${esc(p.source_url)}" target="_blank" rel="noopener">post ${esc(p.post_id)} en WordPress</a><br>
          <strong>Versión:</strong> <code>${esc(p.content_version || "sin versión")}</code> · ${esc(p.chars)} caracteres</p>
          <blockquote class="fragment">${esc(p.fragment)}</blockquote>
        </div>`
      )
      .join("");

    // Experimentos
    $("exp-results").innerHTML = (state.experiments || [])
      .map((x) => {
        const ok = !x.content_delivered && (x.charged === "0.00" || !x.charged);
        return `<p class="exp-result" data-ok="${ok ? "1" : "0"}"><strong>Agente con pase inventado · ${esc(x.title)}:</strong>
          WordPress respondió <code>HTTP ${esc(x.http_status)}</code>${x.reason ? ` (<code>${esc(x.reason)}</code>)` : ""},
          ${x.content_delivered ? "entregó el artículo" : "no entregó el artículo"} y cobró $${esc(x.charged || "0.00")}.</p>`;
      })
      .join("");

    if (state.site && state.site.wp_url) {
      $("discovery-link").href = state.site.wp_url.replace(/\/$/, "") + "/.well-known/peaje402.json";
      $("discovery-link-wrap").hidden = false;
    }

    // Perspectiva Lector
    const humanMount = $("human-status-mount");
    if (state.human_check) {
      humanMount.innerHTML = `<div class="comparison-card" style="padding:0.75rem 1rem;">
        <span><strong>Comprobación real de lector humano:</strong> ${esc(state.human_check.title)} respondió
        <code>HTTP ${esc(state.human_check.status)}</code> con HTML completo, cargo <strong>$${esc(state.human_check.cost)} MXN</strong>
        (<code>Vary: ${esc(state.human_check.vary)}</code>).</span>
      </div>`;
    } else {
      humanMount.innerHTML = "";
    }

    $("catalog-list").innerHTML = (state.catalog || [])
      .map(
        (a) => `<article class="catalog-card">
          <span class="badge">Artículo ${esc(a.key)} · Agente: $${esc(a.price)} MXN · Persona: Gratis</span>
          <h3>${esc(a.title)}</h3>
          <div class="actions-row">
            <a class="btn" href="${esc(a.url)}" target="_blank" rel="noopener">Abrir en WordPress (gratis)</a>
            <button type="button" class="btn btn-subtle" data-human-check="${esc(a.key)}">Comprobar HTML</button>
          </div>
        </article>`
      )
      .join("");

    document.querySelectorAll("[data-human-check]").forEach((btn) => {
      btn.addEventListener("click", () => {
        api("POST", "/demo/api/human-check", { article_key: btn.dataset.humanCheck });
      });
    });

    // Perspectiva Editor (acotada a esta sesión)
    $("editor-scope-note").textContent = state.editor.scope_note;
    $("editor-accounting-note").textContent = C.accountingNote;
    $("ed-topups").textContent = `$${state.editor.topups_total}`;
    $("ed-topups-count").textContent = `${state.editor.topups_count} recargas confirmadas`;
    $("ed-consumed").textContent = `$${state.editor.consumed_total}`;
    $("ed-reads").textContent = `${state.editor.charged_reads} cobradas · ${state.editor.free_rereads} relecturas gratis`;
    $("ed-pending").textContent = `$${state.editor.pending_balance}`;

    const edRows = $("editor-movements");
    if (!state.editor.movements || !state.editor.movements.length) {
      edRows.innerHTML = '<tr><td colspan="4">Aún no hay movimientos en esta sesión.</td></tr>';
    } else {
      edRows.innerHTML = state.editor.movements
        .map(
          (m) => `<tr>
            <td>${esc(m.label)}</td>
            <td>$${esc(m.amount)}</td>
            <td><code>${esc(m.ref || "—")}</code></td>
            <td><code>${esc(m.source || "—")}</code></td>
          </tr>`
        )
        .join("");
    }

    if (state.site.local_wp_admin_url) {
      $("local-wp-admin-wrap").hidden = false;
      $("link-wp-admin").href = state.site.local_wp_admin_url;
    }

    // Evidencia técnica
    const evRows = $("evidence-rows");
    if (!state.evidence || !state.evidence.length) {
      evRows.innerHTML = '<tr><td colspan="4">Todavía no se registran peticiones en esta sesión.</td></tr>';
    } else {
      evRows.innerHTML = state.evidence
        .map((e) => {
          const refParts = [
            e.crawler_price ? `crawler-price=${e.crawler_price}` : "",
            e.crawler_charged ? `crawler-charged=${e.crawler_charged}` : "",
            e.balance ? `balance=${e.balance}` : "",
            e.request_ref ? `req=${e.request_ref}` : "",
            e.tx_ref ? `tx=${e.tx_ref}` : "",
            e.grant_ref ? `grant=${e.grant_ref}` : "",
            e.verification_source ? `via=${e.verification_source}` : "",
            e.note || "",
          ].filter(Boolean);
          return `<tr>
            <td><code>${esc(e.actor || "sistema")}</code></td>
            <td><code>${esc(e.method || "GET")} ${esc(e.path || e.url || "")}</code></td>
            <td><code>${esc(e.http_status || e.status || "—")}</code></td>
            <td>${esc(refParts.join(" · "))}</td>
          </tr>`;
        })
        .join("");
    }

    $("session-ref").textContent = `Sesión aislada ${state.session_ref}`;

    // La caseta escucha este evento y reproduce solo los pasos nuevos que devolvió el servidor.
    window.dispatchEvent(new CustomEvent("peaje:state", { detail: state }));
  }

  // Calculadora: proyección hipotética, sin datos medidos.
  function renderCalc() {
    const reads = Math.max(0, parseInt($("calc-reads").value, 10) || 0);
    const price = Math.max(0, parseFloat($("calc-price").value) || 0);
    const rr = Math.min(100, Math.max(0, parseFloat($("calc-reread").value) || 0));
    const paid = Math.round(reads * (1 - rr / 100));
    const total = paid * price;
    $("calc-out").textContent =
      `Proyección: ${paid} lecturas cobradas × $${price.toFixed(2)} = $${total.toFixed(2)} MXN al mes. ` +
      "Hipotético: depende de cuántos agentes compatibles lleguen y paguen.";
  }
  ["calc-reads", "calc-price", "calc-reread"].forEach((id) => $(id).addEventListener("input", renderCalc));
  renderCalc();

  $("btn-exp-unauthorized").addEventListener("click", () =>
    api("POST", "/demo/api/experiment/unauthorized", { article_key: "A" })
  );

  // Navegación por pestañas con clic y teclado (Left/Right/Home/End)
  const tabs = Array.from(document.querySelectorAll('[role="tab"]'));
  function activateTab(tab) {
    tabs.forEach((t) => {
      const selected = t === tab;
      t.setAttribute("aria-selected", selected ? "true" : "false");
      $(t.getAttribute("aria-controls")).hidden = !selected;
    });
  }
  tabs.forEach((t, idx) => {
    t.addEventListener("click", () => activateTab(t));
    t.addEventListener("keydown", (ev) => {
      let next = null;
      if (ev.key === "ArrowRight") next = tabs[(idx + 1) % tabs.length];
      if (ev.key === "ArrowLeft") next = tabs[(idx - 1 + tabs.length) % tabs.length];
      if (ev.key === "Home") next = tabs[0];
      if (ev.key === "End") next = tabs[tabs.length - 1];
      if (next) {
        ev.preventDefault();
        activateTab(next);
        next.focus();
      }
    });
  });

  // Eventos de botones
  $("btn-start").addEventListener("click", () => api("POST", "/demo/api/start", {}));
  $("btn-approve-webhook").addEventListener("click", () => api("POST", "/demo/api/approve", {}));
  $("btn-approve-poll").addEventListener("click", () => api("POST", "/demo/api/approve-poll", {}));
  $("btn-reject").addEventListener("click", () => api("POST", "/demo/api/reject", {}));
  $("btn-retry").addEventListener("click", () => api("POST", "/demo/api/start", {}));
  $("btn-reset").addEventListener("click", () => api("POST", "/demo/api/reset", { budget_topup: "10.00", max_article: "5.00", daily_cap: "10.00" }));
  $("btn-reset-rejected").addEventListener("click", () => api("POST", "/demo/api/reset", { budget_topup: "10.00", max_article: "5.00", daily_cap: "10.00" }));
  $("btn-resume").addEventListener("click", () => api("GET", "/demo/api/session"));

  $("btn-preset-10").addEventListener("click", () => {
    $("in-topup").value = 10;
    $("in-max-article").value = 5;
    $("in-daily-cap").value = 10;
  });
  $("btn-preset-5").addEventListener("click", () => {
    $("in-topup").value = 5;
    $("in-max-article").value = 5;
    $("in-daily-cap").value = 5;
  });

  $("budget-form").addEventListener("submit", (ev) => {
    ev.preventDefault();
    api("POST", "/demo/api/reset", {
      budget_topup: $("in-topup").value,
      max_article: $("in-max-article").value,
      daily_cap: $("in-daily-cap").value,
    });
  });

  $("btn-copy-receipt").addEventListener("click", async () => {
    try {
      const r = await fetch("/demo/api/receipt", { credentials: "same-origin" });
      const data = await r.json();
      const summary = [
        `Peaje 402 (${data.notice})`,
        `Recarga CoDi: $${data.totals.bank_topups_mxn} MXN (${data.budget.approvals_count} aprobación)`,
        `Consumo: $${data.totals.consumed_mxn} MXN (${data.totals.charged_reads} lecturas cobradas, ${data.totals.free_rereads} relectura gratis)`,
        `Saldo pendiente: $${data.totals.unspent_balance_mxn} MXN`,
        ...data.sources_paid.map((s) => `- Pagada: ${s.event} (${s.ticket_price}, ${s.start_time}) · Peaje $${s.peaje_cost}`),
        ...data.sources_rejected.map((s) => `- Omitida: ${s.title} ($${s.price}) · ${s.reason}`),
      ].join("\n");
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(summary);
        $("copy-feedback").textContent = "Resumen copiado al portapapeles.";
      } else {
        $("copy-feedback").textContent = "Descarga el recibo en JSON con el botón anterior.";
      }
    } catch {
      $("copy-feedback").textContent = "No se pudo copiar; usa Descargar recibo (JSON).";
    }
  });

  // Arranque: recupera sesión real del servidor (permite recargar la página sin perder avance)
  api("GET", "/demo/api/session");
})();
