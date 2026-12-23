/* The dining room. Every report carries this exact script; its data is in #report-data.
   Everything is readable without it. */
(() => {
"use strict";
const $ = (s, r = document) => r.querySelector(s), $$ = (s, r = document) => [...r.querySelectorAll(s)];
const D = JSON.parse($("#report-data").textContent), G = D.guests, R = D.reviews;
document.documentElement.classList.add("js");

const calm = matchMedia("(prefers-reduced-motion: reduce)"), phone = matchMedia("(max-width:900px)");
const glide = e => e && e.scrollIntoView({behavior: calm.matches ? "auto" : "smooth", block: "start"});
const move = (el, frames, o) => calm.matches || !el ? null : el.animate(frames, {duration: 420, easing: "cubic-bezier(.22,1,.36,1)", ...o});
const hop = (el, h = 9, delay = 0) => move(el, [{translate: "0 0", scale: "1 1"}, {translate: "0 1px", scale: "1.1 .88", offset: .18}, {translate: `0 ${-h}px`, scale: ".95 1.08", offset: .5}, {translate: "0 0", scale: "1.08 .92", offset: .82}, {translate: "0 0", scale: "1 1"}], {duration: 460, delay, easing: "ease-out"});

const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
const START = Date.parse(D.start), DAY = 864e5, last = D.days - 1;
const words = ms => { const d = new Date(ms); return MONTHS[d.getUTCMonth()] + " " + d.getUTCDate() + ", " + d.getUTCFullYear(); };
const dayOf = R.map(r => Math.min(last, Math.max(0, Math.round((Date.parse(r.date) - START) / DAY))));
const lower = R.map(r => r.text.toLowerCase());
const MOUTH = {sad: "M8.6 20c1.5-2.5 5.3-2.5 6.8 0M6.8 10.6l3 1.3M17.2 10.6l-3 1.3", happy: "M8 17.6c1.6 3 6.4 3 8 0", calm: "M9 18.6h6"};
const setMouth = (svg, m) => $(".mo", svg).setAttribute("d", MOUTH[m]);
const mood = g => G[g].kind === "praise" ? "happy" : "sad";

/* ---------------- seats and guests ---------------- */
const tables = $$(".tbl"), seats = $$(".seat"), tops = $$(".top");
const info = new Map(), seatOf = [], byReview = new Map();
seats.forEach(s => {
  const ids = s.dataset.guests.split(" ").map(Number);
  info.set(s, {ids, svg: $(".g", s), table: s.closest(".tbl")});
  ids.forEach(g => seatOf[g] = s);
  s.tabIndex = -1;
  s.disabled = false;
});
tops.forEach(t => t.disabled = false);
G.forEach((g, i) => { byReview.has(g.review) || byReview.set(g.review, []); byReview.get(g.review).push(i); });

const say = $(".say"), meta = $(".meta"), stars = $(".stars"), face = $(".face"), twinB = $(".twin"), todo = $("#todo"),
  all = $("#all"), found = $(".found"), word = $("#word"), filters = $$("[name=who]"), glow = $(".glow"), floor = $(".floor");
let cur = null, at = -1, clicked = null, twin = -1, group = null, day = last, hold = 0, playing = 0, opening = 0;

const query = () => word ? word.value.trim() : "";
const side = () => (filters.find(x => x.checked) || {}).value || "all";
const arrived = g => dayOf[G[g].review] <= day;
function passes(g) {
  const f = side(), q = query().toLowerCase();
  return (f === "all" || G[g].kind === f) && (!group || G[g][group[0]].includes(group[1])) && (!q || lower[G[g].review].includes(q));
}
const live = s => info.get(s).ids.filter(g => arrived(g) && passes(g));
const isOpen = s => !s.classList.contains("off") && !s.classList.contains("away");
const openSeats = () => seats.filter(isOpen);

const span = text => Object.assign(document.createElement("span"), {textContent: text});
/* The review in full, with the part that matters left bright. */
function quoted(text, q) {
  const found_ = q ? new RegExp(q.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), "iu").exec(text) : null;
  if (!found_) return [document.createTextNode(text)];
  const end = found_.index + found_[0].length, mark = document.createElement("b");
  mark.textContent = found_[0];
  return [span(text.slice(0, found_.index)), mark, span(text.slice(end))];
}

function light() {
  if (!cur || !glow) return;
  const f = floor.getBoundingClientRect(), r = info.get(cur).table.getBoundingClientRect(), c = cur.getBoundingClientRect();
  glow.style.transform = `translate(${c.left + c.width / 2 - f.left}px,${r.top + r.height / 2 - f.top}px)`;
}

const handledGuest = g => G[g].kind === "complaint" && G[g].issues.length > 0 && G[g].issues.every(i => isDone[i]);

function pick(s, o = {}) {
  if (!s || !say) return;
  const mine = info.get(s), open = live(s), g = o.g !== undefined ? o.g : open.length ? open[0] : mine.ids[0];
  if (s === cur && g === at && !o.force) { hop(mine.svg); return; }
  const moved = s !== cur || g !== at;
  if (cur) { cur.classList.remove("on"); cur.tabIndex = -1; }
  if (twin >= 0) seatOf[twin].classList.remove("too");
  cur = s; at = g;
  s.classList.add("on");
  s.tabIndex = 0;
  if (o.focus) s.focus({preventScroll: true});

  const guest = G[g], r = R[guest.review], q = query();
  say.replaceChildren(...quoted(r.text, q && lower[guest.review].includes(q.toLowerCase()) ? q : guest.quote));
  const bright = $("b", say);
  say.scrollTop = bright ? Math.max(0, bright.offsetTop - 32) : 0;
  stars.textContent = "\u2605".repeat(r.rating) + "\u2606".repeat(Math.max(0, 5 - r.rating));
  const many = open.length > 1 && open.includes(g) ? `, guest ${open.indexOf(g) + 1} of ${open.length} at this seat` : "";
  meta.textContent = r.rating + (r.rating === 1 ? " star, " : " stars, ") + words(Date.parse(r.date)) + ", " + mine.table.dataset.name + " table" + many;

  /* the same reviewer at another table */
  const same = byReview.get(guest.review).filter(x => seatOf[x] && arrived(x));
  twin = -1;
  for (let k = 1; k < same.length; k++) {
    const x = same[(same.indexOf(g) + k) % same.length];
    if (info.get(seatOf[x]).table !== mine.table) { twin = x; break; }
  }
  twinB.hidden = twin < 0;
  if (twin >= 0) {
    seatOf[twin].classList.add("too");
    twinB.textContent = "Also at the " + info.get(seatOf[twin]).table.dataset.name + " table";
  }

  const big = mine.svg.cloneNode(true), ok = handledGuest(g);
  setMouth(big, ok ? "calm" : mood(g));
  const colour = [...mine.table.classList].find(c => c !== "tbl" && c !== "topic");
  face.className = "face " + colour + (guest.kind === "praise" ? " h" : " u") + (ok ? " done" : "");
  face.replaceChildren(big);
  if (!o.quiet && moved) {
    hop(mine.svg);
    if (twin >= 0) hop(info.get(seatOf[twin]).svg, 6, 120);
    move(big, [{translate: "0 60%"}, {translate: "0 0"}], {duration: 380});
    move($(".mo", big), [{scale: "1 1"}, {scale: "1 1.7"}, {scale: "1 .8"}, {scale: "1 1.5"}, {scale: "1 1"}], {duration: 620, delay: 120, easing: "ease-in-out"});
  }
  const issue = group && group[0] === "issues" && guest.issues.includes(group[1]) ? group[1] : guest.issues[0];
  todo.hidden = issue === undefined;
  todo.dataset.i = issue === undefined ? "" : issue;
  light();
}

/* ---------------- one place decides who is here and who is dimmed ---------------- */
const counters = tables.map(t => [$(".cu", t), $(".ch", t), $$(".seat", t).flatMap(s => info.get(s).ids)]);
function apply() {
  seats.forEach(s => {
    const here = info.get(s).ids.filter(arrived), away = !here.length;
    s.classList.toggle("away", away);
    s.classList.toggle("off", !away && !here.some(passes));
    s.disabled = away;
  });
  counters.forEach(([unhappy, happy, ids]) => {
    let u = 0, h = 0;
    ids.forEach(g => { if (arrived(g)) G[g].kind === "praise" ? h++ : u++; });
    unhappy.textContent = u;
    happy.textContent = h;
  });
  if (cur && !isOpen(cur)) cur.tabIndex = -1;
  if (!seats.some(s => s.tabIndex === 0 && !s.disabled)) {
    const first = openSeats()[0];
    if (first) first.tabIndex = 0;
  }
}

function sift() {
  apply();
  const q = query(), open = openSeats();
  if (all) all.hidden = !group && !q && side() === "all";
  if (found) found.hidden = !q;
  if (q && found) {
    const n = new Set(open.flatMap(live).map(g => G[g].review)).size;
    found.textContent = n ? n + (n === 1 ? " guest" : " guests") + " said \u201c" + q + "\u201d." : "No seated guest said \u201c" + q + "\u201d.";
  }
  if (open.length) {
    if (!cur || !isOpen(cur) || q) pick(open[0], {force: true});
    else pick(cur, {force: true, quiet: true, g: live(cur).includes(at) ? at : live(cur)[0]});
  }
  if ((q || group) && open.length < 40) open.forEach((s, i) => hop(info.get(s).svg, 7, i * 18));
}

function reset() {
  if (filters[0]) filters[0].checked = true;
  group = null;
  if (word) word.value = "";
  sift();
}

/* the seat after the current one among those lit */
function onward(list, step = 1) {
  if (!list.length) return null;
  const i = list.indexOf(cur);
  return i < 0 ? list[0] : list[(i + step + list.length) % list.length];
}

filters.forEach(f => f.addEventListener("change", () => { group = null; sift(); }));
let typing;
word && word.addEventListener("input", () => {
  clearTimeout(typing);
  typing = setTimeout(() => {
    group = null;
    if (!filters.some(f => f.checked)) filters[0].checked = true;
    sift();
  }, 220);
});

seats.forEach(s => {
  s.addEventListener("click", () => {
    hold = Date.now();
    if (s.classList.contains("off")) reset();
    const open = live(s);
    if (s === cur && s === clicked && open.length > 1) pick(s, {focus: true, g: open[(open.indexOf(at) + 1) % open.length]});
    else if (s === cur) { s.focus({preventScroll: true}); hop(info.get(s).svg); }
    else pick(s, {focus: true});
    clicked = s;
  });
  s.addEventListener("pointerenter", e => {
    if (e.pointerType === "mouse" && s !== cur && isOpen(s) && !playing && Date.now() - hold > 1500) pick(s);
  });
  s.addEventListener("keydown", e => {
    const d = {ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1}[e.key];
    if (!d) return;
    e.preventDefault();
    const list = openSeats(), i = list.indexOf(s);
    if (list.length) pick(list[(i + d + list.length) % list.length], {focus: true});
  });
});
tops.forEach(t => t.addEventListener("click", () => {
  hold = Date.now();
  const list = $$(".seat", t.parentNode).filter(isOpen);
  if (list.length < 40) list.forEach((s, i) => hop(info.get(s).svg, 7, i * 22));
  pick(onward(list));
}));
$("#next") && $("#next").addEventListener("click", () => {
  hold = Date.now();
  if (cur && isOpen(cur)) {
    const open = live(cur), i = open.indexOf(at);
    if (i >= 0 && i < open.length - 1) { pick(cur, {g: open[i + 1]}); return; }
  }
  pick(onward(openSeats()), {force: true});
});
twinB && twinB.addEventListener("click", () => {
  hold = Date.now();
  const g = twin;
  if (g < 0) return;
  if (!passes(g)) reset();
  pick(seatOf[g], {g});
});
all && all.addEventListener("click", reset);
todo && todo.addEventListener("click", () => {
  const i = +todo.dataset.i;
  open(i);
  glide($(".fix"));
  tabs[i] && tabs[i].focus({preventScroll: true});
});

function show(key, n) {
  finish();
  setDay(last);
  if (word) word.value = "";
  filters.forEach(f => f.checked = false);
  group = [key, n];
  sift();
  const first = openSeats()[0];
  if (first) pick(first, {force: true});
  hold = Date.now();
  glide($(".bar"));
}
$$("[data-show]").forEach(b => b.addEventListener("click", () => show("issues", +b.dataset.show)));
$$("[data-love]").forEach(b => b.addEventListener("click", () => show("strengths", +b.dataset.love)));

/* ---------------- eyes follow the pointer, and people blink ---------------- */
let mx = 0, my = 0, due = false, seen = true;
const room = $(".room");
new IntersectionObserver(([x]) => seen = x.isIntersecting).observe(room);
/* In a very full room only the guest on the card looks around. */
const watchers = seats.length > 250 ? [] : seats.map(s => info.get(s).svg);
const look = () => {
  due = false;
  if (!seen) return;
  const big = $(".face .g"), eyes = big ? [...watchers, big] : watchers, box = eyes.map(g => g.getBoundingClientRect());
  eyes.forEach((g, i) => {
    const b = box[i], dx = mx - b.left - b.width / 2, dy = my - b.top - b.height * .44, d = Math.hypot(dx, dy) || 1, k = Math.min(1, d / 40) * 1.9;
    g.style.setProperty("--ex", (dx / d * k).toFixed(2) + "px");
    g.style.setProperty("--ey", (dy / d * k * .8).toFixed(2) + "px");
  });
};
addEventListener("pointermove", e => {
  if (calm.matches || e.pointerType !== "mouse") return;
  mx = e.clientX;
  my = e.clientY;
  if (!due) { due = true; requestAnimationFrame(look); }
}, {passive: true});
if (seats.length) setInterval(() => {
  if (calm.matches || !seen || document.hidden) return;
  const some = () => info.get(seats[Math.random() * seats.length | 0]).svg;
  [some(), some(), Math.random() < .2 ? $(".face .g") : null].forEach(g => {
    if (!g) return;
    g.classList.add("wink");
    setTimeout(() => g.classList.remove("wink"), 130);
  });
}, 420);

/* ---------------- the replay ---------------- */
const range = $("#day"), play = $("#play"), when = $(".when"), avg = $("#avg-rating"), hand = $(".hand"),
  weeks = $(".weeks"), bars = $$(".weeks i"), size = weeks ? +weeks.dataset.size : 1, average = avg ? avg.textContent : "";
function setDay(d) {
  day = d;
  apply();
  if (!range) return;
  range.value = d;
  let n = 0, sum = 0;
  dayOf.forEach((x, i) => { if (x <= d) { n++; sum += R[i].rating; } });
  const full = d >= last;
  avg.textContent = full ? average : n ? (sum / n).toFixed(2) : "N/A";
  hand.style.left = (full ? 100 : d / last * 100) + "%";
  bars.forEach((b, i) => b.classList.toggle("dim", i * size > d));
  when.textContent = full ? "All " + D.total + (D.total === 1 ? " review" : " reviews")
    : words(START + d * DAY) + ": " + n + (n === 1 ? " review" : " reviews") + " so far";
  if (full) range.removeAttribute("aria-valuetext");
  else range.setAttribute("aria-valuetext", when.textContent);
}
function stop() {
  cancelAnimationFrame(playing);
  playing = 0;
  clearTimeout(opening);
  opening = 0;
  if (play) play.textContent = day >= last ? "Replay the reviews" : "Keep playing";
}
const settle = () => { if (cur && !isOpen(cur)) pick(openSeats()[0]); else if (cur) pick(cur, {force: true, quiet: true, g: at}); else pick(openSeats()[0], {quiet: true}); };
function run(ms, from) {
  const t0 = performance.now();
  play.textContent = "Pause";
  const tick = t => {
    const k = Math.min(1, Math.max(0, t - t0) / ms), d = Math.round(from + (last - from) * k);
    if (d !== day || k === 1) setDay(d);
    if (k < 1) playing = requestAnimationFrame(tick);
    else { stop(); settle(); }
  };
  playing = requestAnimationFrame(tick);
}
/* end the opening sequence at once */
function finish() {
  const was = opening;
  stop();
  if (was) { setDay(last); stop(); settle(); }
}
play && play.addEventListener("click", () => {
  if (playing) { stop(); return; }
  const from = day >= last ? 0 : day;
  setDay(from);
  run(last ? 9000 * (1 - from / last) + 200 : 600, from);
});
range && range.addEventListener("input", () => {
  const v = +range.value;
  stop();
  setDay(v);
  stop();
  const open = openSeats();
  if (cur && !isOpen(cur) && open.length) pick(open[open.length - 1], {quiet: true});
});

/* ---------------- fix first ---------------- */
const tabs = $$(".tab"), panels = $$(".panel");
function open(i) {
  tabs.forEach((t, n) => {
    t.setAttribute("aria-expanded", n === i);
    panels[n].classList.toggle("show", n === i);
  });
  if (panels[i]) $$(".faces .g", panels[i]).forEach((g, n) => hop(g, 7, 140 + Math.min(n, 30) * 35));
}
tabs.forEach((t, i) => t.addEventListener("click", () => {
  const shut = phone.matches && t.getAttribute("aria-expanded") === "true";
  open(shut ? -1 : i);
}));

const boxes = $$("input[data-step]"), isDone = [], KEY = "review-insights:" + D.id, unsaved = $("#unsaved-note"),
  framed = window.parent !== window;
const valid = list => list.filter(n => Number.isInteger(n) && n >= 0 && n < D.steps);
let done = new Set(), store = null, loaded = false; // loaded: the app's saved list has arrived
if (!framed && boxes.length) {
  try {
    const s = window.localStorage;
    s.setItem(KEY + ":test", "1");
    s.removeItem(KEY + ":test");
    store = s;
  } catch {
    unsaved.hidden = false;
  }
  try {
    const saved = JSON.parse(store.getItem(KEY) || "[]");
    if (Array.isArray(saved)) done = new Set(valid(saved));
  } catch {
    /* nothing usable was saved */
  }
}
function save() {
  const list = [...done].sort((a, b) => a - b);
  if (framed) window.parent.postMessage({type: "review-insights:steps", done: list, loaded}, "*");
  else if (store) {
    try { store.setItem(KEY, JSON.stringify(list)); }
    catch { unsaved.hidden = false; }
  }
}

function party(el) {
  if (calm.matches || !el) return;
  const r = el.getBoundingClientRect(), colours = ["--sad", "--happy", "--mari", "--sky", "--lilac", "--rose"];
  for (let i = 0; i < 22; i++) {
    const d = document.createElement("i"), a = i / 22 * 6.283, k = 50 + i % 4 * 22;
    d.className = "bit";
    d.style.cssText = `left:${r.left + r.width / 2 + scrollX}px;top:${r.top + r.height / 2 + scrollY}px;background:var(${colours[i % 6]})`;
    document.body.append(d);
    d.animate([{transform: "translate(-50%,-50%) scale(.3)"}, {transform: `translate(${Math.cos(a) * k}px,${Math.sin(a) * k - 24}px) rotate(${i * 40}deg) scale(1)`, offset: .5}, {transform: `translate(${Math.cos(a) * k * 1.2}px,${Math.sin(a) * k + 50}px) rotate(${i * 90}deg) scale(0)`}], {duration: 900, easing: "cubic-bezier(.2,.7,.4,1)"}).onfinish = () => d.remove();
  }
}

/* first: a saved state is being shown, so nothing celebrates */
function tally(first) {
  const total = $(".tally");
  if (total) total.textContent = boxes.filter(b => b.checked).length + " of " + boxes.length + (boxes.length === 1 ? " step done" : " steps done");
  panels.forEach((p, i) => {
    const list = $$("input[data-step]", p), left = list.filter(b => !b.checked).length, t = tabs[i], was = isDone[i],
      over = list.length > 0 && !left;
    isDone[i] = over;
    t.classList.toggle("done", over);
    p.classList.toggle("done", over);
    $(".go", t).style.strokeDashoffset = list.length ? left / list.length : 1;
    $("small", t).textContent = over ? "Done" : t.dataset.word + (list.length ? ", " + left + (left === 1 ? " step left" : " steps left") : "");
    const note = $(".handled", p);
    if (note) note.hidden = !over;
    $$(".faces .g", p).forEach((g, k) => {
      setMouth(g, over ? "calm" : "sad");
      if (!first && over && !was) hop(g, 12, Math.min(k, 30) * 45);
    });
    if (!first && over && !was) party($(".ring", t));
  });
  seats.forEach(s => {
    const {ids, svg} = info.get(s), ok = ids.every(handledGuest);
    if (ok !== s.classList.contains("done")) {
      s.classList.toggle("done", ok);
      setMouth(svg, ok ? "calm" : mood(ids[0]));
    }
  });
  if (cur) pick(cur, {force: true, quiet: true, g: at});
}

function tick() { boxes.forEach(b => b.checked = done.has(+b.dataset.step)); }
boxes.forEach(b => b.addEventListener("change", () => {
  const n = +b.dataset.step;
  b.checked ? done.add(n) : done.delete(n);
  save();
  tally();
}));
tick();
tally(true);
open(0);

if (framed) {
  addEventListener("message", e => {
    if (e.source !== window.parent) return;
    const m = e.data;
    if (!m || m.type !== "review-insights:load" || !Array.isArray(m.done)) return;
    loaded = true;
    done = new Set(valid(m.done));
    tick();
    tally(true);
  });
  window.parent.postMessage({type: "review-insights:ready"}, "*");
}

/* ---------------- empty chairs ---------------- */
const wait = $(".wait");
if (wait) {
  const row = $(".row input", wait), out = $("output", wait), goal = $("#goal"), chairs = $$(".chairs i", wait),
    per = +wait.dataset.per, needed = +wait.dataset.guests, was = goal.textContent;
  let sat = 0;
  const sit = () => {
    const k = +row.value, n = Math.min(k * per, needed), v = k ? ((D.sum + 5 * n) / (D.total + n)).toFixed(2) : was;
    chairs.forEach((c, i) => {
      c.classList.toggle("in", i < k);
      if (i < k && i >= sat) hop($(".g", c), 12, (i - sat) * 30);
    });
    goal.textContent = v;
    wait.classList.toggle("full", k === chairs.length);
    if (k === chairs.length && sat < k) party(goal);
    sat = k;
    out.textContent = n ? n + (n === 1 ? " more 5-star review takes" : " more 5-star reviews take") + " you from " + was + " to " + v + "."
      : "Click or drag along the chairs to seat happy guests.";
  };
  row.addEventListener("input", sit);
  sit();
}

/* ---------------- lids ---------------- */
const dishes = $$(".dish"), pops = $$(".pop");
const order = i => {
  dishes.forEach((d, n) => { d.parentNode.classList.toggle("on", n === i); d.setAttribute("aria-expanded", n === i); });
  pops.forEach((p, n) => p.classList.toggle("show", n === i));
};
dishes.forEach((d, i) => d.addEventListener("click", () => order(i)));
order(0);

/* ---------------- opening: the room fills once, in the order the reviews came in ---------------- */
setDay(last);
stop();
pick(seats.find(s => info.get(s).ids.some(g => G[g].issues.includes(0))) || seats[0], {quiet: true});
addEventListener("resize", light);
if (!calm.matches && range && seats.length && last > 0 && scrollY < 200 && !document.hidden) {
  setDay(0);
  run(1500, 0);
  opening = setTimeout(finish, 2500);
  document.addEventListener("visibilitychange", () => opening && finish());
  addEventListener("pointerdown", () => opening && finish(), true);
  addEventListener("keydown", () => opening && finish(), true);
}
addEventListener("beforeprint", () => {
  finish();
  setDay(last);
  $$("details").forEach(d => d.open = false);
});
})();
