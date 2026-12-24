// Makes the pages smoother. Everything still works without this file.
//
//  * start page: describe yourself, use a resume, or answer one question at a time
//  * results: the list updates by itself when an answer changes
//  * answers are remembered in THIS browser only; new openings are marked next time
(() => {
  "use strict";
  const ANSWERS = "fjh-answers", VISITS = "fjh-visits";
  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
  const main = () => $("#main");
  const form = () => $("#details");
  const onStart = () => main().dataset.state === "start";
  const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const wide = matchMedia("(min-width: 62.01rem)");     // the filters sit beside the list
  const openings = (count) => `${count} opening${count === 1 ? "" : "s"}`;

  // Storage can be switched off (private windows): then nothing is remembered.
  const memory = {
    get(key) { try { return JSON.parse(localStorage.getItem(key)); } catch { return null; } },
    set(key, value) { try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* off */ } },
    forget(key) { try { localStorage.removeItem(key); } catch { /* off */ } },
  };

  // "New" means: posted after your previous visit, on an earlier day.
  const today = document.documentElement.dataset.today;
  const visits = memory.get(VISITS) || {};
  const since = visits.last === today ? visits.before : visits.last;
  memory.set(VISITS, { last: today, before: since });

  function markNew() {
    if (!since) return;
    for (const card of $$(".opening[data-seen]")) {
      if (card.dataset.seen > since && !$(".new", card)) {
        const mark = document.createElement("span");
        mark.className = "new";
        mark.textContent = "New";
        $(".when", card).before(mark);
      }
    }
  }

  // ------------------------------------------------------------- sending

  // When a sentence and a tapped answer disagree, the later one wins, so the
  // sentence goes last unless the visitor is on the questions.
  function answers(extra = []) {
    const pairs = [...new FormData(form())];
    if (!form().classList.contains("asking")) {
      pairs.sort(([a], [b]) => (a === "about") - (b === "about"));
    }
    return new URLSearchParams([...pairs, ...extra]);
  }

  let sending;

  // Load the results and put them on the page. A newer request replaces an
  // older one. "keepForm" leaves the filters alone while someone is using them;
  // "keepPlace" does not scroll or take the keyboard focus away.
  async function send(extra = [], { keepForm = false, keepPlace = false } = {}) {
    sending?.abort();
    const mine = sending = new AbortController();
    const busy = keepForm ? $("#results") : main();
    busy.setAttribute("aria-busy", "true");
    let page;
    try {
      const reply = await fetch("/", { method: "POST", body: answers(extra), signal: mine.signal });
      page = new DOMParser().parseFromString(await reply.text(), "text/html");
    } catch {
      if (!mine.signal.aborted) form().submit();    // no luck: let the browser do it the plain way
      return;
    }
    if (mine.signal.aborted) return;

    const next = $("#main", page), top = scrollY, focused = document.activeElement?.id;
    const wrongStep = $$(".step", next).findIndex((item) => $(".error", item));
    const swap = () => {
      if (!onStart() && wrongStep >= 0) {
        // A filter that cannot be used: explain it there and keep the list.
        $$(".step")[wrongStep].replaceWith($$(".step", next)[wrongStep]);
        busy.removeAttribute("aria-busy");
      } else if (keepForm) {
        $("#summary").replaceWith($("#summary", next));
        $("#results").replaceWith($("#results", next));
      } else {
        const filters = $(".filters"), folded = filters ? !filters.open : undefined;
        main().replaceWith(next);
        $(".top").replaceWith($(".top", page));
        document.title = page.title;
        setUp(folded);
      }
      dress();
    };
    if (document.startViewTransition && !calm) {
      const fade = document.startViewTransition(swap);
      fade.ready.catch(() => { /* skipped: a newer one started, or the tab is hidden */ });
      await fade.updateCallbackDone;
    } else swap();

    const wrong = $("[aria-invalid]");
    if (!onStart() && !wrong) {
      memory.set(ANSWERS, [...new FormData(form())].filter(([name]) => name !== "more_skills"));
      if (location.hash !== "#openings") history.pushState(null, "", "#openings");
    }
    if (wrong) wrong.focus();
    else if (keepPlace) {
      scrollTo({ top, behavior: "instant" });
      if (focused && document.activeElement === document.body) {
        document.getElementById(focused)?.focus({ preventScroll: true });
      }
    } else {
      scrollTo({ top: 0, behavior: "instant" });
      main().focus({ preventScroll: true });
    }
  }

  document.addEventListener("submit", async (event) => {
    const button = event.submitter, name = button?.name;
    if (event.target.id !== "details" || button?.hasAttribute("formaction")) return;
    event.preventDefault();
    if (name === "limit") {
      // "Show more": go on at the first opening that was not there before.
      const group = button.closest(".group"), title = group.getAttribute("aria-labelledby");
      const shown = $$(".opening", group).length;
      await send([[name, button.value]], { keepPlace: true });
      $$(`[aria-labelledby="${title}"] h3 a`)[shown]?.focus({ preventScroll: true });
    } else {
      // Enter in a filter only updates the list, so the visitor stays there.
      send(name ? [[name, button.value]] : [], { keepPlace: !name && !onStart() });
    }
  });

  // ---------------------------------------------------------- start page

  let step = 0;

  function setMode(asking) {
    form().classList.toggle("asking", asking);
    for (const button of $$(".modes button")) {
      button.setAttribute("aria-pressed", String((button.dataset.mode === "questions") === asking));
    }
    showStep(0, false);
  }

  function showStep(number, moveFocus = true) {
    const box = form(), steps = $$(".step", box), asking = box.classList.contains("asking");
    step = Math.min(Math.max(number, 0), steps.length - 1);
    steps.forEach((item, at) => item.classList.toggle("on", at === step));
    $$(".dots li", box).forEach((dot, at) => {
      dot.classList.toggle("done", at < step);
      dot.classList.toggle("now", at === step);
    });
    const last = step === steps.length - 1;
    $(".back", box).hidden = !asking || step === 0;
    $(".next", box).hidden = !asking || last;
    $(".show", box).hidden = asking && !last;
    if (!asking || !moveFocus) return;
    $("input:checked, input", steps[step])?.focus({ preventScroll: true });
    if (box.getBoundingClientRect().top < 0) box.scrollIntoView();
  }

  document.addEventListener("click", (event) => {
    const button = event.target.closest("button, a");
    if (!button) return;
    if (button.dataset.mode) setMode(button.dataset.mode === "questions");
    else if (button.matches(".next")) showStep(step + 1);
    else if (button.matches(".back")) showStep(step - 1);
    else if (button.matches(".example")) {
      setMode(false);
      $("#about").value = button.textContent;
      send();
    } else if (button.matches(".filters .main")) {     // phones: the list is already up to date
      event.preventDefault();
      $(".filters").open = false;
      $("#results").scrollIntoView();
    } else if (button.closest(".again")) memory.forget(ANSWERS);
  });

  // Enter sends the sentence, like in a chat. Shift+Enter is a new line.
  document.addEventListener("keydown", (event) => {
    if (event.key !== "Enter" || event.shiftKey || event.isComposing) return;
    if (event.target.id === "about" && matchMedia("(pointer: fine)").matches) {
      event.preventDefault();
      if (event.target.value.trim()) form().requestSubmit();
    } else if (event.target.closest(".box.asking input") && !$(".next").hidden) {
      event.preventDefault();
      showStep(step + 1);
    }
  });

  document.addEventListener("change", (event) => {
    if (event.target.matches(".upload input")) useResume(event.target);
    else if (event.target.closest(".filters")) {
      // Typed skills must become ticked skills, and an explained mistake must
      // go away, so then the filters are renewed as well.
      const renew = event.target.name === "more_skills" || $(".filters .error");
      send([], { keepForm: !renew, keepPlace: true });
    }
  });

  async function useResume(input) {
    const file = input.files[0];
    if (!file) return;
    if (file.size > Number(input.dataset.limit)) { say(input.dataset.tooLarge); return; }
    const label = input.closest(".upload"), text = $("span", label), before = text.textContent;
    label.classList.add("busy");
    text.textContent = "Reading your resume";
    let answer;
    try {
      answer = await (await fetch("/resume", { method: "POST", body: file })).json();
    } catch {
      answer = { error: "The file could not be sent. Please try again." };
    }
    label.classList.remove("busy");
    text.textContent = before;
    input.value = "";
    if (answer.error) say(answer.error);
    else send(answer.fields);
  }

  function say(problem) {
    $(".describe .error")?.remove();
    const note = document.createElement("p");
    note.className = "error";
    note.setAttribute("role", "alert");
    note.textContent = problem;
    $("#about").after(note);
  }

  // ------------------------------- the live number, and what we understood

  let timer, running;
  document.addEventListener("input", (event) => {
    if (!onStart() || !event.target.closest("#details") || event.target.type === "file") return;
    clearTimeout(timer);
    timer = setTimeout(count, event.target.matches("textarea, [type=text]") ? 350 : 120);
  });

  async function count() {
    running?.abort();
    running = new AbortController();
    try {
      const reply = await fetch("/count", { method: "POST", body: answers(), signal: running.signal });
      const found = await reply.json();
      const live = $(".live"), asking = form().classList.contains("asking");
      if (!live) return;
      $(".found").replaceChildren(...(found.found || []).map((label) => {
        const chip = document.createElement("span");
        chip.textContent = label;
        return chip;
      }));
      // Someone still typing their first words does not need to hear about it.
      if (found.error) { live.textContent = asking ? found.error : ""; return; }
      const total = found.fit + found.check;
      live.textContent = total ? `${openings(total)} so far` : "No openings with this yet";
    } catch { /* a newer count is on its way, or we are offline */ }
  }

  // --------------------------------------------------------------- set up

  function setUp(foldFilters) {
    if (onStart()) {
      const wrong = $$(".step").findIndex((item) => $(".error", item));
      setMode(wrong >= 0);
      if (wrong >= 0) showStep(wrong, false);
    } else if ($(".filters")) {
      $(".filters").open = wide.matches || foldFilters === false;
    }
  }

  // Finishing touches that depend on this browser or on the new list.
  function dress() {
    markNew();
    const button = $(".filters .main"), shown = Number($("#results")?.dataset.shown);
    if (button) button.textContent = shown ? `See ${openings(shown)}` : "Nothing matches this";
  }

  // Back from the results, or "Home": the start page, without running the search again.
  addEventListener("popstate", () => {
    if (location.hash === "#openings" || onStart()) return;
    memory.forget(ANSWERS);
    location.reload();
  });

  // Turning a tablet sideways: beside the list the filters are always open.
  wide.addEventListener("change", () => { if (wide.matches && $(".filters")) $(".filters").open = true; });

  setUp();
  dress();
  const saved = memory.get(ANSWERS);
  if (Array.isArray(saved) && saved.length && form() && onStart() && location.hash !== "#home") {
    for (const input of $$("input[type=radio]:checked", form())) input.checked = false;
    send(saved);
  }
})();
