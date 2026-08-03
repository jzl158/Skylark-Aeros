#!/usr/bin/env python3
"""
Asset pipeline for Infinity Steak Run.

Every image a brand hands over goes through here, so each level is processed
the same way instead of by hand.

    pip install pillow numpy

    prep.py backdrop  in.png  [--out o.png] [--height 467] [--colors 96]
    prep.py logo      in.png  [--out o.png]
    prep.py sprite    in.png  [--out o.png] [--size 256]
    prep.py rig       in.png  [--outdir assets/rig] [--target-h 88]
    prep.py difficulty                        list the presets and what they cost
    prep.py level     --name PORSCHE --difficulty medium ...   scaffold a level

Two notes that matter, both learned the hard way:

* Keying is done in int32. Squaring a channel difference of 228 gives 51984,
  which overflows int16 and comes back NEGATIVE, so the comparison inverts and
  parts of the artwork silently read as background.

* There are two ways to remove a background and picking the wrong one wrecks
  the image:
    flood  - only background reachable from the border is removed. Use when the
             key colour also appears in the art (magenta-toned buildings in a
             skyline). Anything enclosed by artwork survives.
    global - every pixel near the key colour goes. Use when the art contains
             none of it (the character: flood left solid magenta stuck in the
             gaps between the pearls of her choker).
"""

import argparse, json, os, re, sys
from collections import deque

HERE = os.path.dirname(os.path.abspath(__file__))
GAME = os.path.join(HERE, "..", "index.html")

try:
    from PIL import Image
    import numpy as np
except ImportError:
    sys.exit("needs Pillow and numpy:  pip install pillow numpy")


# ---------------------------------------------------------------- keying

def key_colour(a):
    """Assume the top-left corner is background."""
    return a[2, 2].copy()


def _fill(mask, seeds):
    """Flood the mask from the given seeds. Our own BFS on purpose:
    ImageDraw.floodfill is flagged experimental and is a silent no-op in
    Pillow 12 — it returns without filling anything, including the seed."""
    h, w = mask.shape
    seen = np.zeros_like(mask)
    q = deque()
    for y, x in seeds:
        if mask[y, x] and not seen[y, x]:
            seen[y, x] = True
            q.append((y, x))
    while q:
        y, x = q.popleft()
        for ny, nx in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
            if 0 <= ny < h and 0 <= nx < w and mask[ny, nx] and not seen[ny, nx]:
                seen[ny, nx] = True
                q.append((ny, nx))
    return seen


def flood_background(near):
    """Background reachable from the border."""
    h, w = near.shape
    seeds = [(0, x) for x in range(w)] + [(h - 1, x) for x in range(w)] \
          + [(y, 0) for y in range(h)] + [(y, w - 1) for y in range(h)]
    return _fill(near, seeds)


def auto_threshold(d):
    """Put the cut in the empty band between the background peak and the art.

    Picking this by hand is how her skin got deleted: brown sits ~125 away
    from magenta and the hand-set threshold landed at 128, so her face keyed
    out as background. The gap is usually wide; find it and sit in the middle.
    """
    hist, edges = np.histogram(d, bins=96, range=(0, float(d.max()) + 1))
    frac = hist / d.size
    i = 0
    while i < len(frac) and frac[i] > 0.002:      # climb out of the background
        i += 1
    start = i
    while i < len(frac) and frac[i] <= 0.002:     # cross the empty band
        i += 1
    if i <= start:
        return None
    lo, hi = float(edges[start]), float(edges[i])
    return lo + 0.25 * (hi - lo), lo + 0.75 * (hi - lo)


def make_alpha(a, bg, mode, tol, soft):
    """Return (figure_mask, alpha 0..1)."""
    d = np.sqrt(((a - bg) ** 2).sum(axis=2))          # int32 in, float out
    if mode == "flood":
        sky = flood_background(d < tol)
        fig = ~sky
        return fig, fig.astype(float)
    auto = auto_threshold(d) if tol is None else None
    lo, hi = auto if auto else (tol - soft, tol + soft)   # soft ramp over the edge
    alpha = np.clip((d - lo) / max(hi - lo, 1), 0, 1)
    fig = d > hi
    return fig, alpha


def bleed(rgb, fig, rounds=6):
    """Push art colour outward under the cut.

    PIL resizes RGB and alpha independently, so leaving background colour
    behind transparent pixels smears a halo along every edge when downscaling.
    """
    rgb, filled = rgb.copy(), fig.copy()
    for _ in range(rounds):
        src = filled.copy()
        for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            shifted = np.roll(src, (dy, dx), axis=(0, 1))
            take = shifted & ~filled
            rgb[take] = np.roll(rgb, (dy, dx), axis=(0, 1))[take]
            filled |= take
    return rgb


def write(rgb, alpha, path, resize=None, colors=None, crop=True):
    out = Image.fromarray(np.dstack([rgb, (alpha * 255).astype(np.uint8)]), "RGBA")
    # Backdrops keep their frame: the config measures backdropH against the
    # whole image, and trimming the empty sky would shift where its base sits.
    if crop:
        out = out.crop(out.getbbox() or (0, 0, out.width, out.height))
    if resize:
        out = out.resize(resize, Image.LANCZOS)
    if colors:                                        # flat art quantises well;
        a8 = np.asarray(out)                          # keep alpha out of it so
        q = Image.fromarray(a8[:, :, :3]).quantize(   # soft edges survive
            colors=colors, method=Image.FASTOCTREE, dither=Image.NONE)
        out = Image.fromarray(
            np.dstack([np.asarray(q.convert("RGB")), a8[:, :, 3]]), "RGBA")
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    out.save(path, optimize=True)
    return out, os.path.getsize(path)


def load(path):
    im = Image.open(path)
    has_alpha = im.mode in ("RGBA", "LA") and np.asarray(im.convert("RGBA"))[:, :, 3].min() < 250
    return im.convert("RGB"), has_alpha, im.convert("RGBA")


# ---------------------------------------------------------------- roles

def do_backdrop(args):
    """A wide scrolling layer: skyline, treeline, hills."""
    im, has_alpha, rgba = load(args.input)
    a = np.asarray(im).astype(np.int32)
    bg = key_colour(a)
    fig, alpha = make_alpha(a, bg, "flood", args.tol or 45, 0)
    trapped = int(((np.sqrt(((a - bg) ** 2).sum(axis=2)) < (args.tol or 45)) & fig).sum())
    rgb = bleed(np.asarray(im).astype(np.uint8), fig)
    w = round(args.height * im.width / im.height)
    out, size = write(rgb, alpha, args.out, resize=(w, args.height),
                      colors=args.colors, crop=False)
    print(f"  key {tuple(int(v) for v in bg)}  flood fill")
    print(f"  key-coloured pixels kept inside the art: {trapped}")
    print(f"  -> {args.out}  {out.width}x{out.height}  {size/1024:.0f} KB")


def do_logo(args):
    """Trim padding. Key first only if it arrived on a solid background."""
    im, has_alpha, rgba = load(args.input)
    if has_alpha:
        out = rgba.crop(rgba.getbbox())
        os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
        out.save(args.out, optimize=True)
        print(f"  already transparent, trimmed only")
        print(f"  -> {args.out}  {out.width}x{out.height}  {os.path.getsize(args.out)/1024:.0f} KB")
        return
    a = np.asarray(im).astype(np.int32)
    fig, alpha = make_alpha(a, key_colour(a), "global", args.tol, args.soft)
    out, size = write(bleed(np.asarray(im).astype(np.uint8), fig), alpha, args.out)
    print(f"  keyed and trimmed  -> {args.out}  {out.width}x{out.height}  {size/1024:.0f} KB")


def do_sprite(args):
    """A small object: collectible, orbit mark, accessory."""
    im, has_alpha, rgba = load(args.input)
    if has_alpha:
        src = rgba.crop(rgba.getbbox())
        rgb = np.asarray(src)[:, :, :3]
        alpha = np.asarray(src)[:, :, 3] / 255.0
    else:
        a = np.asarray(im).astype(np.int32)
        fig, alpha = make_alpha(a, key_colour(a), "global", args.tol, args.soft)
        rgb = bleed(np.asarray(im).astype(np.uint8), fig)
    tmp = Image.fromarray(np.dstack([rgb, (alpha * 255).astype(np.uint8)]), "RGBA")
    box = tmp.getbbox()
    bw, bh = box[2] - box[0], box[3] - box[1]
    scale = args.size / max(bw, bh)
    out, size = write(rgb, alpha, args.out, resize=(max(1, round(bw * scale)),
                                                    max(1, round(bh * scale))))
    print(f"  -> {args.out}  {out.width}x{out.height}  {size/1024:.0f} KB")


def components(mask, floor=400):
    """Separate blobs, ordered left to right."""
    todo = mask.copy()
    out = []
    while todo.any():
        ys, xs = np.nonzero(todo)
        blob = _fill(todo, [(int(ys[0]), int(xs[0]))])
        todo &= ~blob
        if blob.sum() > floor:
            out.append(blob)
    return sorted(out, key=lambda b: np.nonzero(b)[1].mean())


def do_rig(args):
    """Slice the character into pieces with a joint at the top edge of each.

    Cut heights are in source pixels and are specific to how the figure sits in
    frame. Keep the character constant, or these need re-measuring.
    """
    im, has_alpha, rgba = load(args.input)
    if args.flip:                                  # make her face the way she runs
        im = im.transpose(Image.FLIP_LEFT_RIGHT)
        rgba = rgba.transpose(Image.FLIP_LEFT_RIGHT)
        args.neck_x = im.width - 1 - args.neck_x
        args.centre_x = im.width - 1 - args.centre_x
        if args.arm_cut_lo is not None and args.arm_cut_hi is not None:
            args.arm_cut_lo, args.arm_cut_hi = (im.width - 1 - args.arm_cut_hi,
                                                im.width - 1 - args.arm_cut_lo)
    w, h = im.size

    if has_alpha:                                  # already cut out — trust it
        arr = np.asarray(rgba)
        alpha = arr[:, :, 3] / 255.0
        fig = alpha > 0.5
        rgb = arr[:, :, :3].astype(np.uint8)
        print("  source already has alpha — using it instead of keying")
    else:
        a = np.asarray(im).astype(np.int32)
        fig, alpha = make_alpha(a, key_colour(a), "global", args.tol, args.soft)
        lo_hi = auto_threshold(np.sqrt(((a - key_colour(a)) ** 2).sum(axis=2)))
        if args.tol is None and lo_hi:
            print(f"  auto threshold {lo_hi[0]:.0f}-{lo_hi[1]:.0f} "
                  f"(art starts at {lo_hi[1]:.0f}+)")
        rgb = np.asarray(im).astype(np.uint8)
    rgb = bleed(rgb, fig, 5)
    rows = np.arange(h)[:, None]

    # --- arms -------------------------------------------------------------
    # An arm has to hinge at the shoulder, not the elbow. Below --shoulder the
    # arms are their own blobs, but above it they merge into the torso, so that
    # upper stretch is reclaimed with a vertical cut whose x is measured from
    # the gap at the separation row. Works either way round after --flip.
    below = components(fig & (rows >= args.shoulder))
    if len(below) < 3:
        sys.exit("expected torso + 2 arms at --shoulder; got %d blobs" % len(below))
    body = max(below, key=lambda b: b.sum())
    side = sorted([b for b in below if b is not body],
                  key=lambda b: np.nonzero(b)[1].mean())
    lo_arm, hi_arm = side[0], side[-1]

    idx = np.nonzero(fig[args.shoulder])[0]
    brk = np.nonzero(np.diff(idx) > 1)[0]
    starts = np.concatenate(([idx[0]], idx[brk + 1]))
    ends = np.concatenate((idx[brk], [idx[-1]]))
    lo_bot = (ends[0] + starts[1]) // 2                 # between far arm and torso
    hi_bot = (ends[-2] + starts[-1]) // 2               # between torso and near arm
    lo_top = args.arm_cut_lo if args.arm_cut_lo is not None else lo_bot
    hi_top = args.arm_cut_hi if args.arm_cut_hi is not None else hi_bot

    # Arms flare outward from the shoulder, so the split has to slant: a plumb
    # line measured at the wrist would leave most of the upper arm behind.
    cols = np.arange(w)[None, :]
    t = np.clip((rows - args.shoulder_top) /
                max(args.shoulder - args.shoulder_top, 1), 0, 1)
    band = (rows >= args.shoulder_top) & (rows < args.shoulder)
    arm_lo = lo_arm | (fig & band & (cols < lo_top + (lo_bot - lo_top) * t))
    arm_hi = hi_arm | (fig & band & (cols > hi_top + (hi_bot - hi_top) * t))
    arm = arm_lo if arm_lo.sum() >= arm_hi.sum() else arm_hi
    other = arm_hi if arm is arm_lo else arm_lo
    arm_mask = arm_lo | arm_hi

    # --- legs -------------------------------------------------------------
    # Two biggest blobs, not leftmost/rightmost: her hands hang past the hip
    # line and would otherwise be mistaken for legs.
    leg_cs = components(fig & (rows >= args.hip))
    if len(leg_cs) < 2:
        sys.exit("expected 2 legs at --hip; got %d blobs" % len(leg_cs))
    biggest = sorted(leg_cs, key=lambda b: -b.sum())[:2]
    lf, ln = sorted(biggest, key=lambda b: np.nonzero(b)[1].mean())

    # --hip is where the legs visually separate, which is the crotch — the hip
    # JOINT is higher. Extend each thigh up to --hip-top through the pelvis,
    # split down her centre line, so the leg swings from the joint. The pelvis
    # stays in the torso too, and the torso draws on top, hiding the overlap.
    hip_top = args.hip_top if args.hip_top is not None else args.hip
    if args.hip_r is None:
        args.hip_r = int(1.15 * (args.hip - hip_top)) or 1

    head  = fig & (rows < args.neck)
    # The pelvis lives in exactly one place: the torso. The thighs start at the
    # crotch and simply hinge about a point above themselves, at the hip joint.
    # Giving them a copy of the pelvis — however inset, however wedged — always
    # ended up as a second set of hips swinging out from under the torso.
    torso = fig & ~head & ~arm_mask & ~(lf & (rows >= args.hip)) \
                & ~(ln & (rows >= args.hip))

    # Hip caps. Cutting the thighs at the crotch leaves the art starting well
    # below the joint it pivots on, so the top of the leg slides out from under
    # the torso as she strides and the seam reads as the leg starting too low.
    # Each thigh reclaims the pelvis within --hip-r of its own joint, split
    # between the two by whichever joint is nearer. The torso keeps the pelvis
    # underneath as backing, so nothing can open a hole; bounding the cap by a
    # radius about the pivot is what stops it swinging out into the silhouette,
    # which is how every earlier attempt at this turned into a second set of
    # hips.
    hip_x = {}
    for nm, m in (("Far", lf), ("Near", ln)):
        hip_x[nm] = float(np.nonzero(m[args.hip])[0].mean())
    dist = lambda x: np.hypot(cols - x, rows - hip_top)
    d_f, d_n = dist(hip_x["Far"]), dist(hip_x["Near"])
    pelvis = fig & ~head & ~arm_mask & (rows >= hip_top) & (rows < args.hip)
    cap_f = pelvis & (d_f <= args.hip_r) & (d_f <= d_n)
    cap_n = pelvis & (d_n <= args.hip_r) & (d_n <  d_f)
    if (cap_f & arm_mask).any() or (cap_n & arm_mask).any():
        sys.exit("hip caps overlap an arm — lower --hip-r")

    pieces = {
        "head": head, "torso": torso, "arm": arm,
        "thighFar":  (lf & (rows <  args.knee)) | cap_f,
        "shinFar":    lf & (rows >= args.knee),
        "thighNear": (ln & (rows <  args.knee)) | cap_n,
        "shinNear":   ln & (rows >= args.knee),
    }

    meta = {}
    for name, m in pieces.items():
        ys, xs = np.nonzero(m)
        x0, x1, y0, y1 = int(xs.min()), int(xs.max()) + 1, int(ys.min()), int(ys.max()) + 1
        sub_rgb = rgb[y0:y1, x0:x1]
        sub_a = np.where(m, alpha, 0)[y0:y1, x0:x1]
        path = os.path.join(args.outdir, f"{name}.png")
        os.makedirs(args.outdir, exist_ok=True)
        piece_img = Image.fromarray(
            np.dstack([sub_rgb, (sub_a * 255).astype(np.uint8)]), "RGBA")
        top = np.nonzero(m[y0])[0]
        px = int(top.mean()) if len(top) else (x0 + x1) // 2
        py = y0
        if name.startswith("thigh"):
            # The joint, not the top row of the art. With a hip cap the piece
            # now starts at the joint's row, but its widest point there is the
            # pelvis, not the leg — measuring px off it would drag the pivot
            # sideways off the hip.
            py = hip_top
            px = int(round(hip_x[name[5:]]))
        if name == "head" and args.flip_head:
            piece_img = piece_img.transpose(Image.FLIP_LEFT_RIGHT)
            px = 2 * x0 + (x1 - x0) - px           # pivot mirrors within the piece
        piece_img.save(path, optimize=True)
        meta[name] = {"x": x0, "y": y0, "w": x1 - x0, "h": y1 - y0,
                      "px": px, "py": py}
        print(f"  {name:10s} {x1-x0:4d}x{y1-y0:4d}  {os.path.getsize(path)/1024:5.1f} KB")

    meta["head"]["px"], meta["head"]["py"] = args.neck_x, args.neck   # hinge at the neck
    ys = np.nonzero(fig)[0]
    top_y, feet_y = int(ys.min()), int(ys.max())
    # where the mirrored copy of the arm hangs on the other side
    an_ys, an_xs = np.nonzero(other)
    an_top = an_xs[an_ys == an_ys.min()]
    meta["_"] = {"srcW": w, "srcH": h, "topY": top_y, "feetY": feet_y,
                 "armNearX": int(an_top.mean()),
                 "centreX": args.centre_x, "targetH": args.target_h,
                 "k": round(args.target_h / (feet_y - top_y), 6)}
    with open(os.path.join(args.outdir, "rig.json"), "w") as f:
        json.dump(meta, f, indent=1)
    print(f"  -> {args.outdir}/rig.json   scale {meta['_']['k']}  "
          f"(figure spans y {top_y}-{feet_y})")


# ---------------------------------------------------------------- cli

# ---------------------------------------------------------------- presets
# Read out of index.html rather than duplicated here. A brand set up against a
# stale copy of this table would be tuned to a difficulty the game no longer
# has, and nothing would report the mismatch.
def read_presets():
    src = open(GAME, encoding="utf-8").read()
    at = src.find("const DIFFICULTY = {")
    if at < 0:
        sys.exit("no `const DIFFICULTY = {` in index.html — has it been renamed?")
    i, depth, end = src.index("{", at), 0, -1
    for j in range(i, len(src)):
        if src[j] == "{":
            depth += 1
        elif src[j] == "}":
            depth -= 1
            if depth == 0:
                end = j + 1
                break
    if end < 0:
        sys.exit("unbalanced braces in DIFFICULTY")
    body = re.sub(r"//[^\n]*", "", src[i:end])          # comments
    body = re.sub(r"([{,]\s*)([A-Za-z_]\w*)\s*:", r'\1"\2":', body)   # bare keys
    body = body.replace("'", '"')
    body = re.sub(r",(\s*[}\]])", r"\1", body)          # trailing commas
    try:
        return json.loads(body)
    except json.JSONDecodeError as e:
        sys.exit(f"could not parse DIFFICULTY out of index.html: {e}")


def measured():
    """Duck windows, measured by tools/difficulty.js. Estimating them here too
    would give two different answers to the same question."""
    import subprocess
    try:
        out = subprocess.run(["node", os.path.join(HERE, "difficulty.js"), "--windows"],
                             capture_output=True, text=True, timeout=60)
        if out.returncode == 0:
            return json.loads(out.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return None


def do_difficulty(args):
    pres, m = read_presets(), measured()
    print("\npreset       target     top speed  air share  duck window   feel")
    for name, d in pres.items():
        win = m[name]["duckMs"] if m else None
        feel = ("reactable" if win >= 300 else "memorise the rhythm") if win else ""
        wtxt = f"{win:>9.0f}ms" if win else "        —"
        print(f"  {name:<11}{d['target']:>9}{d['speedMax']:>10.1f}"
              f"{d['airShare']:>10.0%}{wtxt}   {feel}")
    if not m:
        print("\n  (duck windows need node — run: node tools/difficulty.js)")
    print("\nfull bench, including survival by skill:  node tools/difficulty.js\n")


# What the game actually branches on. Validated here so a typo is caught while
# scaffolding rather than silently falling through to a default mid-level.
CHOICES = {
    "collectible": ("car", "heart", "token"),
    "orbit":       ("checker", "heart", "dot"),
    "obstacles":   ("boxes", "circuit"),
    "trackside":   ("hoardings", "trees"),
    "ground":      ("tarmac", "road"),
}


def do_level(args):
    pres = read_presets()
    if args.difficulty not in pres:
        sys.exit(f"unknown difficulty {args.difficulty!r}; "
                 f"pick one of: {', '.join(pres)}")
    for field, allowed in CHOICES.items():
        val = getattr(args, field)
        if val not in allowed:
            sys.exit(f"unknown {field} {val!r}; pick one of: {', '.join(allowed)}")
    slug = args.name.lower().replace(" ", "-")
    block = f'''  const BRAND = {{
    name:        {args.name!r},
    difficulty:  {args.difficulty!r},      // {pres[args.difficulty]["target"]} for an average player
    colors: {{
      primary:   {args.primary!r},
      secondary: {args.secondary!r},
      light:     '#ffffff',
    }},
    collectible: {args.collectible!r},
    orbit:       {args.orbit!r},
    obstacles:   {args.obstacles!r},
    logo:        'assets/{slug}-logo.png',
    scenery: {{
      backdrop:     'assets/{slug}-backdrop.png',
      backdropH:    152,
      backdropBase: 330,
      stand:        false,
      hills:        false,
      water:        {str(args.water).lower()},
      waterTop:     326,
      shoreH:       11,
      waterBottom:  390,
      trackside:    {args.trackside!r},
      ground:       {args.ground!r},
    }},
    copy: {{
      title:  {args.name + " — Run the Grid"!r},
      intro:  'TODO',
      over:   'TODO',
      overSub:'TODO',
    }},
  }};'''
    print("\n--- paste over the BRAND block in index.html "
          "---------------------------\n")
    print(block)
    print("\n--- then run, with the art this brand supplied "
          "--------------------------\n")
    print(f"  python3 tools/prep.py backdrop <their-skyline.png> "
          f"--out assets/{slug}-backdrop.png")
    print(f"  python3 tools/prep.py logo     <their-logo.png>    "
          f"--out assets/{slug}-logo.png")
    print("  # the character rig is shared across levels — only recut it if "
          "the figure changes\n")
    if args.out:
        os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
        open(args.out, "w", encoding="utf-8").write(block + "\n")
        print(f"  written to {args.out}\n")


def main():
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="role", required=True)

    def common(sp, default_out):
        sp.add_argument("input")
        sp.add_argument("--out", default=default_out)
        sp.add_argument("--tol", type=int, default=None,
                        help="override the automatic threshold")
        sp.add_argument("--soft", type=int, default=38)

    b = sub.add_parser("backdrop"); common(b, "assets/backdrop.png")
    b.add_argument("--height", type=int, default=467)
    b.add_argument("--colors", type=int, default=96)
    b.set_defaults(fn=do_backdrop)

    l = sub.add_parser("logo"); common(l, "assets/logo.png"); l.set_defaults(fn=do_logo)

    s = sub.add_parser("sprite"); common(s, "assets/sprite.png")
    s.add_argument("--size", type=int, default=256)
    s.set_defaults(fn=do_sprite)

    r = sub.add_parser("rig")
    r.add_argument("input")
    r.add_argument("--outdir", default="assets/rig")
    r.add_argument("--tol", type=int, default=None)
    r.add_argument("--soft", type=int, default=38)
    r.add_argument("--neck", type=int, default=455)
    r.add_argument("--neck-x", type=int, default=441)
    r.add_argument("--shoulder", type=int, default=610)
    r.add_argument("--arm-cut-lo", type=int, default=None,
                   help="x of the far arm/torso split at --shoulder-top")
    r.add_argument("--arm-cut-hi", type=int, default=None,
                   help="x of the torso/near arm split at --shoulder-top")
    r.add_argument("--shoulder-top", type=int, default=425,
                   help="top of the arm piece — this becomes the shoulder pivot")
    r.add_argument("--hip", type=int, default=870)
    r.add_argument("--hip-top", type=int, default=None,
                   help="hip joint row; thighs extend up to here through the pelvis")
    r.add_argument("--hip-r", type=int, default=None,
                   help="hip cap radius; defaults to 1.15x the hip-to-crotch gap")
    r.add_argument("--knee", type=int, default=1150)
    r.add_argument("--centre-x", type=int, default=440)
    r.add_argument("--flip", action="store_true",
                   help="mirror the source so the body faces right")
    r.add_argument("--flip-head", action="store_true",
                   help="with --flip, mirror the head back so she looks forward")
    r.add_argument("--heal-gap", type=int, default=40,
                   help="max notch width to close in the torso")
    r.add_argument("--target-h", type=float, default=88)
    r.set_defaults(fn=do_rig)

    sub.add_parser("difficulty",
                   help="list the difficulty presets"). \
        set_defaults(fn=do_difficulty)

    lv = sub.add_parser("level", help="scaffold a brand's config block")
    lv.add_argument("--name", required=True, help="brand name, as shown in game")
    lv.add_argument("--difficulty", required=True,
                    help="easy | medium | hard | impossible")
    lv.add_argument("--primary", default="#ff2800")
    lv.add_argument("--secondary", default="#ffdd00")
    lv.add_argument("--collectible", default="car",
                    help="car | heart | token  (token is a disc carrying the "
                         "brand's initial — works for any brand)")
    lv.add_argument("--orbit", default="checker",
                    help="checker | heart | dot  — what circles her while shielded")
    lv.add_argument("--obstacles", default="circuit", help="boxes | circuit")
    lv.add_argument("--trackside", default="hoardings", help="hoardings | trees")
    lv.add_argument("--ground", default="tarmac",
                    help="tarmac (kerb) | road (green verge)")
    lv.add_argument("--water", action="store_true", default=True)
    lv.add_argument("--no-water", dest="water", action="store_false")
    lv.add_argument("--out", default=None, help="also write the block to a file")
    lv.set_defaults(fn=do_level)

    args = p.parse_args()
    if getattr(args, "input", None):
        print(f"{args.role}: {args.input}")
    args.fn(args)


if __name__ == "__main__":
    main()
