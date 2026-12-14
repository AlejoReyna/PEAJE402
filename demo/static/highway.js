/* Peaje 402 · Autopista isométrica del hero (requestAnimationFrame + getPointAtLength) */
(function () {
  const svgNS = "http://www.w3.org/2000/svg";
  const packetsLayer = document.getElementById("packetsLayer");
  const humanPath = document.getElementById("humanPath");
  const agentPath = document.getElementById("agentPath");
  const rejectPath = document.getElementById("rejectPath");
  if (!packetsLayer || !humanPath || !agentPath || !rejectPath) return;

  const scannerBeam = document.getElementById("scannerBeam");
  const scannerLed = document.getElementById("scannerLed");
  const scannerPulseRing = document.getElementById("scannerPulseRing");
  const codiPillBg = document.getElementById("codiPillBg");
  const codiPillText = document.getElementById("codiPillText");

  const humanLen = humanPath.getTotalLength();
  const agentLen = agentPath.getTotalLength();
  const rejectLen = rejectPath.getTotalLength();

  let flowRunning = true;
  const packets = [];
  let lastTime = performance.now();
  let autoSpawnTimer = 0;
  let pillResetTimer = null;

  function pulseScanner(isError) {
    if (!scannerBeam || !scannerPulseRing || !scannerLed || !codiPillBg || !codiPillText) return;
    scannerBeam.setAttribute("opacity", "1");
    scannerPulseRing.setAttribute("opacity", "0.85");
    scannerPulseRing.classList.add("scanner-ring");

    if (isError) {
      scannerLed.setAttribute("fill", "#DC2626");
      scannerPulseRing.setAttribute("fill", "#DC2626");
      codiPillBg.setAttribute("fill", "#FEF2F2");
      codiPillBg.setAttribute("stroke", "#EF4444");
      codiPillText.setAttribute("fill", "#B91C1C");
      codiPillText.textContent = "Excede tope: $8.00 MXN";
    } else {
      scannerLed.setAttribute("fill", "#16A34A");
      scannerPulseRing.setAttribute("fill", "#EA580C");
      codiPillBg.setAttribute("fill", "#FFF7ED");
      codiPillBg.setAttribute("stroke", "#F97316");
      codiPillText.setAttribute("fill", "#C2410C");
      codiPillText.textContent = "CoDi Validated: $5.00 MXN";
    }

    if (pillResetTimer) clearTimeout(pillResetTimer);
    pillResetTimer = setTimeout(() => {
      scannerBeam.setAttribute("opacity", "0");
      scannerPulseRing.setAttribute("opacity", "0");
      scannerPulseRing.classList.remove("scanner-ring");
      scannerLed.setAttribute("fill", "#F97316");
      codiPillBg.setAttribute("fill", "#FFF7ED");
      codiPillBg.setAttribute("stroke", "#F97316");
      codiPillText.setAttribute("fill", "#C2410C");
      codiPillText.textContent = "CoDi Validated: $5.00 MXN";
    }, 1150);
  }

  function createIsometricCube(type) {
    const g = document.createElementNS(svgNS, "g");
    const palette = {
      human: { top: "#86EFAC", left: "#4ADE80", right: "#16A34A", stroke: "#15803D" },
      agent: { top: "#FDBA74", left: "#FB923C", right: "#EA580C", stroke: "#C2410C" },
      blocked: { top: "#FCA5A5", left: "#F87171", right: "#DC2626", stroke: "#991B1B" },
    }[type];

    const shadow = document.createElementNS(svgNS, "ellipse");
    shadow.setAttribute("cx", "0");
    shadow.setAttribute("cy", "11");
    shadow.setAttribute("rx", "10");
    shadow.setAttribute("ry", "4.5");
    shadow.setAttribute("fill", "#0F172A");
    shadow.setAttribute("opacity", "0.12");

    const top = document.createElementNS(svgNS, "polygon");
    top.setAttribute("points", "0,-10 10,-4.5 0,1 -10,-4.5");
    top.setAttribute("fill", palette.top);
    top.setAttribute("stroke", palette.stroke);
    top.setAttribute("stroke-width", "0.9");

    const left = document.createElementNS(svgNS, "polygon");
    left.setAttribute("points", "-10,-4.5 0,1 0,11 -10,5.5");
    left.setAttribute("fill", palette.left);
    left.setAttribute("stroke", palette.stroke);
    left.setAttribute("stroke-width", "0.9");

    const right = document.createElementNS(svgNS, "polygon");
    right.setAttribute("points", "0,1 10,-4.5 10,5.5 0,11");
    right.setAttribute("fill", palette.right);
    right.setAttribute("stroke", palette.stroke);
    right.setAttribute("stroke-width", "0.9");

    const ridge = document.createElementNS(svgNS, "polyline");
    ridge.setAttribute("points", "-9,-4 0,1 9,-4");
    ridge.setAttribute("fill", "none");
    ridge.setAttribute("stroke", "#FFFFFF");
    ridge.setAttribute("stroke-width", "0.8");
    ridge.setAttribute("opacity", "0.65");

    g.appendChild(shadow);
    g.appendChild(left);
    g.appendChild(right);
    g.appendChild(top);
    g.appendChild(ridge);
    packetsLayer.appendChild(g);
    return g;
  }

  function spawnPacket(type, initialProgress) {
    const el = createIsometricCube(type);
    packets.push({
      type,
      el,
      progress: initialProgress || 0,
      speed: type === "human" ? 0.165 : 0.135,
      passedGate: (initialProgress || 0) > 0.56,
      diverting: false,
      divertProgress: 0,
    });
  }

  spawnPacket("human", 0.16);
  spawnPacket("human", 0.54);
  spawnPacket("human", 0.86);
  spawnPacket("agent", 0.22);
  spawnPacket("agent", 0.78);

  function animateHighway(now) {
    const dt = Math.min((now - lastTime) / 1000, 0.06);
    lastTime = now;

    if (flowRunning) {
      autoSpawnTimer += dt;
      if (autoSpawnTimer >= 1.85) {
        autoSpawnTimer = 0;
        spawnPacket(Math.random() < 0.52 ? "human" : "agent", 0);
      }

      for (let i = packets.length - 1; i >= 0; i--) {
        const p = packets[i];
        if (p.type === "human") {
          p.progress += p.speed * dt;
          if (p.progress >= 1) {
            p.el.remove();
            packets.splice(i, 1);
            continue;
          }
          const pt = humanPath.getPointAtLength(p.progress * humanLen);
          p.el.setAttribute("transform", `translate(${pt.x.toFixed(1)}, ${(pt.y - 5).toFixed(1)})`);
        } else if (!p.diverting) {
          p.progress += p.speed * dt;
          if (!p.passedGate && p.progress >= 0.51) {
            p.passedGate = true;
            if (p.type === "blocked") {
              p.diverting = true;
              pulseScanner(true);
            } else {
              pulseScanner(false);
            }
          }
          if (p.progress >= 1) {
            p.el.remove();
            packets.splice(i, 1);
            continue;
          }
          const pt = agentPath.getPointAtLength(Math.min(p.progress, 1) * agentLen);
          p.el.setAttribute("transform", `translate(${pt.x.toFixed(1)}, ${(pt.y - 5).toFixed(1)})`);
        } else {
          p.divertProgress += 0.52 * dt;
          if (p.divertProgress >= 1) {
            p.el.remove();
            packets.splice(i, 1);
            continue;
          }
          const pt = rejectPath.getPointAtLength(p.divertProgress * rejectLen);
          p.el.setAttribute("transform", `translate(${pt.x.toFixed(1)}, ${(pt.y - 5).toFixed(1)})`);
          p.el.setAttribute("opacity", String((1 - p.divertProgress * 0.85).toFixed(2)));
        }
      }
    }
    requestAnimationFrame(animateHighway);
  }
  requestAnimationFrame(animateHighway);

  const spawnHumanBtn = document.getElementById("spawnHumanBtn");
  const spawnAgentOkBtn = document.getElementById("spawnAgentOkBtn");
  const spawnAgentBlockBtn = document.getElementById("spawnAgentBlockBtn");
  const toggleFlowBtn = document.getElementById("toggleFlowBtn");

  if (spawnHumanBtn) spawnHumanBtn.addEventListener("click", () => spawnPacket("human", 0));
  if (spawnAgentOkBtn) spawnAgentOkBtn.addEventListener("click", () => spawnPacket("agent", 0));
  if (spawnAgentBlockBtn) spawnAgentBlockBtn.addEventListener("click", () => spawnPacket("blocked", 0));
  if (toggleFlowBtn) {
    toggleFlowBtn.addEventListener("click", () => {
      flowRunning = !flowRunning;
      const label = document.getElementById("toggleFlowLabel");
      if (label) label.textContent = flowRunning ? "Pausar" : "Reanudar";
    });
  }

  window.PeajeHighway = {
    spawnHuman: () => spawnPacket("human", 0),
    spawnAgent: () => spawnPacket("agent", 0),
    spawnBlocked: () => spawnPacket("blocked", 0),
  };
})();