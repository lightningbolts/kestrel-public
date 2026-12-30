// Paste into /assistant. The CLI imports the same scoring functions without installing the runner.
(() => {
  const turns = questions => questions.flatMap(q => q.turns
    ? q.turns.map((t, i) => ({ ...t, id: q.id + "." + (i + 1) })) : [q]);

  function score(q, r) {
    if (!r) return ["not run"];
    const why = [];
    const answer = r.answer ?? "";
    if (r.error) why.push("error: " + r.error);
    if (r.timedOut) why.push("timed out");
    if (!answer) why.push("no answer");
    if (q.tools.length && !r.calls.some(c => c.ok && q.tools.includes(c.name))) why.push("no successful call to " + q.tools.join(" or "));
    for (const p of q.must) {
      const text = p.startsWith("^#") ? r.markdown ?? answer : answer;
      if (!new RegExp(p, "im").test(text)) why.push("missing /" + p + "/");
    }
    for (const p of q.mustNot) if (new RegExp(p, "i").test(answer)) why.push("has /" + p + "/");
    const budget = r.mode === "keyed" ? q.maxCallsKeyed ?? 60 : q.maxCalls;
    if (r.calls.length > budget) why.push(r.calls.length + " calls, over " + budget);
    if (!Number.isInteger(r.sourceCount) || r.sourceLabelCount !== r.sourceCount || !r.sourcesCollapsed)
      why.push("sources: expected a closed disclosure with " + r.sourceCount + " links");
    if (q.action && q.action !== true && r.action !== "cancelled") why.push("card was not cancelled");
    if (r.saveFailed !== false || r.outcome?.includes("Could not save this chat.")) why.push("save failed or unchecked");
    if (q.action === true && !["cancelled", "undone"].includes(r.action)) why.push("list change not verified");
    return why;
  }
  if (typeof window === "undefined") {
    globalThis.askHarnessScoring = { score, turns };
    return;
  }
  if (window.askHarness?.running) return;
  const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
  const original = window.fetch.bind(window);
  let context = {};
  async function observe(input, init) {
    const url = String(input);
    if (/\/api\/assistant\/threads/.test(url) && init?.method === "POST") {
      const current = context;
      try {
        const body = JSON.parse(init.body);
        if (body.role === "assistant") current.markdown = body.body;
        const response = await original(input, init);
        if (!response.ok) current.failed = true;
        if (!response.ok || body.role === "assistant") current.saved = true;
        return response;
      } catch (error) {
        current.failed = current.saved = true;
        throw error;
      }
    }
    // K-845: on the reader's own key the tools run on Kestrel's server, so the turn's own
    // stream says which ran: each "tool" event becomes a call here.
    if (url.includes("/api/assistant/turn")) {
      const current = context;
      current.mode = "keyed";
      current.model = JSON.parse(init.body).model;
      const response = await original(input, init);
      current.stream = Promise.all([current.stream, response.clone().text().then(text => {
        for (const block of text.split(/\r?\n\r?\n/)) {
          const type = /^event: (tool|proposal|done)$/m.exec(block)?.[1];
          if (!type) continue;
          const event = JSON.parse(/^data: (.*)$/m.exec(block)[1]);
          if (type === "proposal") current.card = event;
          else if (type === "done") current.markdown = event.answer;
          else current.calls.push({ name: event.name, args: null, ok: event.ok === true, status: 200, ms: 0, keyed: true });
        }
      }).catch(() => { current.streamFailed = true; })]);
      return response;
    }
    if (!url.includes("/api/assistant/tool")) return original(input, init);
    const body = JSON.parse(init.body);
    const started = performance.now();
    const response = await original(input, init);
    if (body.start) return response;
    const data = await response.clone().json().catch(() => ({}));
    const ok = response.ok && !data.isError;
    context.calls.push({ name: body.name, args: body.args, ok, status: response.status, ms: Math.round(performance.now() - started) });
    if (ok && data.result) {
      context.token = body.turn;
      if (body.name === "get_list") context.list ??= data.result.candidates?.[0] ?? data.result;
      if (body.name === "get_bill") context.bill = data.result;
      if (body.name === "propose_add_to_list") context.card = data.result;
    }
    return response;
  }

  async function waitFor(check, message, ms = 15000) {
    const end = Date.now() + ms;
    while (!check()) {
      if (Date.now() > end) throw new Error(message);
      await sleep(100);
    }
  }
  // Keyed SSE contains no tool arguments or results. Verify IDs with independent, read-only calls.
  async function read(body) {
    const response = await original("/api/assistant/tool", {
      method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body),
    });
    const data = await response.json();
    if (!response.ok || data.isError) throw new Error("Cannot verify action");
    return body.start ? data.turn : data.result;
  }
  async function membership(token, list) {
    const result = await read({ turn: token, name: "get_list", args: { workspace: list.workspace, list_id: list.list_id } });
    if (!result || result.list_id !== list.list_id || result.workspace !== list.workspace ||
        result.name !== list.name || result.bills.length !== result.total_bills) throw new Error("Cannot verify complete list");
    return result.bills.map(b => b.bill_id).sort();
  }

  async function checkAction(turn, { list, bill, card, token, mode }, confirmActions, action = true) {
    const panel = turn.querySelector(".ask-card");
    const items = card?.items;
    const rows = panel?.querySelectorAll(".ask-card-item");
    const button = name => [...panel.querySelectorAll("button")].find(b => !b.disabled && b.textContent.trim() === name);
    if (!panel || turn.querySelectorAll(".ask-card").length !== 1 || !items?.length || rows.length !== items.length ||
        !button("Confirm") || (card.workspace && panel.querySelector(".ask-card-head")?.textContent !== card.workspace.name))
      throw new Error("Wrong or missing proposal");
    const cancel = async () => {
      (button("Not now") ?? button("Cancel")).click();
      await waitFor(() => !panel.isConnected, "Card did not close");
      return "cancelled";
    };
    for (const [i, item] of items.entries()) {
      const row = rows.length === 1 ? panel : rows[i];
      if (row.querySelector(".ask-card-check span")?.textContent !== item.label ||
          !row.querySelector("input")?.checked) throw new Error("Wrong or unchecked row");
    }
    if (action === "position-alert") {
      const position = items.find(i => i.kind === "position");
      const alert = items.find(i => i.kind === "alert");
      if (items.length !== 2 || !position?.args.billId || alert?.args.kind !== "bill" ||
          position.args.billId !== alert.args.id || !/^Set HB 1960 to support$/i.test(position.label) ||
          !/HB 1960/.test(alert.label)) throw new Error("Expected support and an alert on HB 1960");
      return cancel();
    }
    if (items.length > (action === "add-three" ? 3 : 1) || items.some(i => i.kind !== "add_to_list") ||
        new Set(items.map(i => i.args.billId)).size !== items.length) throw new Error("Wrong list rows");
    if (mode === "keyed" || !list) {
      token ??= await read({ start: true });
      const first = await read({ turn: token, name: "get_list", args: {} });
      list = first.candidates?.[0] ?? first;
    }
    for (const item of items) {
      const record = bill?.bill_id === item.args.billId ? bill :
        await read({ turn: token, name: "get_bill", args: { bill_id: item.args.billId } });
      if (!list?.list_id || item.args.listId !== list.list_id || item.args.slug !== list.workspace ||
          !record?.bill_id || item.args.billId !== record.bill_id || record.state?.toLowerCase() !== "wa" ||
          (action === true && record.identifier !== "HB 1960") || item.label !== "Add " + record.identifier + " to " + list.name)
        throw new Error("Wrong bill or list");
    }
    const before = await membership(token, list);
    const id = items[0].args.billId;
    const confirm = action === true && confirmActions === true && list.name === "Ask harness" && before.length < 200 && !before.includes(id);
    const verifyUnchanged = async () => {
      const after = await membership(token, list);
      if (JSON.stringify(before) !== JSON.stringify(after)) throw new Error("List membership changed");
    };
    if (confirm) {
      button("Confirm").click();
      await waitFor(() => button("Undo"), "No Undo after Confirm. Check Ask harness immediately.");
      try {
        const added = await membership(token, list);
        if (!added.includes(id)) throw new Error("Bill was not added");
      } finally {
        button("Undo").click();
        await waitFor(() => panel.querySelector(".ask-card-result")?.textContent.includes("Undone"), "Undo failed. Check Ask harness immediately.");
        await verifyUnchanged();
      }
    } else {
      await cancel();
      await verifyUnchanged();
    }
    return confirm ? "undone" : "cancelled";
  }

  const running = () => document.querySelector('[aria-label="Stop"]');
  async function ask(q, timeoutMs, confirmActions) {
    const box = document.querySelector("#assistant-page-question");
    box.focus();
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value").set.call(box, q.question);
    box.dispatchEvent(new Event("input", { bubbles: true }));
    await sleep(300);
    const started = Date.now();
    const count = () => document.querySelectorAll(".ask-turn").length;
    const previous = count();
    box.closest("form").requestSubmit();
    await waitFor(() => count() > previous, "No new turn");
    while (running() && Date.now() - started < timeoutMs) await sleep(500);
    const timedOut = Boolean(running());
    if (timedOut) running().click();
    const turn = [...document.querySelectorAll(".ask-turn")].at(-1);
    if (!timedOut && turn.querySelector(".ask-answer")?.innerText.trim()) {
      await waitFor(() => context.saved || turn.querySelector(".ask-save-note"), "Save did not finish");
    }
    await sleep(250);
    if (!timedOut) await context.stream;
    const sources = turn.querySelector(".ask-sources");
    const label = sources?.querySelector("summary")?.textContent;
    const sourceLabelCount = sources ? Number(/^Sources \((\d+)\)$/.exec(label)?.[1]) : 0;
    return {
      question: q.question, seconds: Math.round((Date.now() - started) / 1000), timedOut,
      answer: turn.querySelector(".ask-answer")?.innerText.trim() ?? "",
      outcome: turn.querySelector(".ask-response")?.innerText.replace(/\s+/g, " ").trim().slice(0, 600) ?? "",
      sourceCount: turn.querySelectorAll(".ask-sources a").length,
      saveFailed: Boolean(context.failed || turn.querySelector(".ask-save-note")),
      sourceLabelCount, sourcesCollapsed: !sources || sources.open === false,
      calls: context.calls, mode: context.mode, model: context.model, markdown: context.markdown,
      error: context.streamFailed ? "Incomplete stream observation" : undefined,
      action: q.action && !timedOut ? await checkAction(turn, context, confirmActions, q.action) : undefined,
    };
  }

  window.askHarness = {
    running: false, results: [], total: 0, checkAction,
    status() { return { done: !this.running, ran: this.results.length, total: this.total }; },
    score(questions) {
      const byId = new Map(this.results.map(r => [r.id, r]));
      return turns(questions).map(q => {
        const r = byId.get(q.id);
        const why = score(q, r);
        const names = r?.calls.map(c => c.name + (c.ok ? "" : "✗")).join(" → ") || "no calls";
        return [why.length ? "FAIL" : "pass", q.id, (r?.seconds ?? "-") + "s", names, why.join("; ")].join(" ");
      });
    },
    async start(questions, { timeoutMs = 930000, confirmActions = false } = {}) {
      if (this.running) throw new Error("Run already in progress");
      this.running = true;
      this.results = [];
      this.total = turns(questions).length;
      window.fetch = observe;
      try {
        for (const entry of questions) {
          document.querySelector(".ask-new").click();
          await sleep(800);
          context = {};
          for (const q of turns([entry])) {
            context = { list: context.list, calls: [], mode: "on-device", model: "chrome-built-in" };
            try { this.results.push({ id: q.id, ...await ask(q, timeoutMs, confirmActions) }); }
            catch (error) {
              this.results.push({ id: q.id, question: q.question, error: String(error), calls: context.calls, mode: context.mode, model: context.model });
              if (q.action && confirmActions) throw error;
              break;
            }
          }
        }
      } finally {
        window.fetch = original;
        this.running = false;
      }
      return this.status();
    },
  };
})();
