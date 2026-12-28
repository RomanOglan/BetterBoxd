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
