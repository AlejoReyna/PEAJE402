/* Demo interactiva de 12 pasos · Crónica Regia · sincronizada con autopista y API real */
(function () {
  const service = window.PeajeDemoService.create();
  const highway = () => window.PeajeHighway;

  const articlesData = {
    A: {
      title: "Artículo A: Renta y movilidad en Zona Tec y Contry (2026)",
      body: "El corredor Zona Tec–Contry registra rentas promedio para departamentos de 2 recámaras, con acceso rápido a Garza Sada y transporte hacia el centro.",
    },
    B: {
      title: "Artículo B: Vivir en San Jerónimo y Obispado, análisis de servicios",
      body: "San Jerónimo y Obispado destacan por parques cercanos, hospitales y conectividad directa con Constitución y Gonzalitos.",
    },
    C: {
      title: "Artículo C: Reporte Premium de plusvalía en San Pedro Garza García",
      body: "Análisis exhaustivo de renta residencial y comercial en San Pedro con comparativa histórica.",
    },
  };

  let apiSession = null;
  let demoState = {
    step: 0,
    humanReads: 0,
    agentBalance: 0,
    creatorEarnings: 0,
    agentPaid: 0,
    autoTimer: null,
    busy: false,
  };

  const stepRail = document.getElementById("stepRail");
  if (stepRail) {
    for (let i = 1; i <= 12; i++) {
      const pill = document.createElement("div");
      pill.id = `rail-${i}`;
      pill.className =
        "h-7 rounded-lg border border-slate-200 bg-white text-[11px] font-mono font-semibold text-slate-500 flex items-center justify-center transition-colors";
      pill.textContent = String(i);
      stepRail.appendChild(pill);
    }
  }

  function selectHumanArticle(key) {
    const art = articlesData[key];
    if (!art) return;
    const titleEl = document.getElementById("humanArticleTitle");
    const bodyEl = document.getElementById("humanArticleBody");
    if (titleEl) titleEl.textContent = art.title;
    if (bodyEl) bodyEl.textContent = art.body;
    document.querySelectorAll(".human-art-btn").forEach((btn) => {
      const active = btn.getAttribute("data-human-art") === key;
      btn.classList.toggle("border-emerald-300", active);
      btn.classList.toggle("bg-emerald-50/40", active);
      btn.classList.toggle("border-slate-200", !active);
      btn.classList.toggle("bg-white", !active);
    });
  }

  document.querySelectorAll(".human-art-btn").forEach((btn) => {
    btn.addEventListener("click", () => selectHumanArticle(btn.getAttribute("data-human-art")));
  });

  document.querySelectorAll(".demo-tab").forEach((tab) => {
    tab.addEventListener("click", () => {
      const target = tab.getAttribute("data-tab");
      document.querySelectorAll(".demo-tab").forEach((t) => {
        const isSelected = t === tab;
        t.classList.toggle("bg-white", isSelected);
        t.classList.toggle("text-slate-900", isSelected);
        t.classList.toggle("shadow-sm", isSelected);
        t.classList.toggle("text-slate-600", !isSelected);
      });
      document.querySelectorAll(".demo-panel").forEach((panel) => {
        const show = panel.id === `panel-${target}`;
        panel.classList.toggle("hidden", !show);
        panel.classList.toggle("flex", show);
        panel.classList.toggle("lg:flex", target !== "human");
      });
    });
  });

  function logAgent(level, text) {
    const term = document.getElementById("agentTerminal");
    if (!term) return;
    if (demoState.step === 1 && term.children.length === 1) term.innerHTML = "";
    const div = document.createElement("div");
    div.className =
      {
        info: "text-slate-400",
        cmd: "text-sky-300",
        warn: "text-amber-300",
        ok: "text-emerald-400",
        err: "text-red-400",
      }[level] || "text-slate-300";
    div.textContent = text;
    term.appendChild(div);
    term.scrollTop = term.scrollHeight;
  }

  function setArtStatus(art, text, colorClass) {
    const el = document.getElementById(`statusArt${art}`);
    if (!el) return;
    el.textContent = text;
    el.className = `mt-1 text-[10px] font-semibold ${colorClass}`;
  }

  function addLedgerRow(title, amount, badge) {
    const ledger = document.getElementById("creatorLedger");
    if (!ledger) return;
    if (demoState.agentPaid === 1) ledger.innerHTML = "";
    const row = document.createElement("div");
    row.className = "flex items-center justify-between p-2.5 rounded-lg bg-white border border-slate-200/80";
    row.innerHTML = `
      <div>
        <div class="font-semibold text-slate-800">${title}</div>
        <div class="text-[10px] font-mono text-emerald-700">${badge}</div>
      </div>
      <div class="font-mono font-bold text-emerald-700">${amount}</div>
    `;
    ledger.appendChild(row);
  }

  function applySessionToBalances(view) {
    if (!view || !view.budget) return;
    const bal = parseFloat(view.budget.balance || "0");
    demoState.agentBalance = bal;
    const consumed = parseFloat(view.budget.spent || view.editor?.consumed_total || "0");
    demoState.creatorEarnings = parseFloat(view.editor?.consumed_total || consumed || "0");
    demoState.agentPaid = view.editor?.charged_reads ?? demoState.agentPaid;
    if (view.human_check) demoState.humanReads = 1;
  }

  function hydrateComparison(view) {
    const box = document.getElementById("agentSynthesisBox");
    if (!box || !view?.comparison) return;
    box.classList.remove("hidden");
    const comp = view.comparison;
    box.innerHTML = `
      <div class="font-semibold text-emerald-300">${comp.mode_label || "Comparativa generada"}</div>
      <p class="text-slate-200 leading-relaxed"><strong>${comp.headline || ""}</strong></p>
      <p class="text-slate-200 leading-relaxed text-[11px]">${comp.summary || ""}</p>
    `;
  }

  function syncDemoUI() {
    const counter = document.getElementById("stepCounter");
    if (counter) counter.textContent = `${demoState.step} / 12`;
    const badge = document.getElementById("agentBudgetBadge");
    if (badge) badge.textContent = `Saldo: $${demoState.agentBalance.toFixed(2)} MXN`;
    const bar = document.getElementById("agentBudgetBar");
    if (bar) bar.style.width = `${(demoState.agentBalance / 10) * 100}%`;
    const earn = document.getElementById("creatorEarnings");
    if (earn) earn.textContent = `$${demoState.creatorEarnings.toFixed(2)} MXN`;
    const hr = document.getElementById("creatorHumanReads");
    if (hr) hr.textContent = String(demoState.humanReads);
    const ap = document.getElementById("creatorAgentPaid");
    if (ap) ap.textContent = String(demoState.agentPaid);

    for (let i = 1; i <= 12; i++) {
      const pill = document.getElementById(`rail-${i}`);
      if (!pill) continue;
      if (i < demoState.step) {
        pill.className =
          "h-7 rounded-lg border border-emerald-200 bg-emerald-50 text-[11px] font-mono font-semibold text-emerald-700 flex items-center justify-center transition-colors";
      } else if (i === demoState.step) {
        pill.className =
          "h-7 rounded-lg border border-slate-900 bg-slate-900 text-[11px] font-mono font-semibold text-white flex items-center justify-center transition-colors";
      } else {
        pill.className =
          "h-7 rounded-lg border border-slate-200 bg-white text-[11px] font-mono font-semibold text-slate-500 flex items-center justify-center transition-colors";
      }
    }
  }

  async function prepareStep(stepNum) {
    try {
      if (stepNum === 1) {
        apiSession = await service.humanCheck("A");
        applySessionToBalances(apiSession);
        if (apiSession.human_check?.title) {
          articlesData.A.title = apiSession.human_check.title;
        }
      } else if (stepNum === 4) {
        apiSession = await service.startMission();
        applySessionToBalances(apiSession);
      } else if (stepNum === 5) {
        apiSession = await service.approve();
        demoState.creatorEarnings = parseFloat(apiSession.editor?.consumed_total || "0");
        demoState.agentPaid = apiSession.editor?.charged_reads ?? 2;
      }
    } catch (err) {
      const narr = document.getElementById("stepNarration");
      if (narr) {
        narr.innerHTML = `<span class="text-red-600">No se pudo conectar con la demo real: ${err.message}. Prueba <code>?mode=mock</code> o ejecuta <code>make demo</code>.</span>`;
      }
      stopAuto();
      throw err;
    }
  }

  const steps = [
    {
      title: "Paso 1: Lector humano entra gratis",
      desc: "Una persona abre el Artículo A en Crónica Regia. WordPress responde HTTP 200 OK y el lector accede sin muros de pago.",
      run: () => {
        selectHumanArticle("A");
        demoState.humanReads = 1;
        const st = apiSession?.human_check?.status || 200;
        logAgent("info", `# Humano navega /articulo-a → HTTP ${st} OK ($0.00 MXN)`);
        highway()?.spawnHuman();
      },
    },
    {
      title: "Paso 2: El agente solicita el mismo artículo",
      desc: "El agente de IA compatible solicita el Artículo A en formato Markdown para investigar rentas en Monterrey.",
      run: () => logAgent("cmd", "GET /cronicaregia/articulo-a.md Accept: text/markdown"),
    },
    {
      title: "Paso 3: El servidor responde HTTP 402",
      desc: "Peaje 402 detecta al agente y devuelve HTTP 402 Payment Required con el precio de $5.00 MXN.",
      run: () => {
        logAgent("warn", "← HTTP/1.1 402 Payment Required | crawler-price: 5.00 MXN");
        setArtStatus("A", "402 · $5", "text-amber-400");
      },
    },
    {
      title: "Paso 4: Solicitud de recarga CoDi de $10 MXN",
      desc: "El agente solicita a su dueño una recarga simulada CoDi de $10.00 MXN con tope de $5.00 MXN por artículo.",
      run: () => {
        document.getElementById("codiApprovalCard")?.classList.remove("hidden");
        const amt = apiSession?.pending_request?.amount || "10.00";
        logAgent("warn", `→ Esperando autorización CoDi (simulada) por $${amt} MXN...`);
      },
    },
    {
      title: "Paso 5: Usuario aprueba la simulación CoDi",
      desc: "El dueño aprueba el cobro CoDi simulado. El agente recibe $10.00 MXN de saldo disponible para Crónica Regia.",
      run: () => {
        document.getElementById("codiApprovalCard")?.classList.add("hidden");
        const bal =
          apiSession?.editor?.topups_total || apiSession?.budget?.topup || apiSession?.budget?.balance || "10.00";
        demoState.agentBalance = parseFloat(bal) || 10;
        logAgent("ok", `✓ Recarga CoDi (simulada) confirmada: Saldo $${bal} MXN`);
      },
    },
    {
      title: "Paso 6: Agente adquiere el Artículo A ($5 MXN)",
      desc: "El precio ($5) está dentro del tope. El agente liquida $5.00 MXN, recibe el Markdown y el creador cobra en vivo.",
      run: () => {
        demoState.agentBalance = parseFloat(apiSession?.budget?.balance || "5");
        if (demoState.agentPaid < 1) demoState.agentPaid = 1;
        demoState.creatorEarnings = Math.min(5, demoState.creatorEarnings || 5);
        setArtStatus("A", "Pagado ✓", "text-emerald-400");
        logAgent("ok", "← HTTP 200 OK · Pagado $5.00 MXN (Artículo A)");
        addLedgerRow("Artículo A (Zona Tec/Contry)", "+$5.00 MXN", "CoDi Liquidado");
        highway()?.spawnAgent();
      },
    },
    {
      title: "Paso 7: Relectura gratuita del Artículo A",
      desc: "El agente vuelve a consultar el Artículo A para verificar cifras. Al ya haberlo adquirido, la relectura cuesta $0.00 MXN.",
      run: () => {
        logAgent("cmd", "GET /cronicaregia/articulo-a.md (Relectura con token)");
        logAgent("ok", "← HTTP 200 OK · Relectura gratuita ($0.00 MXN)");
      },
    },
    {
      title: "Paso 8: Intento en Artículo C ($8 MXN) rechazado",
      desc: "El agente consulta el Artículo C ($8.00 MXN), pero su política de presupuesto lo frena al superar el límite de $5.00 MXN.",
      run: () => {
        selectHumanArticle("C");
        setArtStatus("C", "Bloqueado ($8)", "text-red-400");
        logAgent("cmd", "GET /cronicaregia/articulo-c.md");
        logAgent("err", "← HTTP 402 ($8.00 MXN) · Excede tope de $5.00 → Omitido");
        highway()?.spawnBlocked();
      },
    },
    {
      title: "Paso 9: Agente adquiere el Artículo B ($5 MXN)",
      desc: "El agente evalúa el Artículo B ($5.00 MXN), cumple su presupuesto y completa la compra dejando su saldo en $0.00 MXN.",
      run: () => {
        selectHumanArticle("B");
        demoState.agentBalance = parseFloat(apiSession?.budget?.balance || "0");
        demoState.creatorEarnings = parseFloat(apiSession?.editor?.consumed_total || "10");
        demoState.agentPaid = apiSession?.editor?.charged_reads ?? 2;
        setArtStatus("B", "Pagado ✓", "text-emerald-400");
        logAgent("ok", "← HTTP 200 OK · Pagado $5.00 MXN (Artículo B) · Saldo: $0.00");
        addLedgerRow("Artículo B (San Jerónimo)", "+$5.00 MXN", "CoDi Liquidado");
        highway()?.spawnAgent();
      },
    },
    {
      title: "Paso 10: Comparativa generada con fuentes pagadas",
      desc: "El agente entrega la comparativa de colonias en Monterrey respaldada por los dos artículos adquiridos legalmente.",
      run: () => {
        hydrateComparison(apiSession);
        logAgent("ok", "✓ Síntesis completada usando Artículo A y Artículo B.");
      },
    },
    {
      title: "Paso 11: Editor visualiza los ingresos en WordPress",
      desc: "Crónica Regia refleja $10.00 MXN generados por 2 consultas de IA mientras sus lectores humanos siguieron leyendo gratis.",
      run: () => {
        const top = apiSession?.editor?.topups_total || "10.00";
        const cons = apiSession?.editor?.consumed_total || "10.00";
        logAgent("info", `# Panel WordPress: recarga $${top}, consumido $${cons} (sesión aislada)`);
        demoState.creatorEarnings = parseFloat(cons);
      },
    },
    {
      title: "Paso 12: Comprobante detallado entregado al usuario",
      desc: "El dueño del agente recibe el desglose transparente de cada peso gastado y las fuentes que hicieron posible la respuesta.",
      run: () => {
        document.getElementById("openReceiptBtn")?.classList.remove("hidden");
        logAgent("ok", "✓ Comprobante CoDi listo para revisión.");
      },
    },
  ];

  async function advanceStep() {
    if (demoState.busy || demoState.step >= 12) {
      stopAuto();
      return;
    }
    demoState.busy = true;
    const next = demoState.step + 1;
    try {
      await prepareStep(next);
      demoState.step = next;
      const current = steps[next - 1];
      const titleEl = document.getElementById("stepTitle");
      const narrEl = document.getElementById("stepNarration");
      if (titleEl) titleEl.textContent = current.title;
      if (narrEl) narrEl.textContent = current.desc;
      current.run();
      syncDemoUI();
      if (demoState.step === 12) stopAuto();
    } finally {
      demoState.busy = false;
    }
  }

  function stopAuto() {
    if (demoState.autoTimer) {
      clearInterval(demoState.autoTimer);
      demoState.autoTimer = null;
    }
    const icon = document.getElementById("demoAutoIcon");
    const label = document.getElementById("demoAutoLabel");
    if (icon) icon.textContent = "▶";
    if (label) label.textContent = "Ejecutar secuencia automática";
  }

  async function resetDemo() {
    stopAuto();
    try {
      await service.reset();
    } catch (_) {
      /* mock o demo sin backend */
    }
    apiSession = null;
    demoState = {
      step: 0,
      humanReads: 0,
      agentBalance: 0,
      creatorEarnings: 0,
      agentPaid: 0,
      autoTimer: null,
      busy: false,
    };
    document.getElementById("stepTitle").textContent = "Paso 0 / 12 — Listo para iniciar la demostración";
    document.getElementById("stepNarration").innerHTML =
      'Haz clic en <strong>Ejecutar secuencia automática</strong> o en <strong>Siguiente paso →</strong> para ver cómo un humano lee gratis mientras el agente negocia pagos HTTP 402 vía CoDi.';
    document.getElementById("codiApprovalCard")?.classList.add("hidden");
    document.getElementById("agentSynthesisBox")?.classList.add("hidden");
    document.getElementById("openReceiptBtn")?.classList.add("hidden");
    const term = document.getElementById("agentTerminal");
    if (term) term.innerHTML = '<div class="text-slate-500">&gt; Esperando inicio de misión...</div>';
    const ledger = document.getElementById("creatorLedger");
    if (ledger) {
      ledger.innerHTML =
        '<p class="text-slate-400 italic">Aún no se registran cobros HTTP 402 en esta sesión.</p>';
    }
    setArtStatus("A", "Pendiente", "text-slate-400");
    setArtStatus("B", "Pendiente", "text-slate-400");
    setArtStatus("C", "Pendiente", "text-slate-400");
    selectHumanArticle("A");
    syncDemoUI();
  }

  document.getElementById("demoNextBtn")?.addEventListener("click", () => {
    stopAuto();
    advanceStep();
  });

  document.getElementById("approveCodiBtn")?.addEventListener("click", async () => {
    if (demoState.step === 4) {
      stopAuto();
      await advanceStep();
    }
  });

  document.getElementById("demoAutoBtn")?.addEventListener("click", () => {
    if (demoState.autoTimer) {
      stopAuto();
      return;
    }
    if (demoState.step >= 12) resetDemo();
    const icon = document.getElementById("demoAutoIcon");
    const label = document.getElementById("demoAutoLabel");
    if (icon) icon.textContent = "❚❚";
    if (label) label.textContent = "Pausar secuencia";
    advanceStep();
    demoState.autoTimer = setInterval(() => {
      if (demoState.step === 4) return;
      advanceStep();
    }, 2800);
  });

  document.getElementById("demoResetBtn")?.addEventListener("click", () => resetDemo());

  const receiptModal = document.getElementById("receiptModal");
  const receiptBody = document.getElementById("receiptModalBody");

  async function openReceipt() {
    if (!receiptModal) return;
    receiptModal.classList.remove("hidden");
    if (!receiptBody) return;
    receiptBody.innerHTML = '<p class="text-slate-400">Cargando comprobante…</p>';
    try {
      const data = await service.fetchReceipt();
      const lines = Array.isArray(data.movements) ? data.movements : data.lines || [];
      let html = "";
      if (data.simulation || data.environment === "simulation") {
        html += `<div class="text-amber-700 text-[11px] mb-2">${data.simulation_label || "Simulación bancaria CoDi local"}</div>`;
      }
      if (lines.length) {
        lines.forEach((row) => {
          html += `<div class="flex justify-between py-1 border-b border-dashed border-slate-100"><span>${row.label || row.type}</span><span class="font-semibold">${row.amount || ""}</span></div>`;
        });
      } else {
        html += `
          <div class="flex justify-between"><span>Recarga autorizada</span><span class="font-semibold">$10.00 MXN</span></div>
          <div class="flex justify-between"><span>Artículo A</span><span>-$5.00 MXN</span></div>
          <div class="flex justify-between text-emerald-700"><span>Relectura A</span><span>$0.00 MXN</span></div>
          <div class="flex justify-between text-red-600"><span>Artículo C (tope)</span><span>Omitido</span></div>
          <div class="flex justify-between"><span>Artículo B</span><span>-$5.00 MXN</span></div>
          <div class="flex justify-between pt-2 font-bold border-t border-slate-200"><span>Total al creador</span><span>$10.00 MXN</span></div>`;
      }
      receiptBody.innerHTML = html;
    } catch (_) {
      receiptBody.innerHTML = "<p>No se pudo cargar el recibo JSON. Revisa que <code>make demo</code> esté activo.</p>";
    }
  }

  document.getElementById("openReceiptBtn")?.addEventListener("click", openReceipt);
  document.getElementById("closeReceiptBtn")?.addEventListener("click", () => receiptModal?.classList.add("hidden"));
  document.getElementById("closeReceiptBtn2")?.addEventListener("click", () => receiptModal?.classList.add("hidden"));
  receiptModal?.addEventListener("click", (e) => {
    if (e.target === receiptModal) receiptModal.classList.add("hidden");
  });

  const mobileMenuBtn = document.getElementById("mobileMenuBtn");
  const mobileMenu = document.getElementById("mobileMenu");
  mobileMenuBtn?.addEventListener("click", () => mobileMenu?.classList.toggle("hidden"));

  service.getSession().catch(() => {});
  selectHumanArticle("A");
  syncDemoUI();
})();