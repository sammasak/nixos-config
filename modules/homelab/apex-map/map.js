import { matches, plannedOn } from "./plan.js";

const now = new Date();
const days = (list) => list.split(",").map(Number);
for (const host of document.querySelectorAll("[data-wake]")) {
  const on = plannedOn(
    { days: days(host.dataset.wakeDays), time: host.dataset.wake },
    { days: days(host.dataset.offDays), time: host.dataset.off },
    now,
  );
  host.querySelector(".dot").classList.add(on ? "on" : "off");
  host.querySelector(".state").textContent = on ? "planned on now" : "planned off now";
}

const query = document.getElementById("q");
const filter = () => {
  for (const host of document.querySelectorAll(".host")) {
    const whole = matches(query.value, host.dataset.text);
    let shown = 0;
    for (const card of host.querySelectorAll(".cards li")) {
      card.hidden = !(whole || matches(query.value, card.textContent));
      shown += card.hidden ? 0 : 1;
    }
    host.hidden = !(whole || shown > 0);
  }
};
query.hidden = false;
query.addEventListener("input", filter);
query.addEventListener("keydown", (event) => {
  if (event.key === "Escape") {
    query.value = "";
    filter();
    query.blur();
  }
  if (event.key === "Enter") {
    const hit = document.querySelector(".host:not([hidden]) .cards li:not([hidden]) a.site");
    if (hit) location.href = hit.href;
  }
});
addEventListener("keydown", (event) => {
  if (event.key === "/" && document.activeElement !== query) {
    event.preventDefault();
    query.focus();
  }
});

const [first, ...rest] = document.querySelectorAll(".live iframe");
const signedIn = () =>
  new Promise((done) => {
    const probe = new Image();
    probe.onload = () => done(true);
    probe.onerror = () => done(false);
    probe.src = new URL("/signed-in.svg", first.src).href;
  });
const others = async () => {
  if (rest.length && (await signedIn())) {
    for (const frame of rest.splice(0)) frame.src = frame.dataset.src;
  }
};
if (first) {
  first.addEventListener("load", others);
  others();
}
