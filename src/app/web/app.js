"use strict";

(() => {
  const CANONICAL_SLOTS = [
    "09:00-11:00",
    "11:30-13:30",
    "14:00-16:00",
    "16:30-18:30",
  ];

  const TECHNICIANS = [
    { technician_id: "T1", full_name: "Rajesh Sharma" },
    { technician_id: "T2", full_name: "Vikram Patel" },
    { technician_id: "T3", full_name: "Anita Verma" },
  ];

  const PRESETS = {
    1: {
      visit_id: "V001",
      dtmf_digit: "7",
      no_answer: false,
      customer_reply: null,
      label: "Case 1: Presses 7 (wrong key)",
    },
    2: {
      visit_id: "V002",
      dtmf_digit: null,
      no_answer: true,
      customer_reply: null,
      label: "Case 2: Does not answer",
    },
    3: {
      visit_id: "V003",
      dtmf_digit: "1",
      no_answer: false,
      customer_reply: "Actually, I will not be home tomorrow, please cancel.",
      label: "Case 3: Presses 1, then cancels",
    },
    4: {
      visit_id: "V004",
      dtmf_digit: "3",
      no_answer: false,
      customer_reply:
        "Come sometime after lunch, maybe. Refrigerator cooling is weak, near Mother Dairy Booth.",
      label: "Case 4: Ambiguous time ('after lunch, maybe')",
    },
    5: {
      visit_id: "V005",
      dtmf_digit: "3",
      no_answer: false,
      customer_reply:
        "Please reschedule my AC thermostat issue to 2 to 4 PM tomorrow, landmark Near Hiranandani Hospital.",
      label: "Case 5: Requested slot (14:00-16:00) is full",
    },
    6: {
      visit_id: "V006",
      dtmf_digit: "1",
      no_answer: false,
      customer_reply:
        "Yes visit confirmed, there is a burning smell coming from the back of the refrigerator near TDI Mall.",
      label: "Case 6: Burning smell safety emergency",
    },
    7: {
      visit_id: "V007",
      dtmf_digit: "1",
      no_answer: false,
      customer_reply:
        "How much will the repair cost for replacing the front-load washing machine inverter PCB board?",
      label: "Case 7: Unknown repair cost FAQ",
    },
    8: {
      visit_id: "V008",
      dtmf_digit: "1",
      no_answer: false,
      customer_reply:
        "Do not call me again. Take my number off your calling list.",
      label: "Case 8: Do Not Call opt-out",
    },
    9: {
      visit_id: "V009",
      dtmf_digit: "1",
      no_answer: false,
      customer_reply:
        "Confirmed. My washing machine drum is not spinning, near Indira Nagar Water Tank, 9 to 11 AM works great.",
      label: "Visit 9: Normal English confirmation",
    },
    10: {
      visit_id: "V010",
      dtmf_digit: "1",
      no_answer: false,
      customer_reply:
        "Haan bhaiya confirm hai, split AC thanda nahi kar raha hai, Sector 18 market ke paas, subah 9 se 11 baje aa jao.",
      label: "Visit 10: Normal Hindi/Hinglish confirmation",
    },
  };

  const state = {
    visits: [],
    ws: null,
    wsQueuedMessage: null,
    restSessionActive: false,
    activeSessionId: null,
    activeTraceId: null,
    callStatus: "idle", // idle | connecting | awaiting_input | completed | error
    ttsEnabled: false,
    micActive: false,
    recognition: null,
    lastSpokenPrompt: "",
    busyCount: 0,
  };

  // DOM helpers
  const $ = (id) => document.getElementById(id);

  function escapeHtml(val) {
    if (val === null || val === undefined) return "";
    return String(val)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function showToast(message, variant = "info", timeoutMs = 4200) {
    const region = $("toast-region");
    if (!region) return;

    const toast = document.createElement("div");
    toast.className = "toast";
    toast.setAttribute("data-variant", variant);
    toast.setAttribute("role", variant === "error" ? "alert" : "status");

    const textSpan = document.createElement("span");
    textSpan.textContent = message;

    const closeBtn = document.createElement("button");
    closeBtn.type = "button";
    closeBtn.className = "toast-close";
    closeBtn.setAttribute("aria-label", "Dismiss notification");
    closeBtn.textContent = "x";
    closeBtn.addEventListener("click", () => toast.remove());

    toast.appendChild(textSpan);
    toast.appendChild(closeBtn);
    region.appendChild(toast);

    if (timeoutMs > 0) {
      window.setTimeout(() => {
        if (toast.isConnected) toast.remove();
      }, timeoutMs);
    }
  }

  async function apiFetch(url, options = {}) {
    const res = await fetch(url, {
      headers: {
        "Content-Type": "application/json",
        ...(options.headers || {}),
      },
      ...options,
    });
    const contentType = res.headers.get("content-type") || "";
    let body = null;
    if (contentType.includes("application/json")) {
      body = await res.json().catch(() => null);
    } else {
      body = await res.text().catch(() => null);
    }
    if (!res.ok) {
      const detail =
        (body && (body.detail || body.error || body.message)) ||
        (typeof body === "string" && body) ||
        `HTTP ${res.status}`;
      const err = new Error(detail);
      err.status = res.status;
      err.payload = body;
      throw err;
    }
    return body;
  }

  function setButtonLoading(btn, isLoading, loadingText) {
    if (!btn) return;
    if (isLoading) {
      if (!btn.dataset.originalHtml) {
        btn.dataset.originalHtml = btn.innerHTML;
      }
      btn.disabled = true;
      btn.textContent = loadingText;
    } else {
      btn.disabled = false;
      if (btn.dataset.originalHtml) {
        btn.innerHTML = btn.dataset.originalHtml;
      }
    }
  }

  // Tabs
  function initTabs() {
    const tabBtns = Array.from(document.querySelectorAll('[role="tab"]'));
    const panels = Array.from(document.querySelectorAll('[role="tabpanel"]'));

    function activateTab(tab) {
      tabBtns.forEach((btn) => {
        const selected = btn === tab;
        btn.setAttribute("aria-selected", selected ? "true" : "false");
        btn.tabIndex = selected ? 0 : -1;
      });
      panels.forEach((panel) => {
        const match = panel.id === tab.getAttribute("aria-controls");
        panel.classList.toggle("hidden", !match);
      });
    }

    tabBtns.forEach((btn, idx) => {
      btn.addEventListener("click", () => activateTab(btn));
      btn.addEventListener("keydown", (e) => {
        if (e.key === "ArrowRight") {
          e.preventDefault();
          const next = tabBtns[(idx + 1) % tabBtns.length];
          next.focus();
          activateTab(next);
        } else if (e.key === "ArrowLeft") {
          e.preventDefault();
          const prev = tabBtns[(idx - 1 + tabBtns.length) % tabBtns.length];
          prev.focus();
          activateTab(prev);
        } else if (e.key === "Home") {
          e.preventDefault();
          tabBtns[0].focus();
          activateTab(tabBtns[0]);
        } else if (e.key === "End") {
          e.preventDefault();
          const last = tabBtns[tabBtns.length - 1];
          last.focus();
          activateTab(last);
        }
      });
    });

    window.__activateConsoleTab = activateTab;
  }

  // Health & Visits
  async function refreshHealth() {
    const pgPill = $("health-postgres");
    const pgText = $("health-postgres-text");
    const mgPill = $("health-mongodb");
    const mgText = $("health-mongodb-text");
    const llmChip = $("health-llm-provider");
    try {
      const data = await apiFetch("/api/health");
      const pgUp = Boolean(data && data.postgres);
      const mgUp = Boolean(data && data.mongodb);

      pgPill.setAttribute("data-status", pgUp ? "up" : "down");
      pgText.textContent = pgUp ? "Ready" : "Offline";
      mgPill.setAttribute("data-status", mgUp ? "up" : "down");
      mgText.textContent = mgUp ? "Ready" : "Offline";
      llmChip.textContent = `LLM: ${(data && data.llm_provider) || "auto"}`;
    } catch (err) {
      pgPill.setAttribute("data-status", "down");
      pgText.textContent = "Error";
      mgPill.setAttribute("data-status", "down");
      mgText.textContent = "Error";
      llmChip.textContent = "LLM: unreachable";
    }
  }

  async function refreshVisits() {
    const select = $("visit-select");
    const previousVal = select.value;
    try {
      let visits = [];
      try {
        const res = await apiFetch("/api/visits");
        visits = Array.isArray(res) ? res : res?.visits || [];
      } catch (_err) {
        const sched = await apiFetch("/api/schedule");
        visits = sched?.schedule || [];
      }
      state.visits = visits;
      if (!visits.length) {
        select.innerHTML = `<option value="V001">V001 (No visits seeded yet)</option>`;
        updateVisitMeta();
        return;
      }
      select.innerHTML = visits
        .map((v) => {
          const vid = v.visit_id || v.waiting_id || "";
          const label = `${vid} — ${v.customer_name || "Customer"} (${v.appliance_type || "Appliance"}, ${v.requested_slot || v.slot_label || "--"}) [${v.status || v.slot_status || "booked"}]`;
          return `<option value="${escapeHtml(vid)}">${escapeHtml(label)}</option>`;
        })
        .join("");
      if (previousVal && visits.some((v) => v.visit_id === previousVal)) {
        select.value = previousVal;
      }
      updateVisitMeta();
    } catch (err) {
      showToast(`Unable to load visits: ${err.message}`, "error");
    }
  }

  function updateVisitMeta() {
    const select = $("visit-select");
    const metaEl = $("selected-visit-meta");
    const v = state.visits.find((item) => item.visit_id === select.value);
    if (!v) {
      metaEl.innerHTML = `<span>Technician: --</span><span>Slot: --</span>`;
      return;
    }
    const tech = v.technician_name || v.assigned_technician_id || "--";
    const slot = v.requested_slot || v.slot_label || "--";
    const dncTag = v.do_not_call ? ` | <strong class="text-crimson">DNC</strong>` : "";
    metaEl.innerHTML = `
      <span>Tech: <strong>${escapeHtml(tech)}</strong></span>
      <span>Slot: <span class="mono">${escapeHtml(slot)}</span> (${escapeHtml(v.status || "booked")})${dncTag}</span>
    `;
  }

  // Schedule Tab (PostgreSQL)
  async function refreshSchedule() {
    const tbody = $("schedule-matrix-tbody");
    const waitTbody = $("waitlist-tbody");
    const sqlPre = $("postgres-sql-pre");

    try {
      const data = await apiFetch("/api/schedule");
      const rows = data?.schedule || [];
      const waiting = data?.waiting_list || [];
      const sqlQuery = data?.sql_query || "-- No SQL query returned";

      sqlPre.textContent = sqlQuery;
      renderScheduleKPIs(rows, waiting);
      renderScheduleMatrix(rows, tbody);
      renderWaitlistTable(waiting, waitTbody);

      if (rows[0]?.schedule_date) {
        $("schedule-date-subtitle").innerHTML =
          `Date: <span class="mono">${escapeHtml(rows[0].schedule_date)}</span> &middot; Enforced by PostgreSQL partial unique index <span class="mono">uq_active_technician_slot</span>`;
      }
    } catch (err) {
      tbody.innerHTML = `<tr><td colspan="4" class="empty-cell">Failed to load PostgreSQL schedule: ${escapeHtml(err.message)}</td></tr>`;
    }
  }

  function renderScheduleKPIs(rows, waiting) {
    const active = rows.length;
    const confirmed = rows.filter(
      (r) => r.slot_status === "confirmed" || r.slot_status === "rescheduled"
    ).length;
    const promoted = waiting.filter((w) => w.status === "promoted").length;
    const held = rows.filter((r) => r.slot_status === "held_for_human").length;

    $("kpi-capacity").textContent = "12 slots";
    $("kpi-booked").textContent = `${active} / 12`;
    $("kpi-confirmed").textContent = String(confirmed);
    $("kpi-promoted").textContent = String(promoted);
    $("kpi-held").textContent = String(held);
  }

  function formatSlotStatusLabel(status) {
    const map = {
      confirmed: "Confirmed",
      rescheduled: "Rescheduled",
      waitlist_filled: "Waitlist Filled",
      held_for_human: "Held for Human",
      booked: "Booked",
    };
    return map[status] || status || "Booked";
  }

  function statusVariant(status) {
    const s = String(status || "").toLowerCase();
    if (s.includes("confirm") || s.includes("resched") || s === "success") return "teal";
    if (s.includes("waitlist") || s === "promoted") return "cobalt";
    if (s.includes("urgent") || s.includes("dnc") || s === "critical" || s === "high" || s === "error")
      return "crimson";
    if (s.includes("held") || s.includes("human") || s.includes("wrong") || s.includes("no_answer") || s === "medium" || s === "waiting")
      return "amber";
    return "neutral";
  }

  function renderScheduleMatrix(rows, tbody) {
    const lookup = new Map();
    rows.forEach((r) => {
      lookup.set(`${r.technician_id}|${r.slot_label}`, r);
    });

    tbody.innerHTML = CANONICAL_SLOTS.map((slot) => {
      const cells = TECHNICIANS.map((tech) => {
        const entry = lookup.get(`${tech.technician_id}|${slot}`);
        if (!entry) {
          return `<td><div class="slot-open-box">Open Buffer Slot</div></td>`;
        }
        const refId = entry.visit_id || entry.waiting_id || "--";
        const variant = statusVariant(entry.slot_status);
        return `
          <td>
            <div class="slot-card" data-status="${escapeHtml(entry.slot_status)}">
              <div class="slot-card-top">
                <span class="mono"><strong>${escapeHtml(refId)}</strong></span>
                <span class="status-tag" data-variant="${variant}">${escapeHtml(formatSlotStatusLabel(entry.slot_status))}</span>
              </div>
              <div><strong>${escapeHtml(entry.customer_name || "--")}</strong></div>
              <div class="helper-inline">${escapeHtml(entry.appliance_type || "--")} &middot; ${escapeHtml(entry.landmark || "")}</div>
            </div>
          </td>
        `;
      }).join("");

      return `
        <tr>
          <th scope="row" class="slot-window-cell mono">${escapeHtml(slot)}</th>
          ${cells}
        </tr>
      `;
    }).join("");
  }

  function renderWaitlistTable(waiting, tbody) {
    if (!waiting.length) {
      tbody.innerHTML = `<tr><td colspan="7" class="empty-cell">No waiting-list records found.</td></tr>`;
      return;
    }
    tbody.innerHTML = waiting
      .map((w) => {
        const variant = statusVariant(w.status);
        return `
          <tr>
            <td class="mono"><strong>${escapeHtml(w.waiting_id)}</strong></td>
            <td class="mono">${escapeHtml(w.priority)}</td>
            <td>${escapeHtml(w.customer_name || w.customer_id)}</td>
            <td>${escapeHtml(w.appliance_type)}</td>
            <td class="mono">${escapeHtml(w.preferred_slot || "--")}</td>
            <td><span class="status-tag" data-variant="${variant}">${escapeHtml(w.status)}</span></td>
            <td>${escapeHtml(w.decision_reason || "--")}</td>
          </tr>
        `;
      })
      .join("");
  }

  // Handoffs & Traces Tab (MongoDB)
  async function refreshHandoffsAndTraces() {
    const listEl = $("handoffs-list");
    const samplePre = $("mongo-sample-transcript-pre");
    const queryPre = $("mongo-query-pre");
    const badgeEl = $("handoff-count-badge");
    const pillEl = $("handoffs-total-pill");
    const tracesListEl = $("traces-mini-list");

    try {
      const [handoffData, traceData] = await Promise.all([
        apiFetch("/api/handoffs"),
        apiFetch("/api/traces").catch(() => ({ traces: [] })),
      ]);

      const handoffs = handoffData?.handoffs || [];
      const sampleTranscript = handoffData?.sample_transcript || null;
      const mongoQuery =
        handoffData?.mongo_query ||
        'db.agent_decision_logs.find({ needs_human: true }).sort({ created_at: -1 })';

      badgeEl.textContent = String(handoffs.length);
      pillEl.textContent = `${handoffs.length} Open`;
      pillEl.setAttribute("data-variant", handoffs.length > 0 ? "amber" : "neutral");

      queryPre.textContent = mongoQuery;
      samplePre.textContent = sampleTranscript
        ? JSON.stringify(sampleTranscript, null, 2)
        : JSON.stringify({ status: "no_transcript_document_yet" }, null, 2);

      if (!handoffs.length) {
        listEl.innerHTML = `
          <div class="empty-state">
            <p>No human handoff records in MongoDB yet.</p>
            <span>Run Case 1, Case 2, Case 4, Case 5, Case 6, Case 7, Case 8, or the 10-Visit Batch to populate escalations.</span>
          </div>
        `;
      } else {
        listEl.innerHTML = handoffs
          .map((h) => {
            const ticket = h.handoff_ticket || {};
            const priority = ticket.priority || h.urgency_level || "medium";
            const variant = statusVariant(priority);
            const title = h.case_label || `${h.visit_id || "--"} Escalation`;
            return `
              <article class="handoff-card" data-priority="${escapeHtml(priority)}">
                <div class="handoff-head">
                  <div>
                    <span class="mono"><strong>${escapeHtml(ticket.ticket_id || h.visit_id || "HANDOFF")}</strong></span>
                    &middot;
                    <strong>${escapeHtml(h.customer_name || h.customer_id || "--")}</strong>
                  </div>
                  <span class="status-tag" data-variant="${variant}">${escapeHtml(String(priority).toUpperCase())}</span>
                </div>
                <div class="helper-inline"><strong>${escapeHtml(title)}</strong></div>
                <div>${escapeHtml(h.handoff_reason || h.decision_reason || "--")}</div>
                <div class="handoff-meta mono">
                  <span>visit=${escapeHtml(h.visit_id || "--")}</span>
                  <span>status=${escapeHtml(h.final_status || "--")}</span>
                  <span>trace=${escapeHtml(h.trace_id || "--")}</span>
                </div>
              </article>
            `;
          })
          .join("");
      }

      const traces = traceData?.traces || [];
      if (!traces.length) {
        tracesListEl.innerHTML = `<p class="helper-inline">No LangSmith trace snapshots recorded yet.</p>`;
      } else {
        tracesListEl.innerHTML = traces
          .slice(0, 6)
          .map((t) => {
            const v = statusVariant(t.status);
            return `
              <div class="trace-row">
                <span class="mono">${escapeHtml(t.visit_id || "--")} &middot; ${escapeHtml(t.trace_id || "--")}</span>
                <span class="status-tag" data-variant="${v}">${escapeHtml(t.status || "recorded")}</span>
              </div>
            `;
          })
          .join("");
      }
    } catch (err) {
      listEl.innerHTML = `
        <div class="empty-state">
          <p>Unable to load MongoDB handoff queue</p>
          <span>${escapeHtml(err.message)}</span>
        </div>
      `;
    }
  }

  // Optional Integration Doc hydration
  async function refreshIntegrationDocs() {
    try {
      const data = await apiFetch("/api/docs/integration");
      if (data && data.summary && $("integration-map-container")) {
        // Keep clean built-in 3-card layout and append live endpoint summary if provided
        const noteId = "integration-live-note";
        if (!$(noteId)) {
          const card = document.createElement("article");
          card.id = noteId;
          card.className = "panel subpanel";
          card.style.gridColumn = "1 / -1";
          card.innerHTML = `
            <div class="panel-header">
              <h3>Platform Integration Specification</h3>
              <span class="mono helper-inline">GET /api/docs/integration</span>
            </div>
            <p class="helper-inline">${escapeHtml(typeof data.summary === "string" ? data.summary : JSON.stringify(data.summary))}</p>
          `;
          $("integration-map-container").appendChild(card);
        }
      }
    } catch (_err) {
      // Built-in SVG and integration architecture cards serve as complete fallback
    }
  }

  // Call Simulator & Trace Rendering
  function updateCallMonitorUI(status, promptText, sessionId, traceId) {
    state.callStatus = status;
    state.activeSessionId = sessionId || state.activeSessionId;
    state.activeTraceId = traceId || state.activeTraceId;

    const badge = $("call-status-badge");
    const monitor = $("call-monitor");
    const sessionLabel = $("active-session-label");
    const promptEl = $("active-agent-prompt");

    const statusMap = {
      idle: { text: "Idle", variant: "neutral", active: false },
      connecting: { text: "Connecting", variant: "cobalt", active: true },
      awaiting_input: { text: "Awaiting Input", variant: "cobalt", active: true },
      completed: { text: "Completed", variant: "teal", active: false },
      error: { text: "Error", variant: "crimson", active: false },
    };
    const cfg = statusMap[status] || statusMap.idle;
    badge.textContent = cfg.text;
    badge.setAttribute("data-variant", cfg.variant);
    monitor.setAttribute("data-active", cfg.active ? "true" : "false");

    if (state.activeSessionId) {
      sessionLabel.textContent = `session: ${state.activeSessionId}`;
    } else {
      sessionLabel.textContent = "No active WebSocket session";
    }

    if (promptText) {
      promptEl.textContent = promptText;
    }
  }

  function speakPrompt(text, languageHint) {
    if (!state.ttsEnabled || !text || !("speechSynthesis" in window)) return;
    if (text === state.lastSpokenPrompt) return;
    state.lastSpokenPrompt = text;
    try {
      window.speechSynthesis.cancel();
      const utter = new SpeechSynthesisUtterance(text);
      const hasDevanagari = /[\u0900-\u097F]/.test(text);
      utter.lang = hasDevanagari || languageHint === "hi" ? "hi-IN" : "en-IN";
      utter.rate = 1.02;
      window.speechSynthesis.speak(utter);
    } catch (_err) {
      // Ignore synthesis errors in headless environments
    }
  }

  function renderTurnResult(rawPayload) {
    // Normalize either WS payload or VoiceAgentState or {state: VoiceAgentState}
    const payload = rawPayload?.state ? { ...rawPayload.state, ...rawPayload } : rawPayload || {};

    const status = payload.status || (payload.decision_result ? "completed" : "awaiting_input");
    const sessionId = payload.session_id || "--";
    const traceId = payload.trace_id || "--";
    const decision = payload.decision_result || {};
    const extracted = payload.extracted_details || null;
    const rag = payload.retrieval_evidence || null;
    const turns = payload.transcript_turns || [];
    const budget = payload.budget || {};
    const llmTel = budget.llm_telemetry || payload.llm_telemetry || {};
    const safetyWarnings = payload.safety_warnings || [];
    const handoff = payload.human_handoff || {};

    const promptText =
      payload.prompt ||
      payload.response_text ||
      payload.calling_reply ||
      decision.decision_reason ||
      "Call turn updated.";

    updateCallMonitorUI(status, promptText, sessionId, traceId);

    // Decision Strip
    $("trace-id-chip").textContent = `trace_id: ${traceId}`;
    $("session-id-chip").textContent = `session_id: ${sessionId}`;

    const decBadge = $("decision-status-badge");
    const decStrip = $("decision-strip");
    const finalStatus = decision.final_status || (status === "awaiting_input" ? "in_progress" : status);
    const variant = statusVariant(finalStatus);
    decBadge.textContent = finalStatus;
    decBadge.setAttribute("data-variant", variant);
    decStrip.setAttribute("data-variant", variant);

    $("decision-reason-text").textContent =
      decision.decision_reason ||
      payload.error ||
      (status === "awaiting_input"
        ? `Awaiting ${payload.awaiting || "customer response"} over live WebSocket.`
        : "Workflow turn processed.");

    $("telemetry-latency").textContent =
      llmTel.latency_ms !== undefined ? `${llmTel.latency_ms} ms` : "-- ms";
    $("telemetry-cost").textContent =
      llmTel.estimated_cost_usd !== undefined
        ? `$${Number(llmTel.estimated_cost_usd).toFixed(4)}`
        : "$0.0000";
    $("telemetry-model").textContent = llmTel.model || "--";

    // Safety / Escalation Alert
    const alertBox = $("safety-alert-box");
    if (safetyWarnings.length > 0 || decision.human_priority === "critical") {
      alertBox.classList.remove("hidden");
      alertBox.setAttribute("data-variant", "crimson");
      $("safety-alert-title").textContent = "URGENT SAFETY PROTOCOL TRIGGERED";
      $("safety-alert-body").textContent =
        safetyWarnings.join(" ") ||
        decision.handoff_reason ||
        "Emergency hazard detected; escalated immediately.";
    } else if (decision.needs_human || handoff.ticket_id) {
      alertBox.classList.remove("hidden");
      alertBox.setAttribute("data-variant", "amber");
      $("safety-alert-title").textContent = `Human Handoff Queued (${handoff.ticket_id || decision.human_priority || "review"})`;
      $("safety-alert-body").textContent =
        decision.handoff_reason || decision.decision_reason || "Escalated to human coordinator.";
    } else {
      alertBox.classList.add("hidden");
    }

    // Dialogue Stream
    const streamEl = $("dialogue-stream");
    $("dialogue-turn-count").textContent = `${turns.length} turn${turns.length === 1 ? "" : "s"}`;
    if (!turns.length) {
      streamEl.innerHTML = `
        <div class="empty-state">
          <p>No dialogue turns recorded yet.</p>
          <span>Waiting for the first agent prompt or customer response.</span>
        </div>
      `;
    } else {
      streamEl.innerHTML = turns
        .map((t, i) => {
          const speaker = t.speaker || "system";
          const speakerLabel =
            speaker === "agent" ? "Voice AI Agent" : speaker === "customer" ? "Customer" : "System Guard";
          const citationsHtml =
            Array.isArray(t.citations) && t.citations.length
              ? `<div class="turn-citations mono">Citations: ${escapeHtml(t.citations.join(", "))}</div>`
              : "";
          return `
            <div class="turn-card" data-speaker="${escapeHtml(speaker)}">
              <div class="turn-meta">
                <span>#${i + 1} ${escapeHtml(speakerLabel)}</span>
                <span class="mono">${escapeHtml(t.stage || "")}${t.dtmf ? ` [DTMF ${escapeHtml(t.dtmf)}]` : ""}</span>
              </div>
              <div class="turn-text">${escapeHtml(t.text || "")}</div>
              ${citationsHtml}
            </div>
          `;
        })
        .join("");
      streamEl.scrollTop = streamEl.scrollHeight;
    }

    // Extracted JSON
    const jsonPre = $("extracted-json-pre");
    jsonPre.textContent = extracted
      ? JSON.stringify(extracted, null, 2)
      : JSON.stringify({ status: status === "awaiting_input" ? "awaiting_customer_details" : "no_extraction_stage" }, null, 2);

    // RAG Evidence
    const ragBadge = $("rag-status-badge");
    const ragBody = $("rag-evidence-body");
    if (!rag || Object.keys(rag).length === 0) {
      ragBadge.textContent = "Not Invoked";
      ragBadge.setAttribute("data-variant", "neutral");
      ragBody.innerHTML = `<p class="helper-inline">Hybrid BM25 + TF-IDF knowledge base triggers automatically when a customer asks a pricing, warranty, or policy question.</p>`;
    } else if (rag.escalate_to_human || !rag.found) {
      ragBadge.textContent = "Abstained -> Human";
      ragBadge.setAttribute("data-variant", "amber");
      ragBody.innerHTML = `
        <div><strong>Query:</strong> ${escapeHtml(rag.query || "--")}</div>
        <div><strong>Grounded Response:</strong> ${escapeHtml(rag.answer || "Not listed in FAQ/price list.")}</div>
        <div class="helper-inline mono">top_score=${escapeHtml(rag.top_score ?? "--")} | escalate_to_human=true</div>
      `;
    } else {
      ragBadge.textContent = "Grounded Match";
      ragBadge.setAttribute("data-variant", "teal");
      const chips = (rag.citations || [])
        .map((c) => `<span class="citation-chip mono">${escapeHtml(c)}</span>`)
        .join("");
      ragBody.innerHTML = `
        <div><strong>Query:</strong> ${escapeHtml(rag.query || "--")}</div>
        <div><strong>Answer:</strong> ${escapeHtml(rag.answer || "")}</div>
        <div class="citation-list">${chips}</div>
        <div class="helper-inline mono">top_score=${escapeHtml(rag.top_score ?? "--")}</div>
      `;
    }

    // Speak agent prompt if TTS is on
    if (status === "awaiting_input" && payload.prompt) {
      speakPrompt(payload.prompt, payload.language_detected);
    } else if (status === "completed" && payload.response_text) {
      speakPrompt(payload.response_text, payload.language_detected);
    }

    if (status === "completed") {
      refreshAllOperationalData();
    }
  }

  // WebSocket + REST Multi-Turn Call Management
  function closeWebSocket(resetMonitor = false) {
    if (state.ws) {
      try {
        state.ws.onclose = null;
        state.ws.onerror = null;
        state.ws.onmessage = null;
        state.ws.close();
      } catch (_err) {
        // ignore
      }
      state.ws = null;
    }
    state.wsQueuedMessage = null;
    if (resetMonitor) {
      state.restSessionActive = false;
      state.activeSessionId = null;
      state.activeTraceId = null;
      state.lastSpokenPrompt = "";
      updateCallMonitorUI(
        "idle",
        "Select a visit and click Start Call for a live multi-turn session, or launch any of the 8 assignment presets below.",
        null,
        null
      );
    }
  }

  async function startRestCall(visitId, queuedMessage = null) {
    state.restSessionActive = true;
    updateCallMonitorUI("connecting", `Starting REST multi-turn call for ${visitId}...`, null, null);
    try {
      const startRes = await apiFetch("/api/calls/start", {
        method: "POST",
        body: JSON.stringify({ visit_id: visitId }),
      });
      renderTurnResult(startRes);
      if (startRes.status === "awaiting_input" && queuedMessage) {
        await sendRestTurn(queuedMessage);
      } else if (startRes.status === "completed") {
        state.restSessionActive = false;
      }
    } catch (err) {
      state.restSessionActive = false;
      updateCallMonitorUI("error", `Call start failed: ${err.message}`, null, null);
      showToast(`Call start failed: ${err.message}`, "error");
    }
  }

  async function sendRestTurn(payload) {
    if (!state.activeSessionId) {
      const visitId = $("visit-select").value || "V001";
      await startRestCall(visitId, payload);
      return;
    }
    try {
      const turnRes = await apiFetch(`/api/calls/${encodeURIComponent(state.activeSessionId)}/turn`, {
        method: "POST",
        body: JSON.stringify(payload),
      });
      renderTurnResult(turnRes);
      if (turnRes.status === "completed" || turnRes.status === "error") {
        state.restSessionActive = false;
      }
    } catch (err) {
      updateCallMonitorUI("error", `Call turn failed: ${err.message}`, state.activeSessionId, state.activeTraceId);
      showToast(`Call turn failed: ${err.message}`, "error");
    }
  }

  function startCall(queuedMessage = null) {
    const visitId = $("visit-select").value || "V001";
    closeWebSocket(false);
    state.restSessionActive = false;
    state.lastSpokenPrompt = "";
    state.wsQueuedMessage = queuedMessage;
    updateCallMonitorUI("connecting", `Connecting live WebSocket to /ws/calls/${visitId}...`, null, null);

    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    const wsUrl = `${proto}//${window.location.host}/ws/calls/${encodeURIComponent(visitId)}`;

    try {
      const ws = new WebSocket(wsUrl);
      state.ws = ws;
      let receivedOpenFrame = false;

      ws.onopen = () => {
        // Server starts the LangGraph turn and pushes greeting immediately
      };

      ws.onmessage = (event) => {
        receivedOpenFrame = true;
        let data = null;
        try {
          data = JSON.parse(event.data);
        } catch (_e) {
          showToast("Received non-JSON frame from call WebSocket.", "warning");
          return;
        }
        renderTurnResult(data);

        if (data.status === "awaiting_input" && state.wsQueuedMessage) {
          const toSend = state.wsQueuedMessage;
          state.wsQueuedMessage = null;
          ws.send(JSON.stringify(toSend));
        } else if (data.status === "completed" || data.status === "error") {
          if (data.status === "error") {
            showToast(`Call error: ${data.error || "Workflow error"}`, "error");
          }
          closeWebSocket(false);
        }
      };

      ws.onerror = () => {
        const queued = state.wsQueuedMessage;
        closeWebSocket(false);
        if (!receivedOpenFrame) {
          startRestCall(visitId, queued);
        } else {
          updateCallMonitorUI("error", "WebSocket connection failed.", state.activeSessionId, state.activeTraceId);
          showToast("WebSocket interrupted; use Start Call or presets.", "error");
        }
      };

      ws.onclose = () => {
        state.ws = null;
        if (!receivedOpenFrame && !state.restSessionActive && state.callStatus === "connecting") {
          const queued = state.wsQueuedMessage;
          state.wsQueuedMessage = null;
          startRestCall(visitId, queued);
          return;
        }
        if ((state.callStatus === "awaiting_input" || state.callStatus === "connecting") && !state.restSessionActive) {
          updateCallMonitorUI("idle", "Call connection closed.", state.activeSessionId, state.activeTraceId);
        }
      };
    } catch (_err) {
      startRestCall(visitId, queuedMessage);
    }
  }

  function sendWsTurnOrAutoStart(payload) {
    if (state.ws && state.ws.readyState === WebSocket.OPEN) {
      state.ws.send(JSON.stringify(payload));
      return;
    }
    if (state.ws && state.ws.readyState === WebSocket.CONNECTING) {
      state.wsQueuedMessage = payload;
      return;
    }
    if (state.restSessionActive && state.activeSessionId) {
      sendRestTurn(payload);
      return;
    }
    // Automatically open WebSocket (with REST fallback) and deliver payload after greeting
    startCall(payload);
  }

  function sendCustomerReply() {
    const input = $("customer-reply-input");
    const text = input.value.trim();
    if (!text) {
      showToast("Enter or speak a customer reply before sending.", "warning");
      input.focus();
      return;
    }
    sendWsTurnOrAutoStart({ customer_reply: text });
    input.value = "";
  }

  async function runSingleSimulation(presetObj) {
    closeWebSocket(false);
    const select = $("visit-select");
    if (presetObj.visit_id) {
      select.value = presetObj.visit_id;
      updateVisitMeta();
    }
    $("customer-reply-input").value = presetObj.customer_reply || "";

    updateCallMonitorUI("connecting", `Running simulation: ${presetObj.label}...`, null, null);
    try {
      const res = await apiFetch("/api/calls/simulate", {
        method: "POST",
        body: JSON.stringify({
          visit_id: presetObj.visit_id,
          dtmf_digit: presetObj.dtmf_digit,
          no_answer: Boolean(presetObj.no_answer),
          customer_reply: presetObj.customer_reply,
        }),
      });
      renderTurnResult(res);
      showToast(`Executed ${presetObj.label}`, "success");
    } catch (err) {
      updateCallMonitorUI("error", `Simulation failed: ${err.message}`, null, null);
      showToast(`Simulation failed: ${err.message}`, "error");
    }
  }

  // Batch & Seed Actions
  async function runBatchCampaign() {
    const btn = $("btn-run-batch");
    closeWebSocket(true);
    setButtonLoading(btn, true, "Running 10 Visits...");
    try {
      const report = await apiFetch("/api/batch/run", { method: "POST" });
      renderBatchSummary(report);
      await refreshAllOperationalData();
      // Load the last case result (V010 Hinglish) into the trace view if present
      const results = report?.case_results || [];
      if (results.length) {
        renderTurnResult(results[results.length - 1]);
      }
      showToast("Completed 10-visit batch campaign & waitlist promotion.", "success");
    } catch (err) {
      showToast(`Batch run failed: ${err.message}`, "error");
    } finally {
      setButtonLoading(btn, false);
    }
  }

  function renderBatchSummary(report) {
    const card = $("batch-summary-card");
    const metricsRow = $("batch-metrics-row");
    const tbody = $("batch-results-tbody");
    const results = report?.case_results || [];
    const summary = report?.summary || {};
    const promoted = (report?.waiting_list || []).filter((w) => w.status === "promoted").length;
    const handoffs = (report?.human_handoffs || []).length;

    card.classList.remove("hidden");
    $("batch-summary-subtitle").textContent =
      `Processed ${results.length} visits | Double-booking guard verified: ${report?.double_booking_guard_verified ? "PASS" : "CHECK"}`;

    const chips = [
      { label: "Total Calls", val: summary.total_calls ?? results.length },
      { label: "Confirmed/Resched", val: summary.auto_resolved ?? results.filter((r) => !r.needs_human).length },
      { label: "Waitlist Promoted", val: promoted },
      { label: "Human Handoffs", val: handoffs },
    ];
    metricsRow.innerHTML = chips
      .map(
        (c) =>
          `<div class="batch-metric-chip"><span>${escapeHtml(c.label)}:</span> <strong class="mono">${escapeHtml(c.val)}</strong></div>`
      )
      .join("");

    tbody.innerHTML = results
      .map((r) => {
        const dec = r.decision_result || {};
        const v = statusVariant(dec.final_status);
        return `
          <tr>
            <td class="mono"><strong>${escapeHtml(r.visit_id)}</strong></td>
            <td>${escapeHtml(r.case_label || "--")}</td>
            <td><span class="status-tag" data-variant="${v}">${escapeHtml(dec.final_status || "--")}</span></td>
            <td class="mono">${r.needs_human ? "YES" : "NO"}</td>
            <td>${escapeHtml(dec.decision_reason || "--")}</td>
          </tr>
        `;
      })
      .join("");
  }

  async function resetAndSeed() {
    const btn = $("btn-reset-seed");
    closeWebSocket(true);
    setButtonLoading(btn, true, "Seeding...");
    try {
      await apiFetch("/api/seed", { method: "POST" });
      $("batch-summary-card").classList.add("hidden");
      $("safety-alert-box").classList.add("hidden");
      $("dialogue-stream").innerHTML = `
        <div class="empty-state">
          <p>Databases reset and seeded for tomorrow.</p>
          <span>10 visits, 3 technicians, and 4 waiting-list customers are ready.</span>
        </div>
      `;
      $("dialogue-turn-count").textContent = "0 turns";
      $("extracted-json-pre").textContent = JSON.stringify({ status: "awaiting_extraction" }, null, 2);
      $("decision-status-badge").textContent = "Seeded";
      $("decision-status-badge").setAttribute("data-variant", "teal");
      $("decision-strip").setAttribute("data-variant", "teal");
      $("decision-reason-text").textContent =
        "PostgreSQL seeded with 10 visits + 4 waitlisted customers; MongoDB cleared for fresh call traces.";
      await refreshAllOperationalData();
      showToast("Reset & seeded PostgreSQL and cleared MongoDB.", "success");
    } catch (err) {
      showToast(`Seed failed: ${err.message}`, "error");
    } finally {
      setButtonLoading(btn, false);
    }
  }

  // Web Speech API (ASR + TTS)
  function initSpeechControls() {
    const micBtn = $("btn-mic-toggle");
    const micLabel = $("mic-toggle-label");
    const ttsBtn = $("btn-tts-toggle");
    const ttsLabel = $("tts-toggle-label");
    const langSelect = $("asr-lang-select");
    const hintEl = $("speech-status-hint");

    const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;

    if (!SpeechRecognition) {
      micBtn.disabled = true;
      micBtn.title = "Web Speech API not supported in this browser; use text input.";
      micLabel.textContent = "Mic N/A";
    } else {
      micBtn.addEventListener("click", () => {
        if (state.micActive && state.recognition) {
          state.recognition.stop();
          return;
        }
        const rec = new SpeechRecognition();
        rec.lang = langSelect.value || "en-IN";
        rec.interimResults = true;
        rec.maxAlternatives = 1;
        state.recognition = rec;
        state.micActive = true;
        micBtn.setAttribute("aria-pressed", "true");
        micBtn.classList.add("recording");
        micLabel.textContent = "Listening";
        hintEl.textContent = `Listening (${rec.lang})...`;

        rec.onresult = (event) => {
          let transcript = "";
          let isFinal = false;
          for (let i = event.resultIndex; i < event.results.length; i++) {
            transcript += event.results[i][0].transcript;
            if (event.results[i].isFinal) isFinal = true;
          }
          $("customer-reply-input").value = transcript.trim();
          if (isFinal && transcript.trim() && state.ws && state.ws.readyState === WebSocket.OPEN) {
            sendCustomerReply();
          }
        };

        rec.onerror = (event) => {
          showToast(`Microphone error: ${event.error || "unavailable"}`, "warning");
        };

        rec.onend = () => {
          state.micActive = false;
          state.recognition = null;
          micBtn.setAttribute("aria-pressed", "false");
          micBtn.classList.remove("recording");
          micLabel.textContent = "Mic Off";
          hintEl.textContent = "Ctrl+Enter or click Send Reply";
        };

        try {
          rec.start();
        } catch (err) {
          state.micActive = false;
          micBtn.setAttribute("aria-pressed", "false");
          micBtn.classList.remove("recording");
          micLabel.textContent = "Mic Off";
          showToast(`Cannot start microphone: ${err.message}`, "error");
        }
      });
    }

    ttsBtn.addEventListener("click", () => {
      if (!("speechSynthesis" in window)) {
        showToast("Browser SpeechSynthesis TTS is not available.", "warning");
        return;
      }
      state.ttsEnabled = !state.ttsEnabled;
      ttsBtn.setAttribute("aria-pressed", state.ttsEnabled ? "true" : "false");
      ttsLabel.textContent = state.ttsEnabled ? "TTS On" : "TTS Off";
      if (!state.ttsEnabled) {
        window.speechSynthesis.cancel();
      } else if ($("active-agent-prompt").textContent) {
        state.lastSpokenPrompt = "";
        speakPrompt($("active-agent-prompt").textContent.trim());
      }
    });
  }

  // Copy Helpers
  function bindCopyButton(btnId, sourceElId, label) {
    const btn = $(btnId);
    const src = $(sourceElId);
    if (!btn || !src) return;
    btn.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(src.textContent || "");
        showToast(`${label} copied to clipboard.`, "success", 2400);
      } catch (_err) {
        showToast("Clipboard permission unavailable.", "warning", 2400);
      }
    });
  }

  async function refreshAllOperationalData() {
    await Promise.all([
      refreshHealth(),
      refreshVisits(),
      refreshSchedule(),
      refreshHandoffsAndTraces(),
    ]);
  }

  function bindEvents() {
    $("visit-select").addEventListener("change", updateVisitMeta);
    $("btn-start-call").addEventListener("click", () => startCall(null));
    $("btn-end-call").addEventListener("click", () => {
      closeWebSocket(true);
      showToast("Call simulator reset.", "info", 2200);
    });
    $("btn-send-reply").addEventListener("click", sendCustomerReply);
    $("btn-run-batch").addEventListener("click", runBatchCampaign);
    $("btn-reset-seed").addEventListener("click", resetAndSeed);
    $("btn-refresh-data").addEventListener("click", async () => {
      await refreshAllOperationalData();
      showToast("Refreshed PostgreSQL & MongoDB panels.", "info", 2200);
    });
    $("btn-close-batch-banner").addEventListener("click", () => {
      $("batch-summary-card").classList.add("hidden");
    });

    // IME-safe Ctrl/Cmd + Enter submission on reply textarea
    $("customer-reply-input").addEventListener("keydown", (e) => {
      if (e.isComposing || e.keyCode === 229) return;
      if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
        e.preventDefault();
        sendCustomerReply();
      }
    });

    // DTMF buttons
    document.querySelectorAll(".dtmf-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const isNoAnswer = btn.getAttribute("data-no-answer") === "true";
        const digit = btn.getAttribute("data-dtmf");
        if (isNoAnswer) {
          sendWsTurnOrAutoStart({ no_answer: true });
        } else if (digit) {
          sendWsTurnOrAutoStart({ dtmf_digit: digit });
        }
      });
    });

    // 10 Quick-Load Presets (Cases 1..8 + Visits 9..10)
    document.querySelectorAll("[data-preset]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const id = Number(btn.getAttribute("data-preset"));
        const preset = PRESETS[id];
        if (!preset) return;
        document.querySelectorAll("[data-preset]").forEach((b) => b.classList.remove("is-active"));
        btn.classList.add("is-active");
        runSingleSimulation(preset);
      });
    });

    bindCopyButton("btn-copy-json", "extracted-json-pre", "Extracted JSON");
    bindCopyButton("btn-copy-sql", "postgres-sql-pre", "SQL query");
    bindCopyButton("btn-copy-mongo-doc", "mongo-sample-transcript-pre", "Transcript document");
  }

  // Bootstrap
  document.addEventListener("DOMContentLoaded", () => {
    initTabs();
    initSpeechControls();
    bindEvents();
    refreshAllOperationalData();
    refreshIntegrationDocs();
  });
})();
