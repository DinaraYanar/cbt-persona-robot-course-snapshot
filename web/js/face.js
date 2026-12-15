// The persona's face: Dinara's drawings (A, M, F), drawn and moved as in the approved preview v49
// (11 Dec 2026). The layers and their places are in img/faces/manifest.json (the preview's own files).
//
// What moves, as in v49: the eyes blink and look around, the body breathes, the head bobs while the
// persona speaks, tilts and sometimes looks aside, the hair swings, an expression fades into the next
// (0.18 s), and the mouth follows the sound of the persona's voice (open / small / ee / oh / oo / f).
// Added on the site (Dinara, 11 Dec): the face nods while the participant types or speaks, and its
// eyes follow the mouse pointer.
//
// The page uses it like this:
//   PersonaFace.start(canvas, "A" | "M" | "F")   which face (the server says: X persona = A)
//   PersonaFace.setExpression(name)               neutral, attentive, empathic, concerned, thoughtful,
//                                                 warm, thinking
//   PersonaFace.attachVoice(audioElement)         the mouth follows this element's sound
//   PersonaFace.userTyped()                       the participant pressed a key in the field
//   PersonaFace.setListening(true | false)        the participant records an answer (microphone)
//
// Expressions: "attentive" = the neutral face with the eyes on the participant (7 Dec);
// "thinking" has its own eyes and brows and the thoughtful mouth.
(function () {
  "use strict";

  const EXPRESSIONS = ["neutral", "attentive", "empathic", "concerned", "thoughtful", "warm", "thinking"];
  const REST_MOUTH = { attentive: "neutral", thinking: "thoughtful" };
  const EYES = { thinking: "thinking" };
  const BROWS = { attentive: "neutral" };

  // The settings of v49 as Dinara approved them (its sliders and buttons at their start values)
  const MOUTH = {
    small: 0.06,       // sound level above which the mouth is "small"
    open: 0.18,        // ... and above which it is "open"
    release: 0.82,     // how slowly the level falls
    hold: 70,          // ms a mouth shape stays at least
    fade: 50,          // ms one mouth shape fades into the next
    hysteresis: 0.02,
    bright: -3,        // "ee" if the sound is brighter than this (dB)
    dark: -25,         // "oh" / "oo" if it is darker than this (dB)
    hiss: 5,           // "f" if it hisses more than this (dB)
  };
  const FADE = 180;    // ms one expression fades into the next
  const POINTER_MS = 2000; // the eyes follow the pointer while it moved within this time
  const TYPING_MS = 1500;  // the participant counts as "speaking" this long after a key press

  // What moves. Off when the computer asks for less motion: no breathing, bobbing, tilting or looking
  // aside; the blink, the mouth, the nod and the eyes on the pointer stay.
  const still = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const F = { bob: !still, breath: !still, gaze: !still, fade: true, turn: true, glance: !still, htilt: !still };

  const S = { av: null, ex: "neutral", blink: 0, talk: "closed", user: false };
  let M = null;        // the manifest of the chosen face
  let imgs = null;
  let cv = null;
  let cx = null;
  let running = false;
  const off = document.createElement("canvas");
  const ox = off.getContext("2d");

  let cur = { brows: "neutral", eyes: "open", mouth: "neutral" };
  let prev = null;
  let fadeT = 0;

  function restOf(e) { return REST_MOUTH[e] || e; }
  function eyesOf(e) { return EYES[e] || "open"; }

  // --- Loading ---
  function start(canvas, avatar) {
    if (running || !canvas || !["A", "M", "F"].includes(avatar)) {
      return Promise.resolve(false);
    }
    running = true;
    cv = canvas;
    cx = cv.getContext("2d");
    S.av = avatar;
    return fetch("img/faces/manifest.json")
      .then(function (response) { return response.json(); })
      .then(function (all) {
        M = all[avatar];
        cv.width = M.w;
        cv.height = M.h - 24;
        imgs = {};
        const waits = [];
        for (const [key, layer] of Object.entries(M.layers)) {
          const image = new Image();
          waits.push(new Promise(function (done) { image.onload = done; image.onerror = done; }));
          image.src = "img/faces/" + layer.file;
          imgs[key] = image;
        }
        return Promise.all(waits);
      })
      .then(function () {
        setExpression(S.ex, true);
        requestAnimationFrame(tick);
        return true;
      })
      .catch(function () {
        running = false; // no face: the plate stays empty, the session goes on
        return false;
      });
  }

  function setExpression(e, now) {
    if (!EXPRESSIONS.includes(e) || (e === S.ex && !now)) {
      return;
    }
    const next = { brows: BROWS[e] || e, eyes: eyesOf(e), mouth: restOf(e) };
    prev = F.fade && !now ? { ...cur } : null;
    fadeT = performance.now();
    cur = next;
    S.ex = e;
  }

  function browTo(b) {
    if (cur.brows === b) return;
    prev = F.fade ? { ...cur } : null;
    fadeT = performance.now();
    cur = { ...cur, brows: b };
  }

  // --- The participant: typing, speaking, the pointer ---
  let typedAt = -1e9;
  let listening = false;
  function userTyped() { typedAt = performance.now(); }
  function setListening(on) { listening = !!on; }

  // The pointer anywhere on the page, in the canvas's own pixels (the drawing is "contain"ed in its box)
  const G = { x: 0, y: 0, tx: 0, ty: 0, next: 0, px: null, py: null, movedAt: -1e9 };
  document.addEventListener("pointermove", function (event) {
    if (!cv || !M) return;
    const box = cv.getBoundingClientRect();
    if (box.width === 0 || box.height === 0) return;
    const scale = Math.min(box.width / cv.width, box.height / cv.height);
    const left = box.left + (box.width - cv.width * scale) / 2;
    const top = box.top + (box.height - cv.height * scale); // the drawing stands on the bottom of its box
    G.px = (event.clientX - left) / scale;
    G.py = (event.clientY - top) / scale;
    G.movedAt = performance.now();
  }, { passive: true });
  document.documentElement.addEventListener("pointerleave", function () { G.px = G.py = null; });

  function pointerKnown(t) { return G.px !== null && t - G.movedAt < POINTER_MS; }

  function userTarget(t) {
    if (!pointerKnown(t)) return [0, 0];
    let x = (G.px - M.face[0]) / (M.w * 0.45);
    let y = (G.py - M.face[1]) / (M.h * 0.4);
    const l = Math.hypot(x, y);
    if (l > 1) { x /= l; y /= l; }
    return [x, y];
  }

  // --- The voice: the mouth follows the sound of the audio element ---
  let audioEl = null;
  let ac = null;
  let an = null;
  let src = null;
  let buf = null;
  let fbuf = null;

  // An iPhone or iPad suspends an audio context now and then, and a voice that goes through it is then
  // silent until the next tap (Binura, 12 Dec 2026). There the mouth moves by itself while the voice plays.
  const APPLE_TOUCH = /iPad|iPhone|iPod/.test(navigator.userAgent) ||
    (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);

  function attachVoice(element) {
    audioEl = element;
    if (APPLE_TOUCH) return;
    // A browser lets sound be analysed only after a click or a key on the page: get ready then.
    const ready = function () { ensureAudio(); };
    document.addEventListener("pointerdown", ready, true);
    document.addEventListener("keydown", ready, true);
    element.addEventListener("play", ready);
  }

  function ensureAudio() {
    const Context = window.AudioContext || window.webkitAudioContext;
    if (!Context || !audioEl) return;
    try {
      if (!ac) {
        ac = new Context();
        ac.onstatechange = connectAudio;
      }
      if (ac.state !== "running") {
        ac.resume().then(connectAudio, function () {});
      }
      connectAudio();
    } catch (problem) {
      // no analyser: the mouth moves by itself while the voice plays (see voiceLevel)
    }
  }

  // The element's sound goes through the analyser only once the audio context runs: a context that
  // does not run would silence the voice.
  function connectAudio() {
    if (src || !ac || ac.state !== "running") return;
    try {
      an = ac.createAnalyser();
      an.fftSize = 2048;
      an.smoothingTimeConstant = 0.3;
      buf = new Float32Array(an.fftSize);
      fbuf = new Float32Array(an.frequencyBinCount);
      src = ac.createMediaElementSource(audioEl);
      src.connect(an);
      an.connect(ac.destination);
    } catch (problem) {
      an = null;
      src = null;
    }
  }

  function voicePlaying() {
    return !!audioEl && !audioEl.paused && !audioEl.ended && !audioEl.muted;
  }

  const V = { bright: 0, hiss: -30, simShape: "mid", simNext: 0 };
  function bandE(lo, hi) {
    const hz = ac.sampleRate / 2 / fbuf.length;
    let e = 1e-12;
    for (let i = Math.floor(lo / hz); i < Math.min(fbuf.length, Math.ceil(hi / hz)); i++) {
      e += Math.pow(10, fbuf[i] / 10);
    }
    return e;
  }
  function spectrum() {
    an.getFloatFrequencyData(fbuf);
    const lo = bandE(200, 1200), mid = bandE(1500, 3500), all = bandE(200, 4000), hi = bandE(4000, 10000);
    const b = 10 * Math.log10(mid / lo), h = 10 * Math.log10(hi / all);
    V.bright = V.bright * 0.5 + b * 0.5;
    V.hiss = V.hiss * 0.5 + h * 0.5;
  }

  // Without an analyser (an old browser, or no click yet) the voice still moves the mouth: the
  // preview's "simulated speech", a syllable rhythm.
  let simT0 = 0;
  function simLevel(t) {
    const s = (t - simT0) / 1000;
    const syl = Math.max(0, Math.sin(s * 2 * Math.PI * 4.2)) * (0.5 + 0.5 * Math.sin(s * 1.3));
    const phrase = (s % 3.2) < 2.6 ? 1 : 0;
    return phrase * syl * 0.35 * (0.7 + 0.3 * Math.random());
  }

  function shape(t, live) {
    if (!live) {
      if (t > V.simNext) {
        const r = Math.random();
        V.simShape = r < 0.25 ? "front" : r < 0.45 ? "back" : r < 0.52 ? "fric" : "mid";
        V.simNext = t + 110 + Math.random() * 120;
      }
      return V.simShape;
    }
    if (V.hiss > MOUTH.hiss) return "fric";
    if (V.bright > MOUTH.bright) return "front";
    if (V.bright < MOUTH.dark) return "back";
    return "mid";
  }

  // --- Pose: yaw / pitch in [-1, 1], roll in degrees ---
  const P = { yaw: 0, pitch: 0, roll: 0, nod: 0 };
  const DEPTH = { hair: 0.45, head: 0.55, feat: 1 };
  let curDepth = 0;
  let bobY = 0, tilt = 0, breathY = 0, talkEnv = 0;

  function layer(k, a) {
    if (a === undefined) a = 1;
    const L = M.layers[k];
    if (!L || !imgs[k] || a <= 0) return;
    const d = curDepth, tk = M.turnK || 1;
    const dx = F.turn ? P.yaw * d * 14 * tk : 0, dy = F.turn ? P.pitch * d * 9 : 0;
    cx.globalAlpha = a;
    cx.drawImage(imgs[k], L.x + dx, L.y + dy);
    cx.globalAlpha = 1;
  }

  // Head tilt: now and then a small sideways tilt of the head, light or medium
  const HT = { t0: -1, ang: 0, hold: 0, lvl: "-", next: performance.now() + 4000 };
  function tiltTick(t) {
    if (!F.htilt) { HT.t0 = -1; return 0; }
    if (HT.t0 < 0 && t > HT.next) {
      HT.t0 = t;
      HT.lvl = Math.random() < 0.55 ? "light" : "medium";
      const a = { light: 1.5, medium: 3 }[HT.lvl];
      HT.ang = (Math.random() < 0.5 ? -1 : 1) * a * (0.8 + 0.4 * Math.random());
      HT.hold = 1000 + Math.random() * 1500;
    }
    if (HT.t0 >= 0) {
      if (t - HT.t0 < HT.hold) return HT.ang;
      HT.t0 = -1;
      HT.next = t + (talkEnv > 0.5 ? 2500 + Math.random() * 3000 : 4000 + Math.random() * 5000);
    }
    return 0;
  }

  // Look aside: now and then a short turn of the head to one side, the eyes first, then back
  // (more often while the persona speaks)
  const GL = { t0: -1, dir: 0, amp: 0, pit: 0, hold: 0, eye: 1, lvl: "light", next: performance.now() + 2500 };
  function glanceTick(t, locked) {
    if (!F.glance || locked) { GL.t0 = -1; return { on: false, yaw: 0, pitch: 0, dir: 0, py: 0 }; }
    const speaking = talkEnv > 0.5;
    if (GL.t0 < 0 && t > GL.next) {
      GL.t0 = t;
      GL.dir = Math.random() < 0.5 ? -1 : 1;
      const r = Math.random();
      GL.lvl = r < 0.4 ? "light" : r < 0.7 ? "medium" : "high";
      const L = { light: [0.3, 0.12, 1.0, 600, 700], medium: [0.55, 0.15, 1.2, 700, 900], high: [1.0, 0.2, 1.7, 900, 800] }[GL.lvl];
      GL.amp = L[0] + L[1] * Math.random();
      GL.eye = L[2];
      GL.pit = (Math.random() - 0.6) * 0.25;
      GL.hold = L[3] + Math.random() * L[4];
    }
    if (GL.t0 >= 0) {
      if (t - GL.t0 < GL.hold) return { on: true, yaw: GL.dir * GL.amp, pitch: GL.pit, dir: GL.dir * GL.eye, py: GL.pit };
      GL.t0 = -1;
      GL.next = t + (speaking ? 2500 + Math.random() * 3000 : 4500 + Math.random() * 4500);
    }
    return { on: false, yaw: 0, pitch: 0, dir: 0, py: 0 };
  }

  // The eyes: on the participant (pointer, typing, speaking, "attentive"), else wandering a little
  function gazeTick(t) {
    const [ux, uy] = userTarget(t);
    const locked = pointerKnown(t) || S.user || S.ex === "attentive";
    const gl = glanceTick(t, locked);
    if (locked) { G.tx = ux; G.ty = uy; }
    else if (gl.on) { G.tx = gl.dir; G.ty = gl.py * 2; }
    else if (t > G.next) {
      const r = Math.random();
      let big = false;
      if (r < 0.5) { G.tx = 0; G.ty = 0; }
      else {
        big = Math.random() < 0.3;
        const a = Math.random() * 2 * Math.PI, d = big ? 1.6 + 0.4 * Math.random() : 0.5 + 0.5 * Math.random();
        G.tx = Math.cos(a) * d;
        G.ty = Math.sin(a) * d * 0.6;
      }
      G.next = t + (G.tx === 0 && G.ty === 0 ? 1600 + Math.random() * 2400 : big ? 500 + Math.random() * 500 : 500 + Math.random() * 1400);
    }
    if (!F.gaze && !locked) { G.tx = 0; G.ty = 0; }
    G.x += (G.tx - G.x) * 0.45;
    G.y += (G.ty - G.y) * 0.45;
    // the head follows the participant partly, slower than the eyes
    const hy = locked ? ux * 0.6 : gl.yaw, hp = locked ? uy * 0.4 : gl.pitch;
    P.yaw += (hy - P.yaw) * 0.06;
    const rollT = tiltTick(t) + (gl.on && GL.lvl !== "light" ? gl.yaw * -2 : 0);
    P.roll += (rollT - P.roll) * 0.05;
    P.pitch += (hp + P.nod - P.pitch) * 0.25;
  }

  // Nods while the participant types or speaks
  let nodT = -1, nextNod = 0;
  function nodTick(t) {
    if (S.user && nodT < 0 && t > nextNod) {
      nodT = t;
      nextNod = t + 1500 + Math.random() * 2000;
    }
    if (nodT >= 0) {
      const d = (t - nodT) / 650;
      P.nod = d < 1 ? Math.sin(d * Math.PI) * 1.35 : 0;
      if (d >= 1) nodT = -1;
    } else {
      P.nod = 0;
    }
  }

  // Open eyes: the white, the iris clipped by the mask, the lid shadow (multiply), the lines on top
  function drawOpenEyes(a) {
    const I = M.layers["Eyes/iris"], K = M.layers["Eyes/mask"];
    if (!I || !K || !imgs["Eyes/iris"]) { layer("Eyes/open", a); return; }
    layer("Eyes/no iris", a);
    const R = M.irisR, gx = G.x - (F.turn ? P.yaw * 0.35 : 0), gy = G.y - (F.turn ? P.pitch * 0.35 : 0);
    const dx = gx * R * 0.24, dy = gy * R * 0.12;
    if (off.width !== K.w || off.height !== K.h) { off.width = K.w; off.height = K.h; }
    ox.globalCompositeOperation = "source-over";
    ox.clearRect(0, 0, K.w, K.h);
    ox.drawImage(imgs["Eyes/iris"], I.x - K.x + dx, I.y - K.y + dy);
    ox.globalCompositeOperation = "destination-in";
    ox.drawImage(imgs["Eyes/mask"], 0, 0);
    const d = curDepth, px = F.turn ? P.yaw * d * 14 * (M.turnK || 1) : 0, py = F.turn ? P.pitch * d * 9 : 0;
    cx.globalAlpha = a;
    cx.drawImage(off, K.x + px, K.y + py);
    cx.globalAlpha = 1;
    if (imgs["Eyes/shade"]) {
      cx.globalCompositeOperation = "multiply";
      layer("Eyes/shade", a);
      cx.globalCompositeOperation = "source-over";
    }
    layer("Eyes/lines", a);
  }
  function drawEyes(name, a) {
    if (name === "open") drawOpenEyes(a);
    else layer("Eyes/" + name, a);
  }

  // Hair strands: each swings around its root on a damped spring, pushed by the head's tilt, turn and bob
  const HS = {};
  let hsLast = null;
  function hairTick(t) {
    const R = tilt + P.roll, Y = P.yaw, B = bobY;
    if (!hsLast) { hsLast = { t, R, Y, B }; return; }
    const dt = Math.min(0.05, (t - hsLast.t) / 1000);
    if (dt <= 0) return;
    const dR = R - hsLast.R, dY = Y - hsLast.Y, dB = B - hsLast.B;
    hsLast = { t, R, Y, B };
    if (!M.strands) return;
    const ph = M.phys || {}, K = ph.K || 48, D = ph.D || 4.2, GM = ph.g || 1; // the hair's weight per face
    const all = M.strands.map((s) => [s.k, s.g, s.side, s.parent]).concat([[M.hairBack.k, 0.5, 0, null]]);
    for (const [k, g, side, par] of all) {
      const h = HS[k] || (HS[k] = { a: 0, v: 0, d: 0 });
      const a0 = h.a;
      h.a += (-dR + dY * 7 + dB * 0.15 * side) * g * GM;  // the strand lags behind the head for a moment
      if (par && HS[par]) h.a -= HS[par].d * 0.6;          // a lower piece lags behind the piece above it
      const idle = F.breath ? Math.sin(t / 1700 + side) * 0.35 * g * GM : 0;
      h.v += (-K * (h.a - idle) - D * h.v) * dt;
      h.a += h.v * dt;
      h.a = Math.max(-7, Math.min(7, h.a));
      h.d = h.a - a0;
    }
  }
  function strand(k, depth) {
    const find = (key) => (M.strands || []).find((s) => s.k === key) || (M.hairBack && M.hairBack.k === key ? M.hairBack : null);
    curDepth = depth;
    const chain = [];
    for (let sd = find(k); sd; sd = sd.parent ? find(sd.parent) : null) chain.unshift(sd);
    if (!chain.length) { layer(k); return; }
    cx.save();
    for (const sd of chain) {
      const a = (HS[sd.k] ? HS[sd.k].a : 0) * Math.PI / 180, pv = sd.pv;
      cx.translate(pv[0], pv[1]);
      cx.rotate(a);
      cx.translate(-pv[0], -pv[1]);
    }
    layer(k);
    cx.restore();
  }

  // Brows: "attentive" now and then turns a little thoughtful; neutral brows lift to "neutral2" on
  // stressed moments of speech (only a face that has neutral2 and allows it: M does not, 9 Dec)
  const AT = { next: 0, until: 0 }, BR = { until: 0, cool: 0, wasTalking: false, lastGl: -1 };
  function browFx(t, talking) {
    const base = BROWS[S.ex] || S.ex;
    let want = base;
    if (S.ex === "attentive") {
      if (!AT.next) AT.next = t + 3000 + Math.random() * 3000;
      if (t > AT.next) { AT.until = t + 800 + Math.random() * 700; AT.next = AT.until + 4000 + Math.random() * 4000; }
      if (t < AT.until) want = "thoughtful";
    } else {
      AT.next = 0;
      if (base === "neutral" && M.layers["Brows/neutral2"] && !M.no_neutral2_lift && t > BR.cool) {
        const phraseStart = talking && !BR.wasTalking, stress = talking && lvl > MOUTH.open * 1.15;
        const glance = GL.t0 >= 0 && GL.t0 !== BR.lastGl;
        if (glance) BR.lastGl = GL.t0;
        const p = phraseStart ? 0.6 : stress ? 0.5 : glance ? 0.3 : 0;
        if (p && Math.random() < p) { BR.until = t + 300 + Math.random() * 300; BR.cool = t + 1200 + Math.random() * 1800; }
      }
      if (t < BR.until && base === "neutral") want = "neutral2";
    }
    BR.wasTalking = talking;
    if (prev && prev.brows !== cur.brows && t - fadeT < FADE) return; // let a running fade finish
    if (want !== cur.brows) browTo(want);
  }

  function draw(t) {
    let k = prev ? Math.min(1, (t - fadeT) / FADE) : 1;
    k = k * k * (3 - 2 * k);
    if (k >= 1) prev = null;
    cx.clearRect(0, 0, cv.width, cv.height);
    const [pvx, pvy] = M.pivot;
    const headT = function () {
      cx.translate(0, -breathY * 0.25 - bobY * 0.3); // the head and neck rise only a little with the breath
      cx.translate(0, -bobY * 0.7 + P.pitch * 6);
      cx.translate(pvx, pvy);
      cx.rotate((tilt + P.roll) * Math.PI / 180);
      cx.translate(-pvx, -pvy);
    };
    if (M.strands) {
      cx.save();
      headT();
      if (M.wig) { curDepth = 0.3; layer("Hair/back_hidden"); layer("Hair/base_hidden"); }
      strand(M.hairBack.k, 0.3);
      cx.restore();
    }
    cx.save(); headT(); curDepth = 0.25; layer("Base/neck"); cx.restore();
    cx.save(); cx.translate(0, -breathY - bobY * 0.3); curDepth = 0; layer("Base/body"); cx.restore();
    cx.save();
    headT();
    curDepth = DEPTH.head;
    layer("Base/head");
    curDepth = DEPTH.feat;
    if (S.blink) layer("Eyes/" + (S.blink === 2 ? "closed" : "half"));
    else if (prev && prev.eyes !== cur.eyes) { drawEyes(prev.eyes, 1 - k); drawEyes(cur.eyes, k); }
    else drawEyes(cur.eyes, 1);
    if (prev && prev.brows !== cur.brows) { layer("Brows/" + prev.brows, 1 - k); layer("Brows/" + cur.brows, k); }
    else layer("Brows/" + cur.brows);
    const mk = (s) => (s === "closed" ? "Mouth/" + cur.mouth : "Mouth/" + s);
    let tk = talkPrev !== null && MOUTH.fade > 0 ? Math.min(1, (t - talkT) / MOUTH.fade) : 1;
    if (tk >= 1) talkPrev = null;
    if (talkPrev !== null && mk(talkPrev) !== mk(S.talk)) { layer(mk(talkPrev), 1 - tk); layer(mk(S.talk), tk); }
    else if (S.talk === "closed" && prev && prev.mouth !== cur.mouth) { layer("Mouth/" + prev.mouth, 1 - k); layer("Mouth/" + cur.mouth, k); }
    else layer(mk(S.talk));
    if (M.strands) {
      curDepth = DEPTH.hair;
      layer("Hair/base");
      for (const sd of M.strands) strand(sd.k, 0.45);
    }
    cx.restore();
  }

  // --- Every frame ---
  let nextBlink = performance.now() + 3000, blinkT = -1;
  let lvl = 0, held = "closed", holdUntil = 0, lastTalk = "closed", talkPrev = null, talkT = 0;
  let wasPlaying = false;

  function tick(t) {
    S.user = listening || t - typedAt < TYPING_MS;

    // The level of the voice: from the analyser, or the syllable rhythm without one
    const playing = voicePlaying();
    if (playing && !wasPlaying) simT0 = t;
    wasPlaying = playing;
    const live = playing && !!an;
    let raw = 0;
    if (live) {
      an.getFloatTimeDomainData(buf);
      let s = 0;
      for (const v of buf) s += v * v;
      raw = Math.sqrt(s / buf.length) * 2.5;
      spectrum();
    } else if (playing) {
      raw = simLevel(t);
    }
    lvl = raw > lvl ? raw : lvl * MOUTH.release + raw * (1 - MOUTH.release);

    // The mouth: closed (the expression's own mouth), small or open, then its shape from the sound
    const rank = { closed: 0, small: 1, open: 2 }[held];
    let want = lvl > MOUTH.open ? "open" : lvl > MOUTH.small ? "small" : "closed";
    if (rank === 2 && lvl > MOUTH.open - MOUTH.hysteresis) want = "open";
    else if (rank >= 1 && want === "closed" && lvl > MOUTH.small - MOUTH.hysteresis) want = "small";
    held = want;
    let fin = held;
    if (playing) {
      const sh = shape(t, live);
      if (sh === "fric" && lvl > MOUTH.small * 0.5) fin = "f";
      else if (held !== "closed") {
        if (sh === "front") fin = "ee";
        else if (sh === "back") fin = held === "open" ? "oh" : "oo";
      }
    }
    if (fin !== S.talk && t >= holdUntil) { S.talk = fin; holdUntil = t + MOUTH.hold; }
    if (S.talk !== lastTalk) { talkPrev = lastTalk; talkT = t; lastTalk = S.talk; }

    const talking = lvl > MOUTH.small * 0.5;
    talkEnv += ((talking ? 1 : 0) - talkEnv) * (talking ? 0.2 : 0.02);
    const amp = F.bob ? Math.min(1, lvl / MOUTH.open) : 0;
    bobY = bobY * 0.6 + amp * 4 * 0.4;
    tilt += ((F.bob && talking ? Math.sin(t / 650) * 0.5 : 0) - tilt) * 0.04;
    breathY = F.breath ? (Math.sin(t * 2 * Math.PI / 4200) * 0.5 + 0.5) * 7 * (1 - talkEnv * 0.6) : breathY * 0.9;
    nodTick(t);
    gazeTick(t);
    hairTick(t);
    browFx(t, talking);
    if (t > nextBlink) { blinkT = t; nextBlink = t + 3000 + Math.random() * 3000; }
    if (blinkT >= 0) {
      const d = t - blinkT;
      S.blink = d < 50 ? 1 : d < 120 ? 2 : d < 170 ? 1 : 0;
      if (d >= 170) blinkT = -1;
    } else {
      S.blink = 0;
    }
    draw(t);
    requestAnimationFrame(tick);
  }

  window.PersonaFace = {
    start: start,
    setExpression: function (name) { setExpression(name, false); },
    attachVoice: attachVoice,
    userTyped: userTyped,
    setListening: setListening,
    // For checks in a browser: what the face does now
    state: function () {
      const t = performance.now();
      return {
        loaded: !!M && running, avatar: S.av, expression: S.ex, brows: cur.brows, mouth: S.talk,
        nodding: S.user, nod: P.nod, onPointer: pointerKnown(t), eyesX: G.x, analyser: !!an,
      };
    },
  };
})();
