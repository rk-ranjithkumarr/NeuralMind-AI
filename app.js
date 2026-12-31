/* NeuralMind AI — Multi-Agent Platform Frontend Controller */
(() => {
  const $ = (id) => document.getElementById(id);
  const { escapeHtml, renderMarkdown, renderChartSvg } = window.NeuralMindRender;
  const Theme = window.NeuralMindTheme;

  const state = {
    conversationId: null,
    activeView: "chat",
    studioTab: "data",
    mode: "auto",
    busy: false,
    activeTaskId: null,
    activeDatasetId: null,
    settings: null,
    status: null,
    themeDraft: Theme.loadLocal(),
  };

  function toast(msg, duration = 3500) {
    const el = $("toast");
    el.textContent = msg;
    el.classList.add("show");
    clearTimeout(toast._timer);
    toast._timer = setTimeout(() => el.classList.remove("show"), duration);
  }

  async function copyText(text) {
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(text);
        return true;
      }
    } catch {}
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    const ok = document.execCommand("copy");
    ta.remove();
    return ok;
  }

  async function apiJson(url, options = {}) {
    const res = await fetch(url, options);
    const contentType = res.headers.get("content-type") || "";
    const data = contentType.includes("application/json") ? await res.json() : await res.text();
    if (!res.ok) {
      const detail = typeof data === "object" && data ? data.detail || data.message : String(data);
      throw new Error(detail || `Request failed (${res.status})`);
    }
    return data;
  }

  // -------------------------------------------------------------------------
  // Navigation & View Switching
  // -------------------------------------------------------------------------
  const VIEW_META = {
    chat: { eyebrow: "ORCHESTRATED WORKSPACE", title: "AI Workspace" },
    agents: { eyebrow: "MULTI-AGENT ENGINE", title: "Agent Control Center" },
    knowledge: { eyebrow: "HYBRID RAG PIPELINE", title: "Knowledge Base" },
    studio: { eyebrow: "ANALYTICS & CODE SANDBOX", title: "Data & Code Studio" },
    dashboard: { eyebrow: "TELEMETRY & MEMORY", title: "Intelligence Metrics" },
  };

  function switchView(viewName) {
    state.activeView = viewName;
    document.querySelectorAll(".nav-item[data-view]").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.view === viewName);
    });
    document.querySelectorAll(".view-pane").forEach((pane) => {
      pane.classList.toggle("active", pane.id === `view-${viewName}`);
    });
    const meta = VIEW_META[viewName] || VIEW_META.chat;
    $("viewEyebrow").textContent = meta.eyebrow;
    $("viewTitle").textContent = meta.title;
    $("sidebar").classList.remove("open");

    if (viewName === "agents") loadAgentsView();
    if (viewName === "knowledge") loadDocuments();
    if (viewName === "studio") loadDatasets();
    if (viewName === "dashboard") loadDashboard();
  }

  document.querySelectorAll(".nav-item[data-view]").forEach((btn) => {
    btn.addEventListener("click", () => switchView(btn.dataset.view));
  });
  $("mobileMenuBtn").addEventListener("click", () => $("sidebar").classList.toggle("open"));

  // -------------------------------------------------------------------------
  // Conversations Sidebar & Management
  // -------------------------------------------------------------------------
  async function refreshHistory() {
    try {
      const q = encodeURIComponent($("convSearch").value.trim());
      const items = await apiJson(`/api/conversations?q=${q}`);
      const list = $("historyList");
      list.innerHTML = "";
      if (!items.length) {
        list.innerHTML = `<div class="panel-muted" style="padding:10px;font-size:12px;">No matching conversations.</div>`;
        return;
      }
      items.forEach((conv) => {
        const row = document.createElement("div");
        row.className = "history-item" + (conv.id === state.conversationId ? " active" : "");

        const title = document.createElement("span");
        title.className = "history-title";
        title.textContent = conv.title || "New conversation";
        title.title = conv.title || "New conversation";
        row.addEventListener("click", () => loadConversation(conv.id));

        const actions = document.createElement("div");
        actions.className = "history-actions";

        const renameBtn = document.createElement("button");
        renameBtn.type = "button";
        renameBtn.className = "mini-action-btn";
        renameBtn.textContent = "✎";
        renameBtn.title = "Rename";
        renameBtn.addEventListener("click", async (e) => {
          e.stopPropagation();
          const next = prompt("Rename conversation:", conv.title || "");
          if (next && next.trim()) {
            try {
              await apiJson(`/api/conversations/${conv.id}`, {
                method: "PATCH",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ title: next.trim() }),
              });
              await refreshHistory();
            } catch (err) {
              toast(err.message);
            }
          }
        });

        const delBtn = document.createElement("button");
        delBtn.type = "button";
        delBtn.className = "mini-action-btn danger";
        delBtn.textContent = "✕";
        delBtn.title = "Delete conversation & data";
        delBtn.addEventListener("click", async (e) => {
          e.stopPropagation();
          if (!confirm(`Delete "${conv.title}" and its conversation-scoped documents?`)) return;
          try {
            await apiJson(`/api/conversations/${conv.id}`, { method: "DELETE" });
            if (state.conversationId === conv.id) {
              state.conversationId = null;
              $("chatMessages").innerHTML = "";
              $("welcomeScreen").style.display = "block";
            }
            await refreshHistory();
            toast("Conversation deleted.");
          } catch (err) {
            toast(err.message);
          }
        });

        actions.append(renameBtn, delBtn);
        row.append(title, actions);
        list.appendChild(row);
      });
    } catch (err) {
      toast(err.message);
    }
  }

  async function ensureConversation() {
    if (state.conversationId) return state.conversationId;
    const d = await apiJson("/api/conversations", { method: "POST" });
    state.conversationId = d.id;
    return d.id;
  }

  async function createNewConversation() {
    try {
      const d = await apiJson("/api/conversations", { method: "POST" });
      state.conversationId = d.id;
      $("chatMessages").innerHTML = "";
      $("welcomeScreen").style.display = "block";
      $("attachmentLine").textContent = "";
      switchView("chat");
      await refreshHistory();
    } catch (err) {
      toast(err.message);
    }
  }

  async function loadConversation(cid) {
    try {
      state.conversationId = cid;
      switchView("chat");
      const msgs = await apiJson(`/api/conversations/${cid}/messages`);
      const box = $("chatMessages");
      box.innerHTML = "";
      if (msgs.length) {
        $("welcomeScreen").style.display = "none";
        msgs.forEach((m, idx) => renderMessageRow(m.role, m.content, m.metadata || {}, idx === msgs.length - 1));
        $("chatScroll").scrollTop = $("chatScroll").scrollHeight;
      } else {
        $("welcomeScreen").style.display = "block";
      }
      await refreshHistory();
    } catch (err) {
      toast(err.message);
    }
  }

  $("newChatBtn").addEventListener("click", createNewConversation);
  $("convSearch").addEventListener("input", () => {
    clearTimeout($("convSearch")._t);
    $("convSearch")._t = setTimeout(refreshHistory, 200);
  });

  $("exportConvBtn").addEventListener("click", async () => {
    if (!state.conversationId) return toast("Select or start a conversation first.");
    try {
      const md = await apiJson(`/api/conversations/${state.conversationId}/export?format=markdown`);
      const blob = new Blob([md], { type: "text/markdown;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `neuralmind-${state.conversationId.slice(0, 8)}.md`;
      a.click();
      URL.revokeObjectURL(url);
      toast("Conversation exported as Markdown.");
    } catch (err) {
      toast(err.message);
    }
  });

  $("clearConvBtn").addEventListener("click", async () => {
    if (!state.conversationId) return toast("No active conversation.");
    if (!confirm("Clear all messages in the current conversation?")) return;
    try {
      await apiJson(`/api/conversations/${state.conversationId}/clear`, { method: "POST" });
      $("chatMessages").innerHTML = "";
      $("welcomeScreen").style.display = "block";
      await refreshHistory();
      toast("Conversation cleared.");
    } catch (err) {
      toast(err.message);
    }
  });

  // -------------------------------------------------------------------------
  // Chat Rendering, Trace Timeline & SSE Streaming
  // -------------------------------------------------------------------------
  function createTraceElement(collapsed = false) {
    const card = document.createElement("div");
    card.className = "trace-card";

    const head = document.createElement("div");
    head.className = "trace-header";
    const title = document.createElement("div");
    title.className = "trace-title";
    title.innerHTML = `<span class="status-badge RUNNING">Orchestrating</span><span>Multi-Agent Execution Plan</span>`;
    const toggleTxt = document.createElement("span");
    toggleTxt.className = "panel-muted";
    toggleTxt.style.fontSize = "11px";
    toggleTxt.textContent = collapsed ? "Show details ▾" : "Hide details ▴";
    head.append(title, toggleTxt);

    const body = document.createElement("div");
    body.className = "trace-body" + (collapsed ? " collapsed" : "");

    head.addEventListener("click", () => {
      body.classList.toggle("collapsed");
      toggleTxt.textContent = body.classList.contains("collapsed") ? "Show details ▾" : "Hide details ▴";
    });

    card.append(head, body);
    return { card, title, body };
  }

  function updateTraceContent(traceObj, { plan, agentRuns, verification, sources }) {
    const { title, body } = traceObj;
    const isDone = verification || (plan && plan.status === "COMPLETED");
    const statusCls = plan?.status === "FAILED" ? "FAILED" : plan?.status === "CANCELLED" ? "CANCELLED" : isDone ? "COMPLETED" : "RUNNING";
    const statusLabel = verification
      ? `${verification.verdict} ${verification.score}/100`
      : plan?.status || "RUNNING";

    title.innerHTML = `<span class="status-badge ${escapeHtml(statusCls)}">${escapeHtml(statusLabel)}</span><span>Agent Pipeline${plan?.steps?.length ? ` (${plan.steps.length} specialist steps)` : ""}</span>`;

    const parts = [];
    if (plan?.strategy) {
      parts.push(`<div class="plan-strategy"><strong>Strategy:</strong> ${escapeHtml(plan.strategy)}</div>`);
    }
    if (plan?.steps?.length) {
      const stepsHtml = plan.steps
        .map(
          (s) =>
            `<span class="status-badge ${escapeHtml(s.status)}">${escapeHtml(s.agent_name.replace("_agent", ""))}: ${escapeHtml(s.status)}</span>`
        )
        .join("");
      parts.push(`<div class="agent-pills">${stepsHtml}</div>`);
    } else if (agentRuns?.length) {
      const runsHtml = agentRuns
        .map(
          (r) =>
            `<span class="status-badge ${escapeHtml(r.status)}">${escapeHtml(r.role)}: ${escapeHtml(r.status)} (${r.duration_ms || 0}ms)</span>`
        )
        .join("");
      parts.push(`<div class="agent-pills">${runsHtml}</div>`);
    }

    if (verification?.evidence_breakdown) {
      const eb = verification.evidence_breakdown;
      parts.push(
        `<div class="panel-muted" style="font-size:11.5px;">Evidence: <strong>${eb.evidence || 0}</strong> · Interpretation: <strong>${eb.interpretation || 0}</strong> · Unverified: <strong>${eb.unverified || 0}</strong> — ${escapeHtml(verification.summary || "")}</div>`
      );
    }

    if (sources?.length) {
      const srcHtml = sources
        .slice(0, 6)
        .map(
          (s) =>
            `<span class="source-chip">${escapeHtml(s.filename)} · p.${s.page_number || 1} (${Math.round((s.score || 0) * 100)}%)</span>`
        )
        .join("");
      parts.push(`<div class="sources-list">${srcHtml}</div>`);
    }

    body.innerHTML = parts.join("");
  }

  function renderMessageRow(role, content, meta = {}, isLatest = false) {
    $("welcomeScreen").style.display = "none";
    const row = document.createElement("div");
    row.className = "msg-row " + role;

    const avatar = document.createElement("div");
    avatar.className = "msg-avatar";
    avatar.textContent = role === "user" ? "YOU" : "NM";

    const body = document.createElement("div");
    body.className = "msg-body";

    let traceObj = null;
    if (role === "assistant" && (meta.plan || meta.agent_runs?.length || meta.verification)) {
      traceObj = createTraceElement(true);
      updateTraceContent(traceObj, {
        plan: meta.plan,
        agentRuns: meta.agent_runs,
        verification: meta.verification,
        sources: meta.sources,
      });
      body.appendChild(traceObj.card);
    }

    const bubble = document.createElement("div");
    bubble.className = "msg-bubble" + (role === "assistant" ? " md-content" : "");
    if (role === "assistant") {
      bubble.innerHTML = renderMarkdown(content);
    } else {
      bubble.textContent = content;
    }
    body.appendChild(bubble);

    if (role === "assistant" && Array.isArray(meta.charts) && meta.charts.length) {
      const cGrid = document.createElement("div");
      cGrid.className = "charts-grid";
      meta.charts.forEach((ch) => cGrid.appendChild(renderChartSvg(ch)));
      body.appendChild(cGrid);
    }

    if (role === "assistant" && content) {
      const actions = buildMessageActions(content, meta, isLatest);
      body.appendChild(actions);
    }

    row.append(avatar, body);
    $("chatMessages").appendChild(row);
    return { row, body, bubble, traceObj };
  }

  function buildMessageActions(rawText, meta = {}, isLatest = false) {
    const bar = document.createElement("div");
    bar.className = "msg-actions";

    const copyBtn = document.createElement("button");
    copyBtn.type = "button";
    copyBtn.className = "msg-action-btn";
    copyBtn.textContent = "Copy";
    copyBtn.addEventListener("click", async () => {
      await copyText(rawText);
      toast("Response copied to clipboard.");
    });
    bar.appendChild(copyBtn);

    if (isLatest) {
      const regenBtn = document.createElement("button");
      regenBtn.type = "button";
      regenBtn.className = "msg-action-btn";
      regenBtn.textContent = "↻ Regenerate";
      regenBtn.addEventListener("click", regenerateLast);
      bar.appendChild(regenBtn);
    }

    const pinBtn = document.createElement("button");
    pinBtn.type = "button";
    pinBtn.className = "msg-action-btn";
    pinBtn.textContent = "Pin Memory";
    pinBtn.addEventListener("click", async () => {
      const key = prompt("Memory label:", "Pinned insight");
      if (!key) return;
      try {
        await apiJson("/api/memory", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            memory_key: key.trim(),
            content: rawText.slice(0, 600),
            scope: "project",
            pinned: true,
          }),
        });
        toast("Saved to Project Memory.");
      } catch (err) {
        toast(err.message);
      }
    });
    bar.appendChild(pinBtn);

    if (meta.latency_ms || meta.token_usage?.total_tokens) {
      const info = document.createElement("span");
      const toks = meta.token_usage?.total_tokens || 0;
      info.textContent = `${meta.latency_ms || 0}ms${toks ? ` · ${toks} tokens` : ""}`;
      bar.appendChild(info);
    }
    return bar;
  }

  async function regenerateLast() {
    if (state.busy || !state.conversationId) return;
    state.busy = true;
    $("sendBtn").disabled = true;
    try {
      toast("Regenerating response...");
      await apiJson(`/api/conversations/${state.conversationId}/regenerate`, { method: "POST" });
      await loadConversation(state.conversationId);
    } catch (err) {
      toast(err.message);
    } finally {
      state.busy = false;
      $("sendBtn").disabled = false;
    }
  }

  async function sendMessage() {
    const prompt = $("promptInput").value.trim();
    if (state.busy || !prompt) return;
    const cid = await ensureConversation();
    state.busy = true;
    $("sendBtn").disabled = true;
    $("cancelTaskBtn").style.display = "inline-flex";
    $("promptInput").value = "";
    $("promptInput").style.height = "auto";

    renderMessageRow("user", prompt);

    // Build live assistant container with active trace card
    const row = document.createElement("div");
    row.className = "msg-row assistant";
    const avatar = document.createElement("div");
    avatar.className = "msg-avatar";
    avatar.textContent = "NM";
    const body = document.createElement("div");
    body.className = "msg-body";

    const traceObj = createTraceElement(false);
    const bubble = document.createElement("div");
    bubble.className = "msg-bubble md-content";
    bubble.textContent = "Planning multi-agent workflow…";
    body.append(traceObj.card, bubble);
    row.append(avatar, body);
    $("chatMessages").appendChild(row);
    $("chatScroll").scrollTop = $("chatScroll").scrollHeight;

    let livePlan = null;
    const liveRuns = new Map();
    let liveVerif = null;
    let accumulatedText = "";
    let finalMeta = {};

    try {
      const payload = {
        conversation_id: cid,
        message: prompt,
        mode: state.mode,
        model: state.settings?.model || "gpt-4o-mini",
        temperature: Number(state.settings?.temperature ?? 0.4),
        max_tokens: Number(state.settings?.max_tokens ?? 1400),
        use_documents: $("useDocsToggle").checked,
        use_project_memory: $("useMemoryToggle").checked,
        dataset_id: state.activeDatasetId,
      };

      const res = await fetch("/api/chat/orchestrate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (!res.ok) throw new Error(`Server returned ${res.status}`);

      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let sseBuffer = "";

      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        sseBuffer += decoder.decode(value, { stream: true });
        const events = sseBuffer.split("\n\n");
        sseBuffer = events.pop() || "";

        for (const rawEv of events) {
          if (!rawEv.trim()) continue;
          let evType = "message";
          let evDataStr = "";
          for (const line of rawEv.split(/\r?\n/)) {
            if (line.startsWith("event:")) evType = line.slice(6).trim();
            else if (line.startsWith("data:")) evDataStr += line.slice(5).trim();
          }
          if (!evDataStr) continue;
          const evData = JSON.parse(evDataStr);

          if (evType === "task_started") {
            state.activeTaskId = evData.task_id;
          } else if (evType === "plan") {
            livePlan = evData;
            updateTraceContent(traceObj, { plan: livePlan, agentRuns: [...liveRuns.values()], verification: liveVerif });
          } else if (evType === "agent_status") {
            liveRuns.set(evData.run_id || evData.agent_name, evData);
            updateTraceContent(traceObj, { plan: livePlan, agentRuns: [...liveRuns.values()], verification: liveVerif });
          } else if (evType === "token") {
            if (!accumulatedText) bubble.textContent = "";
            accumulatedText += evData.delta || "";
            bubble.innerHTML = renderMarkdown(accumulatedText);
            $("chatScroll").scrollTop = $("chatScroll").scrollHeight;
          } else if (evType === "verification") {
            liveVerif = evData;
            updateTraceContent(traceObj, { plan: livePlan, agentRuns: [...liveRuns.values()], verification: liveVerif });
          } else if (evType === "complete") {
            finalMeta = evData;
            updateTraceContent(traceObj, {
              plan: evData.plan || livePlan,
              agentRuns: evData.agent_runs || [...liveRuns.values()],
              verification: evData.verification || liveVerif,
              sources: evData.sources || [],
            });
            if (Array.isArray(evData.charts) && evData.charts.length) {
              const cGrid = document.createElement("div");
              cGrid.className = "charts-grid";
              evData.charts.forEach((ch) => cGrid.appendChild(renderChartSvg(ch)));
              body.appendChild(cGrid);
            }
            body.appendChild(buildMessageActions(accumulatedText || evData.content || "", evData, true));
          } else if (evType === "error") {
            const failStatus = evData.status === "CANCELLED" ? "CANCELLED" : "FAILED";
            if (!livePlan) {
              livePlan = { status: failStatus, steps: [], strategy: evData.message || "Execution stopped." };
            } else {
              livePlan.status = failStatus;
            }
            updateTraceContent(traceObj, {
              plan: livePlan,
              agentRuns: [...liveRuns.values()],
              verification: liveVerif,
            });
            throw new Error(evData.message || "Execution failed.");
          }
        }
      }
    } catch (err) {
      if (!livePlan || livePlan.status === "RUNNING") {
        updateTraceContent(traceObj, {
          plan: { ...(livePlan || {}), status: "FAILED", steps: livePlan?.steps || [] },
          agentRuns: [...liveRuns.values()],
          verification: liveVerif,
        });
      }
      bubble.innerHTML = renderMarkdown(`**Unable to complete request:** ${err.message}`);
      toast(err.message);
    } finally {
      state.busy = false;
      state.activeTaskId = null;
      $("sendBtn").disabled = false;
      $("cancelTaskBtn").style.display = "none";
      await refreshHistory();
    }
  }

  $("sendBtn").addEventListener("click", sendMessage);
  $("promptInput").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      sendMessage();
    }
  });
  $("promptInput").addEventListener("input", () => {
    const el = $("promptInput");
    el.style.height = "auto";
    el.style.height = Math.min(160, el.scrollHeight) + "px";
  });

  $("cancelTaskBtn").addEventListener("click", async () => {
    if (!state.activeTaskId) return;
    try {
      await apiJson(`/api/tasks/${state.activeTaskId}/cancel`, { method: "POST" });
      toast("Cancellation signal sent.");
    } catch (err) {
      toast(err.message);
    }
  });

  document.querySelectorAll("#modePills .mode-chip").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.mode = btn.dataset.mode;
      document.querySelectorAll("#modePills .mode-chip").forEach((b) => b.classList.toggle("active", b === btn));
    });
  });

  document.querySelectorAll(".suggestion-card").forEach((card) => {
    card.addEventListener("click", () => {
      if (card.dataset.mode) {
        state.mode = card.dataset.mode;
        document.querySelectorAll("#modePills .mode-chip").forEach((b) => b.classList.toggle("active", b.dataset.mode === state.mode));
      }
      $("promptInput").value = card.dataset.prompt || "";
      $("promptInput").focus();
    });
  });

  // Delegated code copy handler
  document.addEventListener("click", async (e) => {
    const btn = e.target.closest("[data-copy-code]");
    if (!btn) return;
    const pre = btn.closest(".code-block")?.querySelector("pre");
    if (pre) {
      await copyText(pre.textContent || "");
      btn.textContent = "Copied";
      setTimeout(() => (btn.textContent = "Copy"), 1500);
    }
  });

  // Chat quick attach (routes documents to /api/documents and CSV/XLSX to /api/datasets)
  $("chatAttachBtn").addEventListener("click", () => $("chatFileInput").click());
  $("chatFileInput").addEventListener("change", async (e) => {
    const files = Array.from(e.target.files || []);
    if (!files.length) return;
    const cid = await ensureConversation();
    for (const file of files) {
      const ext = file.name.split(".").pop().toLowerCase();
      $("attachmentLine").textContent = `Processing ${file.name}…`;
      const fd = new FormData();
      fd.append("file", file);
      fd.append("conversation_id", cid);
      try {
        if (["csv", "tsv", "xlsx"].includes(ext)) {
          const ds = await apiJson("/api/datasets", { method: "POST", body: fd });
          state.activeDatasetId = ds.dataset_id;
          $("attachmentLine").textContent = `✓ Dataset ${ds.filename} · ${ds.row_count}×${ds.col_count} profiled`;
          toast(`Dataset ${ds.filename} profiled and ready.`);
        } else {
          const doc = await apiJson("/api/documents", { method: "POST", body: fd });
          $("attachmentLine").textContent = `✓ ${doc.filename} · ${doc.chunks_indexed} chunks (${doc.page_count}p)${doc.duplicate ? " [deduplicated]" : ""}`;
          toast(`Indexed ${doc.filename}.`);
        }
      } catch (err) {
        $("attachmentLine").textContent = "";
        toast(err.message);
      }
    }
    e.target.value = "";
  });

  // -------------------------------------------------------------------------
  // Agent Control Center
  // -------------------------------------------------------------------------
  async function loadAgentsView() {
    try {
      const agents = await apiJson("/api/agents");
      const grid = $("agentsCardsGrid");
      grid.innerHTML = "";

      const filterSel = $("runsAgentFilter");
      const prevVal = filterSel.value;
      filterSel.innerHTML = '<option value="">All agents</option>';
      agents.forEach((ag) => {
        const opt = document.createElement("option");
        opt.value = ag.name;
        opt.textContent = ag.role;
        filterSel.appendChild(opt);

        const card = document.createElement("div");
        card.className = "panel-card";
        card.innerHTML = `
          <div class="panel-card-head">
            <h3>${escapeHtml(ag.role)}</h3>
            <span class="status-badge ${ag.live_status === "RUNNING" ? "RUNNING" : "COMPLETED"}">${escapeHtml(ag.live_status)}</span>
          </div>
          <p class="panel-muted">${escapeHtml(ag.description)}</p>
          <div class="tag-row">${ag.capabilities.map((c) => `<span class="tag-pill">${escapeHtml(c)}</span>`).join("")}</div>
          <div class="metric-row">
            <span>Runs: <strong>${ag.total_runs}</strong> (✓${ag.completed} / ✕${ag.failed})</span>
            <span>Avg: <strong>${ag.avg_duration_ms}ms</strong></span>
          </div>
        `;
        grid.appendChild(card);
      });
      filterSel.value = prevVal;
      await loadAgentRuns();
    } catch (err) {
      toast(err.message);
    }
  }

  async function loadAgentRuns() {
    try {
      const ag = encodeURIComponent($("runsAgentFilter").value);
      const st = encodeURIComponent($("runsStatusFilter").value);
      const runs = await apiJson(`/api/agents/runs?agent_name=${ag}&status=${st}&limit=40`);
      const tbody = $("agentRunsTbody");
      tbody.innerHTML = "";
      if (!runs.length) {
        tbody.innerHTML = `<tr><td colspan="6" class="panel-muted">No agent execution records match the filter yet.</td></tr>`;
        return;
      }
      runs.forEach((r) => {
        const tr = document.createElement("tr");
        tr.innerHTML = `
          <td><strong>${escapeHtml(r.role)}</strong></td>
          <td><span class="status-badge ${escapeHtml(r.status)}">${escapeHtml(r.status)}</span></td>
          <td style="max-width:300px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${escapeHtml(r.error_message || r.input_summary || "-")}</td>
          <td>${r.duration_ms}ms</td>
          <td>${r.total_tokens || 0}</td>
          <td></td>
        `;
        const actionTd = tr.lastElementChild;
        const logBtn = document.createElement("button");
        logBtn.className = "msg-action-btn";
        logBtn.textContent = "Logs";
        logBtn.addEventListener("click", () => viewTaskLogs(r.task_id));
        actionTd.appendChild(logBtn);

        if (r.status === "FAILED" || r.status === "CANCELLED") {
          const retryBtn = document.createElement("button");
          retryBtn.className = "msg-action-btn";
          retryBtn.style.marginLeft = "5px";
          retryBtn.textContent = "Retry";
          retryBtn.addEventListener("click", async () => {
            try {
              await apiJson(`/api/tasks/${r.task_id}/retry`, { method: "POST" });
              toast("Task retried.");
              loadAgentsView();
            } catch (err) {
              toast(err.message);
            }
          });
          actionTd.appendChild(retryBtn);
        }
        if (r.status === "RUNNING") {
          const stopBtn = document.createElement("button");
          stopBtn.className = "msg-action-btn";
          stopBtn.style.marginLeft = "5px";
          stopBtn.textContent = "Cancel";
          stopBtn.addEventListener("click", async () => {
            try {
              await apiJson(`/api/tasks/${r.task_id}/cancel`, { method: "POST" });
              loadAgentsView();
            } catch (err) {
              toast(err.message);
            }
          });
          actionTd.appendChild(stopBtn);
        }
        tbody.appendChild(tr);
      });
    } catch (err) {
      toast(err.message);
    }
  }

  async function viewTaskLogs(taskId) {
    try {
      const data = await apiJson(`/api/agents/runs/${taskId}/logs`);
      $("taskLogsPanel").style.display = "flex";
      $("taskLogsTitle").textContent = `Execution Logs · Task ${taskId.slice(0, 8)}`;
      const lines = data.logs.map((l) => `[${l.created_at}] [${l.level}] ${l.agent_name}: ${l.message}`).join("\n");
      $("taskLogsBody").innerHTML = `<pre style="margin:0;white-space:pre-wrap;font-family:var(--font-mono);font-size:12px;">${escapeHtml(lines || "No logs recorded.")}</pre>`;
    } catch (err) {
      toast(err.message);
    }
  }

  $("refreshAgentsBtn").addEventListener("click", loadAgentsView);
  $("runsAgentFilter").addEventListener("change", loadAgentRuns);
  $("runsStatusFilter").addEventListener("change", loadAgentRuns);
  $("closeTaskLogsBtn").addEventListener("click", () => ($("taskLogsPanel").style.display = "none"));

  // -------------------------------------------------------------------------
  // Knowledge Base
  // -------------------------------------------------------------------------
  async function uploadKnowledgeFiles(files) {
    if (!files.length) return;
    const scope = $("uploadScopeSelect").value;
    const cid = scope === "conversation" ? await ensureConversation() : "";
    for (const file of files) {
      const fd = new FormData();
      fd.append("file", file);
      if (cid) fd.append("conversation_id", cid);
      fd.append("scope", scope);
      try {
        const res = await apiJson("/api/documents", { method: "POST", body: fd });
        toast(`${res.filename}: ${res.chunks_indexed} chunks indexed${res.duplicate ? " (duplicate reused)" : ""}.`);
      } catch (err) {
        toast(err.message);
      }
    }
    await loadDocuments();
  }

  async function loadDocuments() {
    try {
      const q = encodeURIComponent($("kbFilterInput").value.trim());
      const ft = encodeURIComponent($("kbTypeFilter").value);
      const docs = await apiJson(`/api/documents?q=${q}&file_type=${ft}`);
      const grid = $("kbDocsGrid");
      grid.innerHTML = "";
      if (!docs.length) {
        grid.innerHTML = `<div class="empty-state" style="grid-column:1/-1;">No documents indexed yet. Upload PDF, DOCX, TXT, or MD files above.</div>`;
        return;
      }
      docs.forEach((doc) => {
        const card = document.createElement("div");
        card.className = "panel-card";
        card.innerHTML = `
          <div class="panel-card-head">
            <h3>${escapeHtml(doc.filename)}</h3>
            <span class="status-badge COMPLETED">${escapeHtml((doc.file_type || "doc").toUpperCase())} · ${escapeHtml(doc.scope)}</span>
          </div>
          <p class="panel-muted">${escapeHtml((doc.summary || "No summary").slice(0, 170))}</p>
          <div class="tag-row">${(doc.entities || []).slice(0, 5).map((e) => `<span class="tag-pill">${escapeHtml(e.text)}</span>`).join("")}</div>
          <div class="metric-row">
            <span>${doc.page_count} page(s) · ${doc.chunk_count} chunks</span>
            <span>${Math.max(1, Math.round((doc.file_size || 0) / 1024))} KB</span>
          </div>
          <div class="toolbar-row" style="margin:0;"></div>
        `;
        const btnBar = card.lastElementChild;
        const inspectBtn = document.createElement("button");
        inspectBtn.className = "btn-ghost";
        inspectBtn.textContent = "Inspect";
        inspectBtn.addEventListener("click", () => inspectDocument(doc.id));

        const reindexBtn = document.createElement("button");
        reindexBtn.className = "btn-ghost";
        reindexBtn.textContent = "Re-index";
        reindexBtn.addEventListener("click", async () => {
          try {
            const res = await apiJson(`/api/documents/${doc.id}/reindex`, { method: "POST" });
            toast(`Re-indexed ${res.filename}: ${res.chunks_indexed} chunks.`);
            loadDocuments();
          } catch (err) {
            toast(err.message);
          }
        });

        const delBtn = document.createElement("button");
        delBtn.className = "btn-danger";
        delBtn.textContent = "Delete";
        delBtn.addEventListener("click", async () => {
          if (!confirm(`Delete ${doc.filename}?`)) return;
          try {
            await apiJson(`/api/documents/${doc.id}`, { method: "DELETE" });
            $("docDetailPanel").style.display = "none";
            toast("Document deleted.");
            loadDocuments();
          } catch (err) {
            toast(err.message);
          }
        });

        btnBar.append(inspectBtn, reindexBtn, delBtn);
        grid.appendChild(card);
      });
    } catch (err) {
      toast(err.message);
    }
  }

  async function inspectDocument(docId) {
    try {
      const doc = await apiJson(`/api/documents/${docId}`);
      const panel = $("docDetailPanel");
      panel.style.display = "flex";
      panel.innerHTML = `
        <div class="panel-card-head">
          <h3>${escapeHtml(doc.filename)} (${doc.page_count} pages, ${doc.chunk_count} chunks)</h3>
          <button class="btn-ghost" type="button" onclick="this.closest('#docDetailPanel').style.display='none'">Close</button>
        </div>
        <p><strong>Extractive Summary:</strong> ${escapeHtml(doc.summary || "")}</p>
        <div class="tag-row">${(doc.entities || []).map((e) => `<span class="tag-pill">${escapeHtml(e.type)}: ${escapeHtml(e.text)}</span>`).join("")}</div>
        <div class="data-table-wrap"><table class="data-table"><thead><tr><th>#</th><th>Page</th><th>Section</th><th>Preview</th></tr></thead><tbody>
          ${(doc.chunks || []).slice(0, 12).map((ch) => `<tr><td>${ch.chunk_index + 1}</td><td>p.${ch.page_number}</td><td>${escapeHtml(ch.section_title)}</td><td>${escapeHtml(ch.content.slice(0, 180))}...</td></tr>`).join("")}
        </tbody></table></div>
      `;
    } catch (err) {
      toast(err.message);
    }
  }

  $("kbUploadBtn").addEventListener("click", () => $("kbFileInput").click());
  $("kbFileInput").addEventListener("change", (e) => {
    uploadKnowledgeFiles(Array.from(e.target.files || []));
    e.target.value = "";
  });
  const dz = $("kbDropzone");
  dz.addEventListener("click", () => $("kbFileInput").click());
  dz.addEventListener("dragover", (e) => { e.preventDefault(); dz.classList.add("dragover"); });
  dz.addEventListener("dragleave", () => dz.classList.remove("dragover"));
  dz.addEventListener("drop", (e) => {
    e.preventDefault();
    dz.classList.remove("dragover");
    uploadKnowledgeFiles(Array.from(e.dataTransfer.files || []));
  });
  $("kbFilterInput").addEventListener("input", loadDocuments);
  $("kbTypeFilter").addEventListener("change", loadDocuments);
  $("kbRefreshBtn").addEventListener("click", loadDocuments);

  async function runRagSearch() {
    const q = $("ragSearchInput").value.trim();
    if (!q) return;
    try {
      const res = await apiJson("/api/documents/search", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ query: q, conversation_id: state.conversationId }),
      });
      const out = $("ragSearchResults");
      if (!res.results.length) {
        out.innerHTML = `<p class="panel-muted">No chunks matched above relevance threshold.</p>`;
        return;
      }
      out.innerHTML = res.results
        .map(
          (h) => `
          <div class="panel-card" style="margin-top:8px;background:var(--bg-elevated);">
            <div class="panel-card-head">
              <strong>${escapeHtml(h.filename)} · p.${h.page_number} · ${escapeHtml(h.section_title)}</strong>
              <span class="status-badge COMPLETED">Hybrid ${h.score} (Vec ${h.semantic_score} / BM25 ${h.lexical_score})</span>
            </div>
            <p class="panel-muted">${escapeHtml(h.content)}</p>
          </div>`
        )
        .join("");
    } catch (err) {
      toast(err.message);
    }
  }

  $("ragSearchBtn").addEventListener("click", runRagSearch);
  $("ragSearchInput").addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      runRagSearch();
    }
  });

  // -------------------------------------------------------------------------
  // Data & Code Studio
  // -------------------------------------------------------------------------
  document.querySelectorAll(".sub-tab[data-studio]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.studioTab = btn.dataset.studio;
      document.querySelectorAll(".sub-tab[data-studio]").forEach((b) => b.classList.toggle("active", b === btn));
      $("studio-data-pane").style.display = state.studioTab === "data" ? "block" : "none";
      $("studio-code-pane").style.display = state.studioTab === "code" ? "block" : "none";
    });
  });

  async function loadDatasets() {
    try {
      const items = await apiJson("/api/datasets");
      const sel = $("datasetSelect");
      sel.innerHTML = '<option value="">Select uploaded dataset...</option>';
      items.forEach((d) => {
        const opt = document.createElement("option");
        opt.value = d.id;
        opt.textContent = `${d.filename} (${d.row_count}×${d.col_count})`;
        sel.appendChild(opt);
      });
      if (state.activeDatasetId && items.some((x) => x.id === state.activeDatasetId)) {
        sel.value = state.activeDatasetId;
        await renderDatasetDetail(state.activeDatasetId);
      } else if (items.length) {
        state.activeDatasetId = items[0].id;
        sel.value = state.activeDatasetId;
        await renderDatasetDetail(state.activeDatasetId);
      } else {
        await renderDatasetDetail(null);
      }
    } catch (err) {
      toast(err.message);
    }
  }

  async function renderDatasetDetail(datasetId) {
    if (!datasetId) {
      $("deleteDatasetBtn").style.display = "none";
      $("datasetWorkspace").innerHTML = `<div class="empty-state">Select or upload a CSV/XLSX dataset.</div>`;
      return;
    }
    try {
      const ds = await apiJson(`/api/datasets/${datasetId}`);
      $("deleteDatasetBtn").style.display = "inline-flex";
      const wrap = $("datasetWorkspace");
      wrap.innerHTML = "";

      const kpis = document.createElement("div");
      kpis.className = "kpi-grid";
      kpis.innerHTML = `
        <div class="kpi-card"><div class="kpi-label">Rows × Columns</div><div class="kpi-value">${ds.row_count} × ${ds.col_count}</div><div class="kpi-sub">${escapeHtml(ds.filename)}</div></div>
        <div class="kpi-card"><div class="kpi-label">Completeness</div><div class="kpi-value">${ds.completeness_pct}%</div><div class="kpi-sub">${ds.total_missing_cells} missing cells</div></div>
        <div class="kpi-card"><div class="kpi-label">Duplicates</div><div class="kpi-value">${ds.duplicate_rows}</div><div class="kpi-sub">Exact duplicate rows</div></div>
        <div class="kpi-card"><div class="kpi-label">Outliers</div><div class="kpi-value">${ds.total_outliers}</div><div class="kpi-sub">IQR / Z-score anomalies</div></div>
      `;
      wrap.appendChild(kpis);

      if (ds.charts?.length) {
        const cg = document.createElement("div");
        cg.className = "charts-grid";
        ds.charts.forEach((ch) => cg.appendChild(renderChartSvg(ch)));
        wrap.appendChild(cg);
      }

      // Column Statistics Table
      const tblCard = document.createElement("div");
      tblCard.className = "data-table-wrap";
      tblCard.innerHTML = `
        <table class="data-table">
          <thead><tr><th>Column</th><th>Type</th><th>Missing</th><th>Unique</th><th>Summary / Outliers</th></tr></thead>
          <tbody>
            ${(ds.columns || []).map((c) => {
              const detail = c.stats
                ? `mean=${c.stats.mean}, med=${c.stats.median}, std=${c.stats.std}, min=${c.stats.min}, max=${c.stats.max}, outliers=${c.stats.outlier_count}`
                : (c.top_values || []).slice(0, 3).map((t) => `${t.value} (${t.count})`).join(", ") || (c.sample_values || []).slice(0, 2).join(", ");
              return `<tr><td><strong>${escapeHtml(c.name)}</strong></td><td><span class="tag-pill">${escapeHtml(c.dtype)}</span></td><td>${c.missing_count} (${c.missing_pct}%)</td><td>${c.unique_count}</td><td>${escapeHtml(detail)}</td></tr>`;
            }).join("")}
          </tbody>
        </table>
      `;
      wrap.appendChild(tblCard);

      // Ask Data Question Box
      const qaCard = document.createElement("div");
      qaCard.className = "panel-card";
      qaCard.innerHTML = `
        <h3>Ask Data Analysis Agent</h3>
        <div class="toolbar-row" style="margin:0;">
          <input id="datasetQuestionInput" class="field-input" style="flex:1;" value="Identify the most notable anomalies, trends, correlations, and data quality actions.">
          <button class="btn-primary" id="askDatasetBtn" type="button">Run EDA Insights</button>
        </div>
        <div id="datasetAiAnswer" class="md-content"></div>
      `;
      wrap.appendChild(qaCard);
      const runEda = async () => {
        const q = $("datasetQuestionInput").value.trim();
        $("datasetAiAnswer").textContent = "Analyzing dataset…";
        try {
          const res = await apiJson(`/api/datasets/${datasetId}/analyze`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ question: q, include_llm: true }),
          });
          $("datasetAiAnswer").innerHTML = renderMarkdown(res.analysis);
        } catch (err) {
          $("datasetAiAnswer").textContent = err.message;
        }
      };
      $("askDatasetBtn").addEventListener("click", runEda);
      $("datasetQuestionInput").addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          runEda();
        }
      });
    } catch (err) {
      toast(err.message);
    }
  }

  $("uploadDatasetBtn").addEventListener("click", () => $("datasetFileInput").click());
  $("datasetFileInput").addEventListener("change", async (e) => {
    const file = e.target.files[0];
    if (!file) return;
    const fd = new FormData();
    fd.append("file", file);
    if (state.conversationId) fd.append("conversation_id", state.conversationId);
    try {
      const ds = await apiJson("/api/datasets", { method: "POST", body: fd });
      state.activeDatasetId = ds.dataset_id;
      toast(`Profiled ${ds.filename} (${ds.row_count} rows).`);
      await loadDatasets();
    } catch (err) {
      toast(err.message);
    }
    e.target.value = "";
  });
  $("datasetSelect").addEventListener("change", (e) => {
    state.activeDatasetId = e.target.value || null;
    renderDatasetDetail(state.activeDatasetId);
  });
  $("deleteDatasetBtn").addEventListener("click", async () => {
    if (!state.activeDatasetId) return;
    try {
      await apiJson(`/api/datasets/${state.activeDatasetId}`, { method: "DELETE" });
      state.activeDatasetId = null;
      toast("Dataset deleted.");
      await loadDatasets();
    } catch (err) {
      toast(err.message);
    }
  });

  $("runCodeAnalyzeBtn").addEventListener("click", async () => {
    const code = $("codeEditor").value;
    if (!code.trim()) return toast("Paste Python code first.");
    const out = $("codeAnalysisResult");
    out.innerHTML = `<div class="panel-card">Running AST inspection...</div>`;
    try {
      const res = await apiJson("/api/code/analyze", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          code,
          test_code: $("testCodeEditor").value,
          action: $("codeActionSelect").value,
          run_sandbox: $("runSandboxToggle").checked,
          include_llm: true,
        }),
      });
      const sa = res.static_analysis;
      let html = `
        <div class="panel-card" style="margin-bottom:14px;">
          <div class="panel-card-head">
            <h3>AST Static Analysis</h3>
            <span class="status-badge ${sa.syntax_valid ? "COMPLETED" : "FAILED"}">Syntax: ${sa.syntax_valid ? "Valid" : "Error"} · Score ${sa.quality_score}/100</span>
          </div>
          ${sa.issues.length
            ? `<ul>${sa.issues.map((i) => `<li><strong>[${escapeHtml(i.severity.toUpperCase())}] L${i.line} (${escapeHtml(i.rule)}):</strong> ${escapeHtml(i.message)}</li>`).join("")}</ul>`
            : `<p class="panel-muted">Zero static issues detected.</p>`}
        </div>
      `;
      if (res.sandbox_execution) {
        const sb = res.sandbox_execution;
        html += `
          <div class="panel-card" style="margin-bottom:14px;">
            <div class="panel-card-head">
              <h3>Isolated Subprocess Output</h3>
              <span class="status-badge ${sb.exit_code === 0 ? "COMPLETED" : "FAILED"}">Exit ${sb.exit_code} · ${sb.duration_ms}ms</span>
            </div>
            <pre class="code-block" style="padding:10px;">${escapeHtml((sb.stdout || "") + (sb.stderr ? "\n[stderr]\n" + sb.stderr : "") || "(no output)")}</pre>
          </div>
        `;
      }
      if (res.llm_review) {
        html += `<div class="panel-card"><h3>Coding Agent Review</h3><div class="md-content">${renderMarkdown(res.llm_review)}</div></div>`;
      } else if (res.llm_error) {
        html += `<div class="panel-card"><h3>Coding Agent Review Unavailable</h3><p class="panel-muted">${escapeHtml(res.llm_error)}</p></div>`;
      } else if (!res.llm_available && $("codeActionSelect").value !== "static") {
        html += `<div class="panel-card"><p class="panel-muted">LLM review skipped (Demo mode). Add OPENAI_API_KEY to enable AI code explanations and unit test synthesis.</p></div>`;
      }
      out.innerHTML = html;
    } catch (err) {
      out.innerHTML = `<div class="panel-card">${escapeHtml(err.message)}</div>`;
    }
  });

  // -------------------------------------------------------------------------
  // Intelligence Dashboard & Memory Manager
  // -------------------------------------------------------------------------
  async function loadDashboard() {
    try {
      const m = await apiJson("/api/metrics");
      $("dashboardKpis").innerHTML = `
        <div class="kpi-card"><div class="kpi-label">Conversations</div><div class="kpi-value">${m.conversations}</div><div class="kpi-sub">${m.messages} total messages</div></div>
        <div class="kpi-card"><div class="kpi-label">Documents</div><div class="kpi-value">${m.documents}</div><div class="kpi-sub">${m.datasets} datasets profiled</div></div>
        <div class="kpi-card"><div class="kpi-label">Agent Executions</div><div class="kpi-value">${m.total_tasks}</div><div class="kpi-sub">${m.completed_tasks} completed · ${m.failed_tasks} failed</div></div>
        <div class="kpi-card"><div class="kpi-label">Avg Latency</div><div class="kpi-value">${m.avg_duration_ms}ms</div><div class="kpi-sub">${m.total_tokens.toLocaleString()} total tokens</div></div>
      `;

      const chartWrap = $("agentUsageChartWrap");
      chartWrap.innerHTML = "";
      chartWrap.appendChild(
        renderChartSvg({
          type: "bar",
          title: "Agent Executions by Role",
          items: (m.agents || []).map((a) => ({ label: a.name.replace("_agent", ""), value: a.total_runs })),
        })
      );

      await loadMemoryList();
    } catch (err) {
      toast(err.message);
    }
  }

  async function loadMemoryList() {
    try {
      const items = await apiJson(`/api/memory?conversation_id=${encodeURIComponent(state.conversationId || "")}`);
      const container = $("memoryList");
      if (!items.length) {
        container.innerHTML = `<p class="panel-muted">No saved memory items yet.</p>`;
        return;
      }
      container.innerHTML = "";
      items.forEach((mem) => {
        const row = document.createElement("div");
        row.className = "panel-card";
        row.style.marginTop = "8px";
        row.style.background = "var(--bg-elevated)";
        row.innerHTML = `
          <div class="panel-card-head">
            <div><strong>${escapeHtml(mem.memory_key)}</strong> <span class="tag-pill">${escapeHtml(mem.scope)}</span></div>
            <button class="btn-danger" type="button" style="padding:4px 9px;font-size:11px;">Delete</button>
          </div>
          <p class="panel-muted">${escapeHtml(mem.content)}</p>
        `;
        row.querySelector("button").addEventListener("click", async () => {
          try {
            await apiJson(`/api/memory/${mem.id}`, { method: "DELETE" });
            loadMemoryList();
          } catch (err) {
            toast(err.message);
          }
        });
        container.appendChild(row);
      });
    } catch (err) {
      toast(err.message);
    }
  }

  $("addMemoryBtn").addEventListener("click", async () => {
    const key = $("memKeyInput").value.trim();
    const content = $("memContentInput").value.trim();
    const scope = $("memScopeInput").value;
    if (!key || !content) return toast("Provide both a memory key and content.");
    if (scope === "conversation" && !state.conversationId) {
      return toast("Open or start a conversation to add conversation-scoped memory.");
    }
    try {
      await apiJson("/api/memory", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          memory_key: key,
          content,
          scope,
          conversation_id: scope === "conversation" ? state.conversationId : null,
          pinned: true,
        }),
      });
      $("memKeyInput").value = "";
      $("memContentInput").value = "";
      toast("Memory item stored.");
      loadMemoryList();
    } catch (err) {
      toast(err.message);
    }
  });

  $("checkHealthBtn").addEventListener("click", async () => {
    $("healthStatusBadge").textContent = "Testing...";
    try {
      const res = await apiJson("/api/health/provider", { method: "POST" });
      $("healthStatusBadge").className = "status-badge " + (res.healthy ? "COMPLETED" : "FAILED");
      $("healthStatusBadge").textContent = res.healthy ? `Healthy (${res.latency_ms}ms)` : res.mode.toUpperCase();
      $("healthStatusDetail").textContent = res.message + (res.available_models_sample?.length ? ` Sample models: ${res.available_models_sample.slice(0, 4).join(", ")}` : "");
    } catch (err) {
      $("healthStatusBadge").className = "status-badge FAILED";
      $("healthStatusBadge").textContent = "Error";
      $("healthStatusDetail").textContent = err.message;
      toast(err.message);
    }
  });
  $("refreshDashboardBtn").addEventListener("click", loadDashboard);

  // -------------------------------------------------------------------------
  // Settings Modal & Centralized Theme Customizer
  // -------------------------------------------------------------------------
  function renderThemePresets() {
    const grid = $("themePresetsGrid");
    grid.innerHTML = "";
    Object.entries(Theme.PRESETS).forEach(([id, preset]) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "preset-card" + (state.themeDraft.preset === id ? " active" : "");
      btn.innerHTML = `
        <div class="swatch-row">
          <span class="swatch-dot" style="background:${preset.tokens.bg}"></span>
          <span class="swatch-dot" style="background:${preset.tokens.surface}"></span>
          <span class="swatch-dot" style="background:${preset.tokens.accent}"></span>
          <span class="swatch-dot" style="background:${preset.tokens.text}"></span>
        </div>
        <strong style="display:block;font-size:12.5px;">${escapeHtml(preset.label)}</strong>
        <small class="panel-muted">${preset.mode.toUpperCase()}</small>
      `;
      btn.addEventListener("click", () => {
        state.themeDraft = Theme.getPreset(id);
        syncThemeControls();
        Theme.apply(state.themeDraft, false);
      });
      grid.appendChild(btn);
    });
  }

  function syncThemeControls() {
    const c = state.themeDraft.custom;
    const pairs = [
      ["pickAccent", "hexAccent", c.accent],
      ["pickBg", "hexBg", c.bg],
      ["pickSurface", "hexSurface", c.surface],
      ["pickText", "hexText", c.text],
      ["pickBorder", "hexBorder", c.border],
    ];
    pairs.forEach(([pId, hId, val]) => {
      $(pId).value = val;
      $(hId).value = val;
    });
    $("themeModeDarkBtn").classList.toggle("btn-primary", state.themeDraft.mode === "dark");
    $("themeModeLightBtn").classList.toggle("btn-primary", state.themeDraft.mode === "light");
    renderThemePresets();
  }

  [
    ["pickAccent", "hexAccent", "accent"],
    ["pickBg", "hexBg", "bg"],
    ["pickSurface", "hexSurface", "surface"],
    ["pickText", "hexText", "text"],
    ["pickBorder", "hexBorder", "border"],
  ].forEach(([pickId, hexId, key]) => {
    $(pickId).addEventListener("input", (e) => {
      state.themeDraft.preset = "custom";
      state.themeDraft.custom[key] = e.target.value;
      $(hexId).value = e.target.value;
      Theme.apply(state.themeDraft, false);
      renderThemePresets();
    });
    $(hexId).addEventListener("change", (e) => {
      const val = e.target.value.trim();
      if (/^#[0-9a-fA-F]{6}$/.test(val)) {
        state.themeDraft.preset = "custom";
        state.themeDraft.custom[key] = val.toLowerCase();
        $(pickId).value = val.toLowerCase();
        Theme.apply(state.themeDraft, false);
        renderThemePresets();
      }
    });
  });

  $("themeModeDarkBtn").addEventListener("click", () => {
    state.themeDraft = Theme.getPreset("graphite-copper");
    syncThemeControls();
    Theme.apply(state.themeDraft, false);
  });
  $("themeModeLightBtn").addEventListener("click", () => {
    state.themeDraft = Theme.getPreset("alabaster-ink");
    syncThemeControls();
    Theme.apply(state.themeDraft, false);
  });

  $("quickThemeToggle").addEventListener("click", async () => {
    state.themeDraft = Theme.toggleLightDark(state.themeDraft);
    Theme.apply(state.themeDraft, true);
    if ($("settingsModal").classList.contains("open")) {
      syncThemeControls();
    }
    try {
      const saved = await apiJson("/api/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ theme: state.themeDraft }),
      });
      state.settings = saved;
      toast(`Switched to ${state.themeDraft.mode} mode.`);
    } catch (err) {
      toast(err.message);
    }
  });

  $("resetThemeBtn").addEventListener("click", async () => {
    try {
      const updated = await apiJson("/api/settings/reset-theme", { method: "POST" });
      state.settings = updated;
      state.themeDraft = structuredClone(updated.theme);
      Theme.apply(state.themeDraft, true);
      syncThemeControls();
      toast("Theme reset to default Graphite & Copper.");
    } catch (err) {
      toast(err.message);
    }
  });

  function openSettingsModal() {
    if (state.settings) {
      $("settingModel").value = state.settings.model || "gpt-4o-mini";
      $("settingTemp").value = state.settings.temperature ?? 0.4;
      $("settingTempVal").textContent = $("settingTemp").value;
      $("settingMaxTokens").value = String(state.settings.max_tokens ?? 1400);
      $("settingBaseUrl").value = state.settings.api_base_url || "";
      $("settingChunkSize").value = state.settings.rag_chunk_size ?? 850;
      $("settingChunkOverlap").value = state.settings.rag_chunk_overlap ?? 120;
      $("settingTopK").value = state.settings.rag_top_k ?? 6;
      $("settingMinScore").value = state.settings.rag_min_score ?? 0.2;
      $("settingHybridAlpha").value = state.settings.rag_hybrid_alpha ?? 0.72;
      $("settingHybridAlphaVal").textContent = $("settingHybridAlpha").value;
      $("settingTimeout").value = state.settings.agent_timeout_s ?? 45;
      $("settingProjectMemory").checked = Boolean(state.settings.use_project_memory ?? true);
      state.themeDraft = structuredClone(state.settings.theme || Theme.loadLocal());
    }
    $("keyHintDisplay").textContent = state.status?.key_hint || "Not configured in .env";
    syncThemeControls();
    $("settingsModal").classList.add("open");
  }

  function closeSettingsModal(revertTheme = false) {
    if (revertTheme && state.settings?.theme) {
      state.themeDraft = structuredClone(state.settings.theme);
      Theme.apply(state.themeDraft, false);
    }
    $("settingsModal").classList.remove("open");
  }

  $("settingsOpenBtn").addEventListener("click", openSettingsModal);
  $("settingsTopBtn").addEventListener("click", openSettingsModal);
  $("settingsCloseBtn").addEventListener("click", () => closeSettingsModal(true));
  $("settingsCancelBtn").addEventListener("click", () => closeSettingsModal(true));
  $("settingsModal").addEventListener("click", (e) => {
    if (e.target === $("settingsModal")) closeSettingsModal(true);
  });

  document.querySelectorAll("#settingsTabs .modal-tab").forEach((tab) => {
    tab.addEventListener("click", () => {
      document.querySelectorAll("#settingsTabs .modal-tab").forEach((t) => t.classList.toggle("active", t === tab));
      document.querySelectorAll(".modal-body .tab-panel").forEach((p) => p.classList.toggle("active", p.id === `tab-${tab.dataset.tab}`));
    });
  });

  $("settingTemp").addEventListener("input", (e) => ($("settingTempVal").textContent = e.target.value));
  $("settingHybridAlpha").addEventListener("input", (e) => ($("settingHybridAlphaVal").textContent = e.target.value));

  $("saveSettingsBtn").addEventListener("click", async () => {
    const payload = {
      model: $("settingModel").value.trim() || "gpt-4o-mini",
      temperature: Number($("settingTemp").value),
      max_tokens: Number($("settingMaxTokens").value),
      api_base_url: $("settingBaseUrl").value.trim(),
      rag_chunk_size: Number($("settingChunkSize").value),
      rag_chunk_overlap: Number($("settingChunkOverlap").value),
      rag_top_k: Number($("settingTopK").value),
      rag_min_score: Number($("settingMinScore").value),
      rag_hybrid_alpha: Number($("settingHybridAlpha").value),
      agent_timeout_s: Number($("settingTimeout").value),
      use_project_memory: $("settingProjectMemory").checked,
      theme: state.themeDraft,
    };
    try {
      const saved = await apiJson("/api/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      state.settings = saved;
      Theme.apply(saved.theme, true);
      $("activeModelLabel").textContent = `Model: ${saved.model}`;
      $("useMemoryToggle").checked = Boolean(saved.use_project_memory);
      closeSettingsModal(false);
      await refreshStatus();
      toast("Settings & theme saved persistently.");
    } catch (err) {
      toast(err.message);
    }
  });

  // -------------------------------------------------------------------------
  // Boot Initialization
  // -------------------------------------------------------------------------
  async function refreshStatus() {
    const s = await apiJson("/api/status");
    state.status = s;
    if (s.provider_configured) {
      $("statusDot").classList.add("connected");
      $("providerLabel").textContent = "Provider connected";
      $("providerHint").textContent = s.model;
      $("modePill").className = "mode-pill connected";
      $("modePill").textContent = `● CONNECTED · ${s.model}`;
    } else {
      $("statusDot").classList.remove("connected");
      $("providerLabel").textContent = "Demo mode";
      $("providerHint").textContent = "Add OPENAI_API_KEY in .env";
      $("modePill").className = "mode-pill demo";
      $("modePill").textContent = "● DEMO MODE";
    }
    $("activeModelLabel").textContent = `Model: ${state.settings?.model || s.model}`;
  }

  async function init() {
    try {
      const [settingsData] = await Promise.all([apiJson("/api/settings"), refreshHistory()]);
      state.settings = settingsData;
      if (settingsData.theme) {
        state.themeDraft = structuredClone(settingsData.theme);
        Theme.apply(state.themeDraft, true);
      }
      $("useMemoryToggle").checked = Boolean(settingsData.use_project_memory ?? true);
      await refreshStatus();
    } catch (err) {
      toast("Initialization warning: " + err.message);
    }
  }

  init();
})();
