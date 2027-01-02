import assert from "node:assert/strict";
import { test } from "node:test";
import { afterSignIn, lastAt, matches, plannedOn } from "./plan.js";

const weekdays = [1, 2, 3, 4, 5];
const everyDay = [0, 1, 2, 3, 4, 5, 6];
const asus = [[{ days: weekdays, time: "08:30" }], { days: everyDay, time: "21:00" }];
const msi = [
  [
    { days: weekdays, time: "08:30" },
    { days: [0, 6], time: "11:00" },
  ],
  { days: everyDay, time: "21:00" },
];
const at = (day, time) => new Date(`2026-12-${day}T${time}:00`);

test("a weekday inside the window is planned on", () => {
  assert.equal(plannedOn(...asus, at(28, "09:00")), true);
  assert.equal(plannedOn(...msi, at(28, "20:59")), true);
});

test("before the wake, after the off and on the weekend it is planned off", () => {
  assert.equal(plannedOn(...asus, at(28, "08:00")), false);
  assert.equal(plannedOn(...asus, at(30, "22:00")), false);
  assert.equal(plannedOn(...asus, at(26, "12:00")), false);
  assert.equal(plannedOn(...msi, at(27, "10:59")), false);
});

test("msi is planned on Saturday and Sunday from 11:00 to 21:00, asus is not", () => {
  assert.equal(plannedOn(...msi, at(26, "11:00")), true);
  assert.equal(plannedOn(...msi, at(27, "20:59")), true);
  assert.equal(plannedOn(...msi, at(26, "21:00")), false);
  assert.equal(plannedOn(...asus, at(26, "11:00")), false);
});

test("the last event looks back across the weekend", () => {
  assert.deepEqual(lastAt(weekdays, "08:30", at(27, "12:00")), at(25, "08:30"));
  assert.equal(lastAt([], "08:30", at(27, "12:00")), null);
});

test("the filter ignores case and surrounding space", () => {
  assert.equal(matches("  GraF ", "grafana.sammasak.dev Grafana"), true);
  assert.equal(matches("ntfy", "grafana.sammasak.dev"), false);
  assert.equal(matches("", "anything"), true);
});

const frames = () => {
  const loads = [];
  const first = { addEventListener: (event, run) => event === "load" && loads.push(run) };
  const rest = [{ dataset: { src: "b" } }, { dataset: { src: "c" } }];
  return { first, rest: [...rest], frames: rest, load: () => Promise.all(loads.map((run) => run())) };
};

test("the other panels wait until a probe finds the Grafana session, then load once", async () => {
  const page = frames();
  const answers = [false, false, true, true];
  let asked = 0;
  await afterSignIn(page.first, page.rest, async () => answers[asked++]);
  assert.deepEqual(page.frames.map((f) => f.src), [undefined, undefined]);
  await page.load();
  assert.deepEqual(page.frames.map((f) => f.src), [undefined, undefined]);
  await page.load();
  assert.deepEqual(page.frames.map((f) => f.src), ["b", "c"]);
  page.frames[0].src = "moved";
  await page.load();
  assert.equal(page.frames[0].src, "moved");
  assert.equal(asked, 3);
});

test("a session already there loads the other panels before the first frame does", async () => {
  const page = frames();
  await afterSignIn(page.first, page.rest, async () => true);
  assert.deepEqual(page.frames.map((f) => f.src), ["b", "c"]);
});
