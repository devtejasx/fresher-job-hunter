// Makes the form smoother. Everything still works without this file.
//
//  * shows how many openings match while you fill in the circles
//  * loads the results without a page reload
//  * remembers your answers in THIS browser only, and shows new openings
//    the next time you visit
(() => {
  "use strict";
  const ANSWERS = "fjh-answers", VISITS = "fjh-visits";

  // Storage can be switched off (private windows): then nothing is remembered.
  const memory = {
    get(key) { try { return JSON.parse(localStorage.getItem(key)); } catch { return null; } },
    set(key, value) { try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* off */ } },
    clear() { try { localStorage.removeItem(ANSWERS); localStorage.removeItem(VISITS); } catch { /* off */ } },
  };
  const main = () => document.getElementById("main");
  const form = () => document.getElementById("details");

  // "New" means: found after your previous visit, on an earlier day.
  const today = document.documentElement.dataset.today || new Date().toLocaleDateString("en-CA");
  const visits = memory.get(VISITS) || {};
  const since = visits.last === today ? visits.before : visits.last;
  memory.set(VISITS, { last: today, before: since });

  function answers(button) {
    const data = new FormData(form());
    if (button && button.name) data.append(button.name, button.value);
    return new URLSearchParams(data);
  }

  function markNew() {
    if (!since) return;
    for (const row of document.querySelectorAll(".opening[data-seen]")) {
      if (row.dataset.seen > since && !row.querySelector(".new")) {
        const mark = document.createElement("span");
        mark.className = "new";
        mark.textContent = "New";
        row.querySelector("h3").append(mark);
      }
    }
  }

  function afterLoad() {
    markNew();
    const forget = document.querySelector(".forget");
    if (forget) forget.hidden = !memory.get(ANSWERS);
  }

  // ------------------------------------------------------------- results

  async function send(button) {
    const more = button && button.name === "limit";
    main().setAttribute("aria-busy", "true");
    let html;
    try {
      html = await (await fetch("/", { method: "POST", body: answers(button) })).text();
    } catch {
      form().submit();               // no luck: let the browser do it the plain way
      return;
    }
    const page = new DOMParser().parseFromString(html, "text/html");
    const next = page.getElementById("main");
    if (!next) { form().submit(); return; }
    const top = window.scrollY;
    main().replaceWith(next);
    document.title = page.title;

    const wrong = next.querySelector("[aria-invalid]");
    if (next.dataset.state === "result") {
      memory.set(ANSWERS, [...new FormData(form())].filter(([name]) => name !== "more_skills"));
      if (location.hash !== "#openings") history.pushState(null, "", "#openings");
    }
    afterLoad();
    if (wrong) wrong.focus();
    else if (more) window.scrollTo(0, top);
    else { window.scrollTo(0, 0); next.focus({ preventScroll: true }); }
  }

  document.addEventListener("submit", (event) => {
    if (event.target.id !== "details") return;
    event.preventDefault();
    send(event.submitter);
  });

  // Back from the results: show the form again.
  window.addEventListener("popstate", () => {
    const sheet = document.querySelector(".sheet");
    if (sheet && location.hash !== "#openings") { sheet.open = true; sheet.scrollIntoView(); }
  });

  // ---------------------------------------------------------- live number

  let timer, running;
  document.addEventListener("input", (event) => {
    if (!event.target.closest("#details")) return;
    clearTimeout(timer);
    timer = setTimeout(count, event.target.matches("textarea, [type=text]") ? 700 : 200);
  });

  async function count() {
    const live = document.querySelector(".live");
    if (!live) return;
    if (running) running.abort();
    running = new AbortController();
    try {
      const reply = await fetch("/count", { method: "POST", body: answers(), signal: running.signal });
      const found = await reply.json();
      const total = found.fit + found.check;
      live.textContent = found.error ? "" : total === 0 ? "No openings with these answers yet"
        : `${total} opening${total === 1 ? "" : "s"} so far`;
    } catch { /* a newer count is on its way, or we are offline */ }
  }

  // ------------------------------------------------------------- remember

  document.addEventListener("click", (event) => {
    if (!event.target.closest(".forget")) return;
    memory.clear();
    location.assign("/");
  });

  const saved = memory.get(ANSWERS);
  if (Array.isArray(saved) && main().dataset.state === "start" && form()) {
    for (const [name, value] of saved) {
      const fields = [...form().elements].filter((field) => field.name === name);
      const choice = fields.find((field) => field.value === value && /radio|checkbox/.test(field.type));
      if (choice) choice.checked = true;
      else if (fields[0] && fields[0].type === "text") fields[0].value = value;
      else if (name === "skills") {            // typed earlier, not on the short list
        const extra = document.createElement("input");
        Object.assign(extra, { type: "hidden", name, value });
        form().append(extra);
      }
    }
    send();
  }
  afterLoad();
})();
