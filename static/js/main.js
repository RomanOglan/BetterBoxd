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
