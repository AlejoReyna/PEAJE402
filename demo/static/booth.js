/* ============================================================================
   Peaje 402 · Caseta animada
   La caseta no tiene reloj propio: cada movimiento corresponde a un paso real
   que devolvió el servidor (/demo/api/*), con su campo «event». Si llegan varios
   pasos juntos, se reproducen en orden. Con «reducir movimiento» se muestra la
   posición final de cada paso sin animación.
   ============================================================================ */

(function () {
  const svg = document.getElementById("stage");
  if (!svg) return;

  const NS = "http://www.w3.org/2000/svg";
  const $ = (id) => document.getElementById(id);
  const back = $("booth-back");
  const front = $("booth-front");
  const arm = $("booth-arm");
  const ticker = $("booth-ticker");
  const replayBtn = $("booth-replay");
  const reduce = window.matchMedia ? window.matchMedia("(prefers-reduced-motion: reduce)") : { matches: false };

  function clone(id) {
    const g = document.createElementNS(NS, "g");
    const c = $(id).cloneNode(true);
    c.removeAttribute("id");
    c.style.display = "";
    g.appendChild(c);
    return g;
  }

  const person = clone("tpl-person");
  const car = clone("tpl-car");
  back.appendChild(person);
  back.appendChild(car);
  const legs = person.querySelectorAll("rect");

  const HZ = 318;
  const BAR = 470;
  const roadX = (y) => ({ l: 440 - ((y - HZ) * 440) / 402, r: 560 + ((y - HZ) * 440) / 402 });
  const sc = (y) => (((120 + ((y - HZ) * 880) / 402) / 1000) * 1.3);
  const ease = (t) => (t < 0.5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2);
  const lerp = (a, b, k) => a + (b - a) * k;

  const pose = {
    personY: 330,
    personOn: false,
    carY: 330,
    carDX: 0,
    carOpacity: 0,
    armAngle: 0,
    stride: 0,
  };

  function draw() {
    // Persona, carril izquierdo
    const py = pose.personY;
    const pr = roadX(py);
    const px = (pr.l + 500) / 2 + 10;
    person.setAttribute("transform", `translate(${px.toFixed(1)} ${py.toFixed(1)}) scale(${sc(py).toFixed(3)})`);
    person.style.opacity = pose.personOn ? "1" : "0";
    const sw = Math.sin(pose.stride) * 6;
    legs[0].setAttribute("y", (-70 + sw).toFixed(1));
    legs[1].setAttribute("y", (-70 - sw).toFixed(1));

    // Coche del agente, carril derecho
    const cy = pose.carY;
    const cr = roadX(cy);
    const cx = (500 + cr.r) / 2 + pose.carDX;
    car.setAttribute("transform", `translate(${cx.toFixed(1)} ${cy.toFixed(1)}) scale(${(sc(cy) * 0.95).toFixed(3)})`);
    car.style.opacity = String(pose.carOpacity);
    if (cy > BAR + 4 && car.parentNode !== front) front.appendChild(car);
    if (cy <= BAR + 4 && car.parentNode !== back) back.appendChild(car);

    // Pluma y semáforo
    arm.setAttribute("transform", `translate(543 470) rotate(${pose.armAngle.toFixed(1)})`);
    const open = pose.armAngle < -10;
    $("booth-red").setAttribute("fill", open ? "#3a4250" : "#ff5a36");
    $("booth-green").setAttribute("fill", open ? "#3ddc6f" : "#3a4250");
  }

  // Interpola valores de «pose». Con movimiento reducido salta al final.
  function tween(to, ms, onFrame) {
    return new Promise((resolve) => {
      if (reduce.matches || ms <= 0) {
        Object.assign(pose, to);
        draw();
        resolve();
        return;
      }
      const from = {};
      for (const k of Object.keys(to)) from[k] = pose[k];
      const t0 = performance.now();
      function step(now) {
        const k = Math.min(1, (now - t0) / ms);
        const e = ease(k);
        for (const key of Object.keys(to)) {
          if (typeof to[key] === "number") pose[key] = lerp(from[key], to[key], e);
        }
        if (onFrame) onFrame(now - t0);
        draw();
        if (k < 1) requestAnimationFrame(step);
        else {
          Object.assign(pose, to);
          draw();
          resolve();
        }
      }
      requestAnimationFrame(step);
    });
  }

  const pause = (ms) => (reduce.matches ? Promise.resolve() : new Promise((r) => setTimeout(r, ms)));

  function bubble(id, on, title, sub) {
    const el = $(id);
    if (title !== undefined) el.firstChild.nodeValue = title;
    if (sub !== undefined) el.querySelector("small").textContent = sub;
    el.classList.toggle("on", on);
  }

  function phone(on, { amount, label, tone } = {}) {
    const el = $("booth-phone");
    if (amount !== undefined) $("booth-phone-amt").textContent = `$${amount}`;
    const btn = $("booth-approve");
    if (label !== undefined) btn.textContent = label;
    btn.dataset.tone = tone || "";
    el.classList.toggle("on", on);
  }

  let income = 0;
  function setIncome(cents) {
    income = cents;
    $("booth-income-amt").textContent = `$${(cents / 100).toFixed(2)}`;
    $("booth-income").classList.toggle("on", cents > 0);
  }

  function setBalance(value) {
    if (value !== undefined && value !== null && value !== "") $("booth-balance").textContent = `$${value}`;
  }

  function say(text) {
    ticker.textContent = text;
  }

  const toCents = (v) => Math.round(parseFloat(String(v || "0").replace(/[+\-$]/g, "")) * 100) || 0;

  let carAtBarrier = false;

  async function carArrives() {
    if (carAtBarrier) return;
    Object.assign(pose, { carY: 330, carDX: 0, carOpacity: 1 });
    draw();
    await tween({ carY: BAR - 6 }, 1500);
    carAtBarrier = true;
  }

  async function carPasses() {
    await tween({ armAngle: -80 }, 550);
    await tween({ carY: 980 }, 1500);
    await tween({ armAngle: 0 }, 450);
    Object.assign(pose, { carY: 330, carOpacity: 0 });
    carAtBarrier = false;
    draw();
  }

  async function carTurnsBack() {
    await tween({ carDX: 420, carOpacity: 0 }, 900);
    Object.assign(pose, { carY: 330, carDX: 0 });
    carAtBarrier = false;
    draw();
  }

  function articlePrice(key) {
    const cat = (lastState && lastState.catalog) || [];
    const art = cat.find((a) => a.key === key);
    return art ? art.price : "";
  }

  // Un paso real del servidor -> una escena.
  async function play(step) {
    setBalance(step.balance);
    say(step.title);
    const art = step.article ? `Artículo ${step.article}` : "";
    switch (step.event) {
      case "human_free":
        pose.personOn = true;
        pose.personY = 330;
        await tween({ personY: 760 }, 2600, (ms) => {
          pose.stride = ms / 120;
        });
        pose.personOn = false;
        draw();
        break;
      case "agent_402":
        await carArrives();
        bubble("booth-b402", true, "HTTP 402", `${art} · $${articlePrice(step.article)} MXN`);
        await pause(700);
        break;
      case "codi_push": {
        const amt = (lastState && lastState.pending_request && lastState.pending_request.amount) || (lastState && lastState.budget.topup) || "";
        phone(true, { amount: amt, label: "Esperando aprobación", tone: "pending" });
        await pause(400);
        break;
      }
      case "codi_paid":
        phone(true, { label: "Pago aprobado", tone: "ok" });
        setIncome(income + toCents(step.cost));
        await pause(900);
        phone(false);
        bubble("booth-b402", false);
        break;
      case "codi_rejected":
        phone(true, { label: "Rechazado · sin cobro", tone: "bad" });
        await pause(900);
        phone(false);
        bubble("booth-b402", false);
        if (carAtBarrier) await carTurnsBack();
        break;
      case "charge":
        await carArrives();
        bubble("booth-b402", false);
        bubble("booth-b200", true, "200 OK", `${art} · −$${String(step.cost || "").replace("-", "")} · saldo $${step.balance}`);
        await carPasses();
        bubble("booth-b200", false);
        break;
      case "reread":
        await carArrives();
        bubble("booth-b200", true, "Relectura gratis", `${art} · $0.00 · saldo $${step.balance}`);
        await carPasses();
        bubble("booth-b200", false);
        break;
      case "blocked_price":
        await carArrives();
        bubble("booth-bstop", true, "No pasa", `${art} cuesta $${articlePrice(step.article)} y el tope es $${lastState ? lastState.budget.max_article : ""}`);
        await pause(1300);
        bubble("booth-bstop", false);
        await carTurnsBack();
        break;
      case "blocked_budget":
        await carArrives();
        bubble("booth-bstop", true, "No pasa", `${art}: sin saldo y sin segundo cobro CoDi`);
        await pause(1300);
        bubble("booth-bstop", false);
        await carTurnsBack();
        break;
      case "done":
        say(`${step.title}. ${step.detail}`);
        break;
      default:
        break;
    }
  }

  function resetScene() {
    Object.assign(pose, { personY: 330, personOn: false, carY: 330, carDX: 0, carOpacity: 0, armAngle: 0 });
    carAtBarrier = false;
    ["booth-b402", "booth-b200", "booth-bstop"].forEach((id) => bubble(id, false));
    phone(false);
    setIncome(0);
    draw();
  }

  // Pose fija que corresponde al último paso, sin animar (al recargar la página).
  function settle(steps) {
    resetScene();
    let cents = 0;
    for (const s of steps) if (s.event === "codi_paid") cents += toCents(s.cost);
    setIncome(cents);
    const last = steps[steps.length - 1];
    if (!last) return;
    setBalance(last.balance);
    say(last.event === "done" ? `${last.title}. ${last.detail}` : last.title);
    if (last.event === "agent_402" || last.event === "codi_push") {
      Object.assign(pose, { carY: BAR - 6, carOpacity: 1 });
      carAtBarrier = true;
      bubble("booth-b402", true, "HTTP 402", `Artículo ${last.article || "A"} · $${articlePrice(last.article || "A")} MXN`);
    }
    if (last.event === "codi_push" && lastState && lastState.pending_request) {
      phone(true, { amount: lastState.pending_request.amount, label: "Esperando aprobación", tone: "pending" });
    }
    draw();
  }

  let lastState = null;
  let shownSeq = 0;
  let queue = [];
  let playing = false;
  let generation = 0;

  async function drain() {
    if (playing) return;
    playing = true;
    replayBtn.hidden = true;
    const gen = generation;
    while (queue.length && gen === generation) {
      const s = queue.shift();
      await play(s);
    }
    playing = false;
    if (lastState && lastState.steps && lastState.steps.length) replayBtn.hidden = false;
  }

  window.addEventListener("peaje:state", (ev) => {
    const st = ev.detail;
    const first = lastState === null;
    lastState = st;
    const cat = st.catalog || [];
    if (cat.length) $("booth-price").textContent = `$${parseFloat(cat[0].price)} MXN · CoDi`;
    $("booth-phone-site").textContent = st.site ? st.site.name : "";
    const steps = st.steps || [];
    const maxSeq = steps.length ? steps[steps.length - 1].seq || steps.length : 0;

    if (maxSeq < shownSeq || (maxSeq === 0 && shownSeq !== 0)) {
      // La sesión se reinició en el servidor.
      generation += 1;
      queue = [];
      shownSeq = 0;
      resetScene();
      say("La caseta espera. Pulsa «Dale $10 a un agente» para empezar.");
    }
    if (first) {
      settle(steps);
      shownSeq = maxSeq;
      replayBtn.hidden = steps.length === 0;
      return;
    }
    const fresh = steps.filter((s) => (s.seq || 0) > shownSeq);
    shownSeq = maxSeq;
    if (fresh.length) {
      queue.push(...fresh);
      drain();
    }
  });

  replayBtn.addEventListener("click", () => {
    if (!lastState) return;
    generation += 1;
    queue = [];
    playing = false;
    resetScene();
    queue.push(...(lastState.steps || []));
    drain();
  });

  resetScene();
})();
