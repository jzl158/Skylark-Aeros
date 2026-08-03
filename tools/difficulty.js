#!/usr/bin/env node
//
// Difficulty bench for Infinity Steak Run.
//
//     node tools/difficulty.js            # all presets
//     node tools/difficulty.js medium     # just one
//     node tools/difficulty.js --runs 500 # more samples
//
// Reruns the real game loop headlessly with bots that can only act on an
// obstacle a fixed number of frames after it becomes visible. That delay is
// the whole model: deciding jump-or-duck is a CHOICE reaction, which runs
// 350-450ms in untrained adults, so the 400ms row is the one to tune against.
//
// The presets are read out of index.html rather than copied here. A bench that
// drifts from the game it is measuring is worse than no bench.

const fs = require('fs');
const path = require('path');

const GAME = path.join(__dirname, '..', 'index.html');

// ---- pull the presets out of index.html --------------------------------
// Brace-matched rather than regexed, so a nested object can't truncate it.
function readPresets() {
  const src = fs.readFileSync(GAME, 'utf8');
  const at = src.indexOf('const DIFFICULTY = {');
  if (at < 0) throw new Error('no `const DIFFICULTY = {` in index.html');
  let i = src.indexOf('{', at), depth = 0, end = -1;
  for (let j = i; j < src.length; j++) {
    if (src[j] === '{') depth++;
    else if (src[j] === '}' && --depth === 0) { end = j + 1; break; }
  }
  if (end < 0) throw new Error('unbalanced braces in DIFFICULTY');
  const obj = new Function('return ' + src.slice(i, end))();
  if (!Object.keys(obj).length) throw new Error('DIFFICULTY parsed empty');
  return obj;
}

// ---- constants that are not part of a preset --------------------------
const VW = 288, GIRL_X = 62, HALF_W = 12, GROUND = 412;
const STAND_H = 80, DUCK_H = 64;
const JV = 12.6, G = 0.62, DUCK_IN = 0.055, DUCK_OUT = 0.10;
const BLAST_AT = 6, BLAST_GRACE = 2.5, BLAST_TIME = 0.85, BLAST_MAX = 380;
const BLAST_OY = GROUND - 52;
const CAP = 600;                       // give up calling it a death after 10 min

// deterministic per-seed, so a tuning change is the only thing that moves
function rng(seed) {
  let x = seed | 0 || 1;
  return () => { x ^= x << 13; x ^= x >>> 17; x ^= x << 5; return (x >>> 0) / 4294967296; };
}

// Reaction time is not a constant. Within one person it scatters about 18%
// shot to shot, and a fixed delay turns the bot into a step function — it
// either beats a window every single time or never does, so survival snaps
// between 'forever' and 'a minute' with nothing in between and no preset can
// be tuned to land in the middle. Drawing a fresh latency per obstacle is both
// more truthful and what makes intermediate targets reachable.
const JITTER = 0.18;
function gauss(rnd) {
  return Math.sqrt(-2 * Math.log(1 - rnd())) * Math.cos(2 * Math.PI * rnd());
}

function play(D, latencyMs, collects, seed) {
  const rnd = rng(seed);
  const latF = Math.round(latencyMs / 1000 * 60);
  let y = GROUND, vy = 0, air = false, duckT = 0;
  let dist = 0, speed = D.speedMin, shield = 0, score = 0;
  let nextObs = 430, nextSteak = 520;
  let armed = false, blastT = 0, blastR = 0, blastReady = 0;
  const obs = [], steaks = [];
  const gL = GIRL_X - HALF_W, gR = GIRL_X + HALF_W;

  for (let f = 0; f < 60 * CAP; f++) {
    speed = Math.min(D.speedMax, D.speedMin + dist * D.ramp);
    dist += speed;
    if (shield > 0) shield = Math.max(0, shield - 1 / 60);

    if (armed && shield > 0 && shield <= BLAST_AT) { armed = false; blastReady = BLAST_GRACE; }
    if (blastReady > 0 && (blastReady -= 1 / 60) <= 0) {
      blastReady = 0; blastT = BLAST_TIME; blastR = 0;
      nextObs = Math.max(nextObs, 260);
    }
    if (blastT > 0) {
      blastT -= 1 / 60;
      const p = 1 - blastT / BLAST_TIME;
      blastR = BLAST_MAX * (1 - Math.pow(1 - p, 2.2));
      if (blastT <= 0) blastR = 0;
    }

    if ((nextObs -= speed) <= 0) {
      if (rnd() < D.airShare) {
        const n = 1 + (rnd() < D.airDouble ? 1 : 0);
        obs.push({ t: 'a', x: VW + 30, w: 24 + (n - 1) * 20, y: GROUND - 94, h: 22,
                   vx: speed * D.airClose, seen: -1 });
      } else {
        obs.push({ t: 'g', x: VW + 20, w: (rnd() < D.wide ? 2 : 1) * 23,
                   h: (rnd() < D.tall ? 2 : 1) * 23, vx: 0, seen: -1 });
      }
      nextObs = D.gap + rnd() * D.gapVar + speed * D.gapSpeed;
    }
    if ((nextSteak -= speed) <= 0) {
      steaks.push({ x: VW + 20, y: GROUND - (86 + rnd() * 34) });
      nextSteak = D.steak + rnd() * D.steakVar;
    }

    // --- the bot ---------------------------------------------------
    // It may not touch an obstacle until latF frames after that obstacle
    // first appeared on screen. No lookahead, no pattern learning — this is
    // the floor a first-time player performs at, not the ceiling.
    for (const o of obs) {
      if (o.seen < 0 && o.x < VW) {
        o.seen = f;
        o.lat = Math.max(0, Math.round(latF * (1 + JITTER * gauss(rnd))));
      }
    }
    let jump = false, duck = false;
    for (const o of obs) {
      if (o.x + o.w < gL) continue;
      if (o.seen < 0 || f - o.seen < o.lat) break;
      const ttc = (o.x - gR) / (speed + o.vx);
      if (o.t === 'g') { if (ttc > 0 && ttc <= 22 && !air) jump = true; }
      else if (ttc <= 20) duck = true;
      break;
    }
    if (collects && !jump && !duck && !air) {
      for (const s of steaks) {
        const ttc = (s.x - GIRL_X) / speed;
        if (ttc > 0 && ttc < 14 && s.y < GROUND - 100) { jump = true; break; }
      }
    }

    if (jump && !air) { vy = -JV; air = true; }
    duckT = Math.max(0, Math.min(1, duckT + (duck && !air ? 1 / 60 / DUCK_IN : -1 / 60 / DUCK_OUT)));
    vy += G; y += vy;
    if (y >= GROUND) { y = GROUND; vy = 0; air = false; }

    const gh = STAND_H + (DUCK_H - STAND_H) * duckT, gTop = y - gh;

    for (let i = obs.length - 1; i >= 0; i--) {
      const o = obs[i];
      o.x -= speed + o.vx;
      if (o.x + o.w < -40) { obs.splice(i, 1); continue; }
      const oTop = o.t === 'g' ? GROUND - o.h : o.y;
      const oBot = o.t === 'g' ? GROUND : o.y + o.h;
      if (blastT > 0 &&
          Math.hypot(o.x + o.w / 2 - GIRL_X, (oTop + oBot) / 2 - BLAST_OY) < blastR) {
        obs.splice(i, 1); score += 25; continue;
      }
      if (o.dead) continue;
      if (gR > o.x && gL < o.x + o.w && y > oTop && gTop < oBot) {
        if (shield > 0) { o.dead = true; score += 25; shield = Math.max(0, shield - D.penalty); }
        else return { t: f / 60, score: Math.floor(score) };
      }
    }
    for (let i = steaks.length - 1; i >= 0; i--) {
      const s = steaks[i];
      s.x -= speed;
      if (s.x < -30) { steaks.splice(i, 1); continue; }
      if (gR > s.x - 13 && gL < s.x + 13 && y > s.y - 13 && gTop < s.y + 13) {
        steaks.splice(i, 1); shield = D.shield; armed = true; score += 50;
      }
    }
    score += speed * 0.05;
  }
  return { t: CAP, score: Math.floor(score), capped: true };
}

// ---- the duck window --------------------------------------------------
// How long a player actually has to see a thrown stack and get down, at the
// preset's top speed. Measured by replaying the duck against it rather than
// derived, so it stays honest if the fold timing changes. Below ~300ms no
// ordinary player can react — a preset under that is memorisation, not skill.
function duckWindow(D) {
  const speed = D.speedMax, vx = speed * D.airClose;
  const o0 = { x: VW + 30, w: 24 + 20, y: GROUND - 94, h: 22 };
  const clears = (start) => {
    let y = GROUND, duckT = 0, x = o0.x;
    for (let f = 0; f < 300; f++) {
      const d = f >= start;
      duckT = Math.max(0, Math.min(1, duckT + (d ? 1 / 60 / DUCK_IN : -1 / 60 / DUCK_OUT)));
      x -= speed + vx;
      const gh = STAND_H + (DUCK_H - STAND_H) * duckT, gTop = y - gh;
      if (x < GIRL_X + HALF_W && x + o0.w > GIRL_X - HALF_W &&
          o0.y < y && o0.y + o0.h > gTop) return false;
      if (x + o0.w < GIRL_X - HALF_W) return true;
    }
    return true;
  };
  let n = 0, firstVisible = Math.ceil(30 / (speed + vx));
  for (let f = firstVisible; f < 200; f++) if (clears(f)) n++;
  return n / 60 * 1000;
}

// ---- bench ------------------------------------------------------------
const TIERS = [['perfect', 0], ['expert', 200], ['good', 300], ['average', 400], ['casual', 550]];
const med = (a) => a.slice().sort((x, z) => x - z)[a.length >> 1];

function bench(name, D, runs) {
  const row = TIERS.map(([, lat]) => {
    const ts = [];
    for (let i = 0; i < runs; i++) ts.push(play(D, lat, true, 1000 + i * 7919).t);
    return { m: med(ts), past: ts.filter((t) => t >= 60).length / runs * 100 };
  });
  const cells = row.map((r) => `${r.m.toFixed(0).padStart(4)}s ${r.past.toFixed(0).padStart(3)}%`);
  const avg = row[3].m;
  const [lo, hi] = (D.target || '0-0s').replace('s', '').split('-').map(Number);
  const verdict = avg >= lo && avg <= hi ? 'on target' : avg < lo ? 'TOO HARD' : 'TOO EASY';
  const dw = duckWindow(D);
  const react = dw >= 300 ? '' : '  <- below reaction time';
  console.log(`${name.padEnd(11)}${cells.join('  ')}   want ${(D.target || '?').padStart(8)}  ` +
              `${verdict.padEnd(9)} duck ${dw.toFixed(0).padStart(3)}ms${react}`);
}

// Importable as well as runnable, so a sweep can drive the same model the
// bench reports on instead of a copy of it.
module.exports = { readPresets, play, duckWindow, TIERS, med };
if (require.main !== module) return;

const args = process.argv.slice(2);

// Machine-readable, for tools/prep.py. The duck window is measured here and
// nowhere else, so the number a brand is set up against is the same number
// the bench reports.
if (args.includes('--windows')) {
  const out = {};
  for (const [name, D] of Object.entries(readPresets())) {
    out[name] = { target: D.target, duckMs: Math.round(duckWindow(D)),
                  speedMax: D.speedMax, airShare: D.airShare };
  }
  console.log(JSON.stringify(out));
  return;
}
const runsAt = args.indexOf('--runs');
const runs = runsAt >= 0 ? +args[runsAt + 1] : 300;
const only = args.filter((a) => !a.startsWith('--') && !/^\d+$/.test(a));

const presets = readPresets();
console.log(`\n${runs} runs per cell — median survival and % of runs past 60s\n`);
console.log(`${''.padEnd(11)}${TIERS.map(([n, l]) => `${n}/${l}`.padEnd(12)).join('')}`);
for (const [name, D] of Object.entries(presets)) {
  if (only.length && !only.includes(name)) continue;
  bench(name, D, runs);
}
console.log('\nthe `average` column (400ms) is the one the targets are set against\n');
