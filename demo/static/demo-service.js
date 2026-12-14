/* Capa de servicios desacoplada: mock (UI local) o API (WordPress + backend reales vía /demo/api/*) */
(function () {
  async function apiRequest(method, path, payload) {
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
      const err = new Error(data.message || `HTTP ${resp.status}`);
      err.code = data.error;
      throw err;
    }
    return data;
  }

  function MockDemoService() {
    this.session = null;
  }

  MockDemoService.prototype.getSession = async function () {
    return { mode: "mock", simulation: true };
  };

  MockDemoService.prototype.reset = async function () {
    this.session = null;
    return {};
  };

  MockDemoService.prototype.humanCheck = async function () {
    return { human_check: { status: 200, cost: "0.00" } };
  };

  MockDemoService.prototype.startMission = async function () {
    return { phase: "awaiting_approval", pending_request: { amount: "10.00" } };
  };

  MockDemoService.prototype.approve = async function () {
    return {
      phase: "completed",
      budget: { balance: "0.00", topup: "10.00", max_article: "5.00" },
      editor: {
        topups_total: "10.00",
        consumed_total: "10.00",
        charged_reads: 2,
        free_rereads: 1,
        pending_balance: "0.00",
        movements: [],
      },
      comparison: null,
    };
  };

  MockDemoService.prototype.fetchReceipt = async function () {
    return {
      simulation: true,
      lines: [],
    };
  };

  function ApiDemoService() {
    this.lastView = null;
  }

  ApiDemoService.prototype.getSession = async function () {
    this.lastView = await apiRequest("GET", "/demo/api/session");
    return this.lastView;
  };

  ApiDemoService.prototype.reset = async function () {
    this.lastView = await apiRequest("POST", "/demo/api/reset", {
      budget_topup: "10.00",
      max_article: "5.00",
      daily_cap: "10.00",
    });
    return this.lastView;
  };

  ApiDemoService.prototype.humanCheck = async function (articleKey) {
    this.lastView = await apiRequest("POST", "/demo/api/human-check", {
      article_key: articleKey || "A",
    });
    return this.lastView;
  };

  ApiDemoService.prototype.startMission = async function () {
    this.lastView = await apiRequest("POST", "/demo/api/start", {});
    return this.lastView;
  };

  ApiDemoService.prototype.approve = async function () {
    this.lastView = await apiRequest("POST", "/demo/api/approve", {});
    return this.lastView;
  };

  ApiDemoService.prototype.fetchReceipt = async function () {
    return apiRequest("GET", "/demo/api/receipt");
  };

  function createDemoService() {
    const params = new URLSearchParams(window.location.search);
    const mode = (params.get("mode") || window.PEAJE_DEMO_MODE || "api").toLowerCase();
    if (mode === "mock") return new MockDemoService();
    return new ApiDemoService();
  }

  window.PeajeDemoService = { create: createDemoService, apiRequest };
})();