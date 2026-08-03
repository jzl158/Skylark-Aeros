# Skylark Aeros

A brand-customisable endless runner. One character, one engine, and a config
block per level — a brand supplies art and a few hex codes, and the level is
built from those without touching the game loop.

The build in this repo is a Ferrari F1 sample level, used to exercise the
pipeline end to end.

```bash
python3 -m http.server 8787
open http://localhost:8787
```

Space / ↑ jumps, ↓ ducks, `X` fires the surge. On a phone: tap to jump, hold
**DUCK**, and the rocket button fires the surge when it lights up.

---

## How a level is defined

Everything level-specific lives in one `BRAND` block near the top of
`index.html`. Nothing below it knows which brand is loaded.

```js
const BRAND = {
  name:        'FERRARI',
  difficulty:  'hard',            // easy | medium | hard | impossible
  colors:      { primary, secondary, light },
  collectible: 'car',             // car | heart | token
  orbit:       'checker',         // checker | heart | dot
  obstacles:   'circuit',         // 'boxes' | 'circuit'
  logo:        'assets/…-logo.png',
  scenery:     { backdrop, water,
                 trackside: 'hoardings' | 'trees',
                 ground:    'tarmac'    | 'road', … },
  copy:        { title, intro, over, overSub, power },
};
```

Scaffold one rather than writing it by hand:

```bash
python3 tools/prep.py level --name PORSCHE --difficulty medium \
  --primary '#d5001c' --secondary '#ffffff'
```

That prints a complete block plus the asset commands with the right output
paths, and refuses an unknown difficulty rather than silently falling back.

## Difficulty

Four presets, each a set of 15 levers (pace, spacing, the air/ground obstacle
mix, and the shield economy). They are tuned against a bench, not by feel:

| preset | median survival | duck window | feel |
|---|---|---|---|
| easy | ~115s | 417ms | reactable |
| medium | ~52s | 333ms | reactable |
| hard | ~30s | 233ms | memorise the rhythm |
| impossible | ~13s | 217ms | memorise the rhythm |

Median survival is for a bot on a 400ms reaction delay — roughly an untrained
adult making a jump-or-duck choice. The duck window is how long a player
actually has to see a thrown obstacle and get under it; below about 300ms no
ordinary player can react, only anticipate.

```bash
node tools/difficulty.js              # all presets
node tools/difficulty.js medium       # one
node tools/difficulty.js --runs 500   # tighter medians
```

The bench reads the presets out of `index.html` rather than keeping its own
copy, so it cannot drift from the game it is measuring.

## Assets

`tools/prep.py` is the whole pipeline — every image a brand supplies goes
through it, so each level is processed the same way instead of by hand.

```bash
python3 tools/prep.py backdrop their-skyline.png --out assets/x-backdrop.png
python3 tools/prep.py logo     their-logo.png    --out assets/x-logo.png
python3 tools/prep.py rig      character.png     --outdir assets/rig
python3 tools/prep.py difficulty                 # list the presets
```

Needs `pillow` and `numpy`.

### The character rig

The figure is a cut-out skeleton: seven pieces with hierarchical joints, cut
from `assets/newcharacter2.png` by `prep.py rig` and described by
`assets/rig/rig.json`. That script is the only place the geometry exists.

Inspect the rig live — joint positions, limb directions, the walk cycle frame
by frame:

```
/?rig=1
```

`space` play/pause · `←/→` scrub the stride · `J` airborne · `K` duck ·
`S` slow-mo · `B` bones only · `M` hide the joint dots.

## Notes

* The canvas is authored in a fixed 288×480 space and letterboxed into
  whatever room the frame has, so it plays identically on any screen.
* Night and day are one number. Every procedural colour is
  `mixHex(night, day, h)`, so the whole palette flips for free when the shield
  comes up. Image layers get a pre-built dimmed copy and cross-fade on the same
  value.
* `vercel.json` sets `cleanUrls`, so the game serves at `/game`.
