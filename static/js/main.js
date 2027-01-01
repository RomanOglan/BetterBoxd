// ---------------------------------------------------------------- star picker
// Mirrors elo.stars_to_elo so you can see the starting score as you pick.
function starsToElo(stars) {
  return Math.round(100 + ((stars - 0.5) / 4.5) * 2650);
}

document.querySelectorAll(".star-input").forEach((group) => {
  const labels = [...group.querySelectorAll("label")];
  const inputs = [...group.querySelectorAll("input")];
  const readout = group.nextElementSibling;

  const paint = (value) => {
    labels.forEach((label, i) => label.classList.toggle("on", (i + 1) / 2 <= value));
  };
  const checkedValue = () => {
    const c = inputs.find((i) => i.checked);
    return c ? parseFloat(c.value) : 0;
  };
  const showReadout = (value) => {
    if (!readout) return;
    readout.querySelector(".readout-stars").textContent =
      value ? `${value} star${value === 1 ? "" : "s"}` : "No rating yet";
    readout.querySelector(".readout-elo").textContent =
      value ? `→ starts at ${starsToElo(value)}` : "";
  };
  const refresh = () => { paint(checkedValue()); showReadout(checkedValue()); };

  labels.forEach((label, i) => {
    label.addEventListener("mouseenter", () => { paint((i + 1) / 2); showReadout((i + 1) / 2); });
  });
  group.addEventListener("mouseleave", refresh);
  inputs.forEach((input) => input.addEventListener("change", refresh));
  refresh();
});

// ---------------------------------------------------------------- toggles
document.querySelectorAll("[data-toggle]").forEach((box) => {
  const target = document.querySelector(box.dataset.toggle);
  const sync = () => { target.hidden = !box.checked; };
  box.addEventListener("change", sync);
  sync();
});

// ---------------------------------------------------------------- match keys
// ← picks the left movie, → the right one, ↓ skips.
const contenders = document.querySelectorAll(".contender");
if (contenders.length === 2) {
  let sent = false;
  const pick = (btn) => {
    if (sent) return;
    sent = true;
    btn.classList.add("picked");
    btn.form.submit();
  };
  contenders.forEach((btn) => btn.addEventListener("click", (e) => {
    e.preventDefault();
    pick(btn);
  }));
  document.addEventListener("keydown", (e) => {
    if (e.target.matches("input, textarea")) return;
    if (e.key === "ArrowLeft") pick(contenders[0]);
    else if (e.key === "ArrowRight") pick(contenders[1]);
    else if (e.key === "ArrowUp") {
      e.preventDefault();
      const draw = document.querySelector(".draw-form");
      if (draw && !sent) { sent = true; draw.submit(); }
    }
    else if (e.key === "ArrowDown") {
      const skip = [...document.querySelectorAll("a")].find((a) => a.textContent.startsWith("Skip"));
      if (skip) location.href = skip.href;
    }
  });
}

// ---------------------------------------------------------------- overwrite warnings
// Re-rating a film overwrites its ranking, so confirm before submitting.
document.querySelectorAll("form[data-rerate-warning]").forEach((form) => {
  form.addEventListener("submit", (e) => {
    const rerate = form.querySelector('input[name="rerate"]');
    if (rerate && rerate.checked && !confirm(form.dataset.rerateWarning)) e.preventDefault();
  });
});
document.querySelectorAll("form[data-confirm]").forEach((form) => {
  form.addEventListener("submit", (e) => {
    if (e.submitter && e.submitter.hasAttribute("data-no-confirm")) return;
    if (!confirm(form.dataset.confirm)) e.preventDefault();
  });
});

// ---------------------------------------------------------------- date picker
// Calendar icon button that opens a month view with arrows to change months.
// Future days are disabled (you can't have watched something tomorrow).
document.querySelectorAll(".datepick").forEach((box) => {
  const hidden = box.querySelector('input[type="hidden"]');
  const field = box.querySelector(".datepick-field");
  const text = box.querySelector(".datepick-text");
  const pop = box.querySelector(".datepick-pop");
  const monthLabel = box.querySelector(".datepick-month");
  const grid = box.querySelector(".datepick-grid");
  const [prev, next] = box.querySelectorAll(".datepick-nav");

  const parse = (iso) => {
    const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso || "");
    return m ? new Date(+m[1], +m[2] - 1, +m[3]) : null;
  };
  const iso = (d) =>
    `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  const sameDay = (a, b) => a && b && iso(a) === iso(b);

  const max = parse(box.dataset.max) || new Date();
  let selected = parse(hidden.value);
  let view = new Date((selected || max).getFullYear(), (selected || max).getMonth(), 1);

  const showText = () => {
    text.classList.toggle("is-blank", !selected);
    if (!selected) { text.textContent = "No date"; return; }
    let label = selected.toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric", year: "numeric" });
    if (sameDay(selected, max)) label = `Today · ${label}`;
    else {
      const y = new Date(max); y.setDate(y.getDate() - 1);
      if (sameDay(selected, y)) label = `Yesterday · ${label}`;
    }
    text.textContent = label;
  };

  const render = () => {
    monthLabel.textContent = view.toLocaleDateString(undefined, { month: "long", year: "numeric" });
    next.disabled = view.getFullYear() > max.getFullYear() ||
      (view.getFullYear() === max.getFullYear() && view.getMonth() >= max.getMonth());
    grid.innerHTML = "";
    for (let i = 0; i < view.getDay(); i++) grid.appendChild(document.createElement("span"));
    const days = new Date(view.getFullYear(), view.getMonth() + 1, 0).getDate();
    for (let d = 1; d <= days; d++) {
      const day = new Date(view.getFullYear(), view.getMonth(), d);
      const btn = document.createElement("button");
      btn.type = "button";
      btn.textContent = d;
      btn.dataset.date = iso(day);
      if (day > max) btn.disabled = true;
      if (sameDay(day, max)) btn.classList.add("today");
      if (sameDay(day, selected)) btn.classList.add("selected");
      grid.appendChild(btn);
    }
  };

  const choose = (d) => {
    selected = d;
    hidden.value = d ? iso(d) : "";
    showText();
    close();
    field.focus();
  };
  const open = () => {
    view = new Date((selected || max).getFullYear(), (selected || max).getMonth(), 1);
    render();
    pop.hidden = false;
    field.setAttribute("aria-expanded", "true");
    (grid.querySelector(".selected") || grid.querySelector(".today") || prev).focus();
  };
  const close = () => {
    pop.hidden = true;
    field.setAttribute("aria-expanded", "false");
  };

  field.addEventListener("click", () => (pop.hidden ? open() : close()));
  [prev, next].forEach((btn) => btn.addEventListener("click", () => {
    view = new Date(view.getFullYear(), view.getMonth() + Number(btn.dataset.step), 1);
    render();
  }));
  grid.addEventListener("click", (e) => {
    const btn = e.target.closest("button");
    if (btn && !btn.disabled) choose(parse(btn.dataset.date));
  });
  box.querySelectorAll("[data-ago]").forEach((btn) => btn.addEventListener("click", () => {
    const d = new Date(max); d.setDate(d.getDate() - Number(btn.dataset.ago));
    choose(d);
  }));
  const clear = box.querySelector("[data-clear]");
  if (clear) clear.addEventListener("click", () => choose(null));

  document.addEventListener("click", (e) => { if (!pop.hidden && !box.contains(e.target)) close(); });
  box.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !pop.hidden) { e.preventDefault(); close(); field.focus(); }
  });

  showText();
});

// ---------------------------------------------------------------- film search (Log page)
// Type a title and pick the film from TMDB: fills in the title and year and uses
// that exact film's poster.
document.querySelectorAll(".film-search[data-search-url]").forEach((box) => {
  const input = box.querySelector('input[name="title"]');
  const tmdb = box.querySelector('input[name="tmdb_id"]');
  const list = box.querySelector(".film-results");
  const year = document.querySelector('input[name="year"]');
  let results = [], active = -1, timer = null, controller = null, picked = input.value;

  const show = (open) => {
    list.hidden = !open;
    input.setAttribute("aria-expanded", String(open));
  };
  const highlight = (i) => {
    active = i;
    [...list.children].forEach((li, n) => li.classList.toggle("active", n === i));
    if (list.children[i]) list.children[i].scrollIntoView({ block: "nearest" });
  };
  const message = (text) => {
    list.innerHTML = "";
    const li = document.createElement("li");
    li.className = "film-results-note";
    li.textContent = text;
    list.appendChild(li);
    results = [];
    show(true);
  };
  const render = () => {
    list.innerHTML = "";
    active = -1;
    if (!results.length) { message("No films found. You can still log it by typing the title."); return; }
    results.forEach((film, i) => {
      const li = document.createElement("li");
      li.setAttribute("role", "option");
      const thumb = document.createElement(film.poster ? "img" : "span");
      thumb.className = "film-thumb";
      if (film.poster) { thumb.src = film.poster; thumb.alt = ""; thumb.loading = "lazy"; }
      const text = document.createElement("span");
      text.className = "film-result-text";
      const name = document.createElement("strong");
      name.textContent = film.title;
      text.appendChild(name);
      if (film.year) {
        const y = document.createElement("span");
        y.className = "year";
        y.textContent = ` ${film.year}`;
        text.appendChild(y);
      }
      if (film.original_title) {
        const o = document.createElement("small");
        o.textContent = film.original_title;
        text.appendChild(o);
      }
      li.append(thumb, text);
      if (film.in_list) {
        const tag = document.createElement("span");
        tag.className = "tag";
        tag.textContent = "In your list";
        li.appendChild(tag);
      }
      li.addEventListener("mousedown", (e) => { e.preventDefault(); choose(i); });
      li.addEventListener("mousemove", () => { if (active !== i) highlight(i); });
      list.appendChild(li);
    });
    show(true);
  };
  const choose = (i) => {
    const film = results[i];
    if (!film) return;
    input.value = film.title;
    picked = film.title;
    tmdb.value = film.tmdb_id;
    if (year) year.value = film.year || "";
    show(false);
    if (box.dataset.autosubmit) { box.closest("form").submit(); return; } // watchlist: add it now
    const next = document.querySelector(".datepick-field") || year;
    if (next) next.focus();
  };
  const search = async (q) => {
    if (controller) controller.abort();
    controller = new AbortController();
    try {
      const resp = await fetch(`${box.dataset.searchUrl}?q=${encodeURIComponent(q)}`, { signal: controller.signal });
      const data = await resp.json();
      if (input.value.trim() !== q) return; // typed more since
      if (data.error) { message(data.error + " Type the title to log it anyway."); return; }
      results = data.results || [];
      render();
    } catch (err) {
      if (err.name !== "AbortError") message("Search isn't available right now. Type the title to log it anyway.");
    }
  };

  input.addEventListener("input", () => {
    if (input.value !== picked) tmdb.value = ""; // edited after picking: no longer that film
    clearTimeout(timer);
    const q = input.value.trim();
    if (q.length < 2) { show(false); return; }
    timer = setTimeout(() => search(q), 250);
  });
  input.addEventListener("keydown", (e) => {
    if (list.hidden || !results.length) { if (e.key === "Escape") show(false); return; }
    if (e.key === "ArrowDown") { e.preventDefault(); highlight(Math.min(active + 1, results.length - 1)); }
    else if (e.key === "ArrowUp") { e.preventDefault(); highlight(Math.max(active - 1, 0)); }
    else if (e.key === "Enter" && active >= 0) { e.preventDefault(); choose(active); }
    else if (e.key === "Escape") { e.preventDefault(); show(false); }
  });
  input.addEventListener("blur", () => setTimeout(() => show(false), 120));
  input.addEventListener("focus", () => { if (results.length && input.value !== picked) show(true); });
});

// ---------------------------------------------------------------- rankings search
// Filters the list as you type. Every word must match the title or year, in any
// order; ranks keep their real numbers. "/" jumps to the box, Esc clears it.
const rankSearch = document.getElementById("rank-search");
if (rankSearch) {
  const rows = [...document.querySelectorAll(".rank-row[data-search]")];
  const count = document.querySelector(".rank-search-count");
  const empty = document.querySelector(".rank-search-empty");
  const fold = (t) => t.normalize("NFKD").replace(/[̀-ͯ]/g, "").toLowerCase();
  const haystacks = rows.map((r) => fold(r.dataset.search));
  const filter = () => {
    const words = fold(rankSearch.value).split(/\s+/).filter(Boolean);
    let shown = 0;
    rows.forEach((row, i) => {
      const hit = words.every((w) => haystacks[i].includes(w));
      row.hidden = !hit;
      if (hit) shown++;
    });
    count.textContent = words.length ? `${shown} of ${rows.length}` : "";
    empty.hidden = shown > 0;
  };
  rankSearch.addEventListener("input", filter);
  rankSearch.addEventListener("keydown", (e) => {
    if (e.key === "Escape") { rankSearch.value = ""; filter(); }
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "/" && !e.target.matches("input, textarea")) { e.preventDefault(); rankSearch.focus(); }
  });
}

// ---------------------------------------------------------------- star switch
// Flips between your stars and Elo stars in place (no reload, page stays put)
// and saves the choice in the background.
document.querySelectorAll("form[data-star-switch]").forEach((form) => {
  const btn = form.querySelector('[role="switch"]');
  const label = form.querySelector(".star-switch-label");
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    const on = !document.body.classList.contains("elo-stars");
    document.body.classList.toggle("elo-stars", on);
    btn.setAttribute("aria-checked", String(on));
    label.textContent = on ? "Elo stars" : "My stars";
    btn.title = on ? "Showing stars from each film\u2019s Elo. Click to show the stars you gave."
                   : "Showing the stars you gave. Click to show stars from each film\u2019s Elo.";
    const body = new FormData(form);
    body.set("on", on ? "1" : "0");
    const saved = fetch(form.action, { method: "POST", body, headers: { "X-Requested-With": "fetch" } });
    // A list sorted by stars has to re-sort, so that one page reloads (scroll is kept).
    if (form.hasAttribute("data-reload")) saved.finally(() => location.reload());
  });
});

// The top bar sticks to the top of the screen. Share its height with the CSS so
// sticky bars (Swap) sit under it and #movie-12 jumps don't land behind it.
(function () {
  var bar = document.querySelector(".topbar-wrap");
  if (!bar) return;
  function measure() {
    document.documentElement.style.setProperty("--header-h", bar.offsetHeight + "px");
  }
  measure();
  window.addEventListener("resize", measure);
})();

// ---------------------------------------------------------------- show password
document.querySelectorAll(".password-toggle").forEach((label) => {
  const box = label.querySelector("input");
  const password = label.parentElement.querySelector('input[type="password"]');
  label.hidden = false;
  box.addEventListener("change", () => { password.type = box.checked ? "text" : "password"; });
  // Hide it again on submit, so the browser treats it as a password, not form text.
  password.form.addEventListener("submit", () => { box.checked = false; password.type = "password"; });
});
