// Makes the pages smoother. Everything still works without this file.
//
//  * save openings and follow companies without leaving the page
//  * search results that change as soon as a filter changes
//  * copy buttons, "Show" on passwords, filling the profile from a resume
(() => {
  "use strict";
  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
  const wide = matchMedia("(min-width: 62.01rem)");      // the filters sit beside the list

  // A short message at the bottom of the screen.
  function say(text, bad = false) {
    $$(".toast").forEach((old) => old.remove());
    const note = document.createElement("p");
    note.className = "toast";
    note.setAttribute("role", bad ? "alert" : "status");
    note.textContent = text;
    document.body.append(note);
  }

  // Send something small and get the answer as data. Not logged in: go and do that.
  async function post(address, fields = {}) {
    let answer;
    try {
      const reply = await fetch(address, {
        method: "POST", headers: { Accept: "application/json" }, body: new URLSearchParams(fields),
      });
      answer = await reply.json();
    } catch {
      answer = { error: "That did not work. Please check your connection and try again." };
    }
    if (answer.login) { location.assign(answer.login); return null; }
    if (answer.error) { say(answer.error, true); return null; }
    return answer;
  }

  // ---------------------------------------------------- save and follow

  async function keep(form) {
    const button = $("button", form), saved = button.getAttribute("aria-pressed") === "true";
    if (form.dataset.busy) return;
    form.dataset.busy = "yes";
    const show = (on) => {
      for (const same of $$(`.keep[data-job="${form.dataset.job}"]`)) {        // the same opening can be on a page twice
        same.action = `/jobs/${form.dataset.job}/${on ? "forget" : "track"}`;
        $("button", same)?.setAttribute("aria-pressed", String(on));
      }
    };
    show(!saved);                                       // at once; taken back if it fails
    const answer = await post(`/jobs/${form.dataset.job}/${saved ? "forget" : "track"}`);
    delete form.dataset.busy;
    if (answer) say(saved ? "Removed from My jobs." : "Saved to My jobs.");
    else show(saved);
  }

  async function follow(form) {
    const button = $("button", form), stop = $("[name=stop]", form);
    button.disabled = true;
    const answer = await post(form.action, stop ? { stop: "yes" } : {});
    button.disabled = false;
    if (!answer) return;
    button.textContent = answer.following ? "Following" : "Follow";
    button.className = answer.following ? "quiet" : "main";
    if (stop) stop.remove();
    else {
      const field = document.createElement("input");
      Object.assign(field, { type: "hidden", name: "stop", value: "yes" });
      form.prepend(field);
    }
    say(answer.following ? "You find it under Companies, Following." : "You no longer follow this company.");
  }

  // --------------------------------------------------- the live search

  let loading;

  // Get a page of results and put it here. "part" keeps the filters somebody is using.
  async function load(address, part) {
    loading?.abort();
    const mine = loading = new AbortController();
    const results = $("#results");
    results.setAttribute("aria-busy", "true");
    let page;
    try {
      const reply = await fetch(address, { signal: mine.signal });
      page = new DOMParser().parseFromString(await reply.text(), "text/html");
      if (!$("#results", page)) throw new Error("not a list");
    } catch {
      if (!mine.signal.aborted) location.assign(address);
      return;
    }
    if (part) {
      results.replaceWith($("#results", page));
      $("#summary h1").replaceWith($("#summary h1", page));
      const count = $(".filters > summary", page);
      if (count) $(".filters > summary").replaceWith(count);
    } else {
      const open = $(".filters")?.open;
      $("#main").replaceWith($("#main", page));
      foldFilters(open);
      scrollTo({ top: 0, behavior: "instant" });
    }
    document.title = page.title;
    dress();
  }

  function addressOf(form) {
    const pairs = [...new FormData(form)].filter(([, value]) => value !== "");
    const text = new URLSearchParams(pairs).toString();
    return form.getAttribute("action") + (text ? `?${text}` : "");
  }

  function searchNow(form, part) {
    const address = addressOf(form);
    if (address === location.pathname + location.search) return;
    history.pushState({ live: true }, "", address);
    load(address, part);
  }

  function foldFilters(open = wide.matches) {
    const filters = $("[data-state=jobs] .filters");
    if (!filters) return;
    filters.open = wide.matches || open;
    filters.dataset.ready = "yes";
  }

  function dress() {
    const button = $(".filters .apply"), results = $("#results");
    if (!button || !results) return;
    const count = Number(results.dataset.shown);
    button.textContent = count ? `See ${count.toLocaleString("en-IN")} opening${count === 1 ? "" : "s"}` : "Nothing matches this";
  }

  // --------------------------------------------------- copy, show, fill in

  async function copy(button) {
    const label = $("span", button) || button, before = label.dataset.before ??= label.textContent;
    try {
      await navigator.clipboard.writeText(button.dataset.copy);
      label.textContent = $("span", button) ? `${before}: copied` : "Copied";
      button.classList.add("done");
    } catch {
      label.textContent = "Could not copy. Select the text instead.";
    }
    clearTimeout(button.timer);
    button.timer = setTimeout(() => { label.textContent = before; button.classList.remove("done"); }, 1800);
  }

  async function useResume(input) {
    const file = input.files[0], card = input.closest(".resume-first"), problem = $(".error", card);
    if (!file) return;
    const text = $(".upload span", card), before = text.textContent;
    const fail = (message) => { problem.textContent = message; problem.hidden = false; };
    problem.hidden = true;
    if (file.size > Number(input.dataset.limit)) { fail(input.dataset.tooLarge); return; }
    text.textContent = "Reading your resume";
    let answer;
    try {
      answer = await (await fetch("/profile/resume", { method: "POST", body: file })).json();
    } catch {
      answer = { error: "The file could not be sent. Please try again." };
    }
    text.textContent = before;
    input.value = "";
    if (answer.login) location.assign(answer.login);
    else if (answer.error) fail(answer.error);
    else {
      try { sessionStorage.setItem("fjh-found", JSON.stringify(answer.found)); } catch { /* off */ }
      changed = false;
      location.reload();                              // shows the form filled in
    }
  }

  // After the reload: say what the resume gave us.
  function tellWhatWasFound() {
    const card = $(".resume-first");
    if (!card) return;
    card.hidden = false;
    let found;
    try {
      found = JSON.parse(sessionStorage.getItem("fjh-found"));
      sessionStorage.removeItem("fjh-found");
    } catch { return; }
    if (!Array.isArray(found) || !found.length) return;
    const last = found.pop(), list = found.length ? `${found.join(", ")} and ${last}` : last;
    const text = $("p", card), title = document.createElement("b");
    title.textContent = "Filled in from your resume: ";
    text.replaceChildren(title, `${list}. Please check every step, we can misread things.`);
    $(".upload", card).hidden = true;
  }

  // "Add another" job or project: an empty copy of the last one.
  function addEntry(button) {
    const entries = $$(".entry", button.parentElement), last = entries.at(-1), next = last.cloneNode(true);
    $$("input, textarea", next).forEach((field) => { field.value = ""; field.removeAttribute("aria-invalid"); });
    $$(".error", next).forEach((error) => error.remove());
    for (const field of $$("[id]", next)) {
      const id = field.id.replace(/\d+$/, String(entries.length));
      $(`label[for="${field.id}"]`, next)?.setAttribute("for", id);
      field.id = id;
    }
    last.after(next);
    $("input", next).focus();
    if (entries.length + 1 >= 8) button.hidden = true;
  }

  // -------------------------------------------------------------- events

  let changed = false;                                 // something typed and not saved yet

  document.addEventListener("submit", (event) => {
    const form = event.target;
    if (form.matches(".keep")) { event.preventDefault(); keep(form); return; }
    if (form.matches(".follow")) { event.preventDefault(); follow(form); return; }
    if (form.matches("[data-live]")) { event.preventDefault(); searchNow(form, false); return; }
    if (form.id === "details" || form.method !== "post") return;
    if (event.submitter?.name === "add") { event.preventDefault(); addEntry(event.submitter); return; }
    if (form.dataset.sent) { event.preventDefault(); return; }        // a second tap while the first is on its way
    form.dataset.sent = "yes";
    changed = false;
  });

  document.addEventListener("click", (event) => {
    const button = event.target.closest("button, a");
    const menu = $(".me[open]");
    if (menu && !menu.contains(event.target)) menu.open = false;
    if (!button) return;
    if (button.matches(".copy")) copy(button);
    else if (button.matches(".reveal")) {
      const field = document.getElementById(button.getAttribute("aria-controls")), show = field.type === "password";
      field.type = show ? "text" : "password";
      button.textContent = show ? "Hide" : "Show";
      field.focus();
    } else if (button.matches(".filters .apply") && !wide.matches) {
      event.preventDefault();                          // the list is already up to date
      $(".filters").open = false;
      $("#results").scrollIntoView();
    } else if (button.matches(".apply-link")) {
      const act = button.closest(".act");
      act.classList.add("waiting");
      const question = $(".asked", act);
      if (question && $(".applied", act)) question.hidden = false;
    }
  });

  document.addEventListener("change", (event) => {
    const field = event.target;
    if (field.matches("[data-profile-resume]")) useResume(field);
    else if (field.matches(".move select")) field.form.requestSubmit();
    else if (field.form?.matches("[data-live]") && field.type !== "search") searchNow(field.form, field.closest(".filters") !== null);
  });

  document.addEventListener("input", (event) => {
    if (event.target.form?.matches("[data-ask-before-leaving]")) changed = true;
  });
  addEventListener("beforeunload", (event) => { if (changed) event.preventDefault(); });

  document.addEventListener("keydown", (event) => {
    const menu = $(".me[open]");
    if (event.key === "Escape" && menu) { menu.open = false; $("summary", menu).focus(); }
  });

  addEventListener("popstate", () => { if ($("[data-live]")) load(location.pathname + location.search, false); });
  // Back from another page: the buttons work again.
  addEventListener("pageshow", () => $$("form[data-sent]").forEach((form) => delete form.dataset.sent));
  wide.addEventListener("change", () => foldFilters());

  // -------------------------------------------------------------- set up

  $$(".reveal, .copy").forEach((button) => { button.hidden = false; });
  $("[aria-invalid], .card .error[role=alert]:not([hidden])")?.scrollIntoView({ block: "center" });
  $("[aria-invalid]")?.focus({ preventScroll: true });
  foldFilters();
  dress();
  tellWhatWasFound();
  // The quick check remembers answers in this browser. With a profile they are not needed.
  if ($("[data-state=dashboard]")) try { localStorage.removeItem("fjh-answers"); } catch { /* off */ }
})();
