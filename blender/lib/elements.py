"""Element registry: each shot element type ("title", "cards", ...) is one builder function.

Add a new element type by writing a function and decorating it with @element("name");
nothing else in the pipeline changes (plus a matching pydantic model in studio/models.py).

Builders place content under a block root whose origin is the block's TOP centre, return the
block height, and return reveal "units" in the order they should appear.
"""

from dataclasses import dataclass, field

import bpy

from lib import style as st
from lib.geo import Builder

STAGE_W = 6.2
MAX_W = 6.0


@dataclass
class Unit:
    mover: bpy.types.Object
    faders: list
    kind: str = ""  # optional per-unit enter animation override


@dataclass
class Block:
    root: bpy.types.Object
    height: float
    units: list[Unit] = field(default_factory=list)
    letter_mode: bool = False


@dataclass
class Ctx:
    b: Builder
    pal: st.Palette
    font: object
    font_bold: object
    alone: bool
    image_max_h: float


BUILDERS = {}


def element(name: str):
    def register(fn):
        BUILDERS[name] = fn
        return fn

    return register


def build(ctx: Ctx, el: dict, parent) -> Block:
    fn = BUILDERS.get(el["type"])
    if fn is None:
        raise ValueError(f"Unknown element type {el['type']!r}")
    root = ctx.b.empty(f"{el['type']}_root", parent=parent)
    return fn(ctx, el, root)


def _single(obj) -> Unit:
    return Unit(obj, [obj])


def _fit_size(ctx: Ctx, text: str, font, size: float, min_size: float) -> tuple[float, bool]:
    w = ctx.b.text_width(text, font, size)
    if w <= MAX_W:
        return size, True
    fitted = size * MAX_W / w
    return (fitted, True) if fitted >= min_size else (min_size, False)


def _pieces(ctx: Ctx, text: str, font, size: float, mat, z: float, root, by: str) -> list[Unit]:
    """Split a single line into letter or word objects, positioned by measuring prefixes."""
    b = ctx.b
    total = b.text_width(text, font, size)
    bar = b.text_width("|", font, size)
    tokens: list[tuple[int, str]] = []
    if by == "letters":
        tokens = [(i, ch) for i, ch in enumerate(text) if not ch.isspace()]
    else:
        i = 0
        for word in text.split(" "):
            if word:
                tokens.append((i, word))
            i += len(word) + 1
    units = []
    for start, piece in tokens:
        left = 0.0 if start == 0 else b.text_width(text[:start] + "|", font, size) - bar
        obj = b.text(piece, font, size, mat, align="LEFT", loc=(left - total / 2, 0, z), parent=root,
                     name=f"piece_{start}")
        units.append(_single(obj))
    return units


def _wrapped(ctx: Ctx, text: str, font, size: float, mat, width: float, x: float, top: float, root,
             align: str = "LEFT") -> tuple[bpy.types.Object, float]:
    """Wrapped paragraph whose first line's cap height starts at `top`. Returns (obj, height)."""
    # A text box starts at the object origin, so a centred box must start half a width to the left.
    box_x = x - width / 2 if align == "CENTER" else x
    obj = ctx.b.text(text, font, size, mat, align=align, width=width,
                     loc=(box_x, 0, top - size * 0.75), parent=root)
    _, h = ctx.b.measure(obj)
    return obj, max(h, size)


@element("title")
def title(ctx: Ctx, el: dict, root) -> Block:
    pal, b = ctx.pal, ctx.b
    base = 0.62 if ctx.alone else 0.42
    size, single = _fit_size(ctx, el["text"], ctx.font_bold, base, 0.3)
    mat = st.emission(pal.text, 1.0)
    units: list[Unit] = []
    letter_mode = el.get("anim") in ("build_letters", "build_words") and single
    if letter_mode:
        by = "letters" if el["anim"] == "build_letters" and len(el["text"]) <= 48 else "words"
        units = _pieces(ctx, el["text"], ctx.font_bold, size, mat, -size * 0.55, root, by)
        h = size * 1.1
    elif single:
        obj = b.text(el["text"], ctx.font_bold, size, mat, loc=(0, 0, -size * 0.55), parent=root)
        units.append(_single(obj))
        h = size * 1.1
    else:
        obj, h = _wrapped(ctx, el["text"], ctx.font_bold, size, mat, MAX_W, 0, 0, root, "CENTER")
        units.append(_single(obj))

    y = -h - 0.16
    bar_w = 0.9 if not ctx.alone else 1.3
    bar = b.box("accent_bar", (bar_w, 0.02, 0.035), st.emission(pal.accent, 6.0), loc=(0, 0, y),
                parent=root)
    units.append(Unit(bar, [bar], "scale_in"))
    h = -y + 0.05
    if el.get("subtitle"):
        sub, sh = _wrapped(ctx, el["subtitle"], ctx.font, 0.2, st.emission(pal.muted), 5.8, 0, -h - 0.12,
                           root, "CENTER")
        units.append(_single(sub))
        h += 0.12 + sh
    return Block(root, h, units, letter_mode)


@element("bullets")
def bullets(ctx: Ctx, el: dict, root) -> Block:
    pal, b = ctx.pal, ctx.b
    size, x0, width = 0.2, -2.55, 5.4
    top, units = 0.0, []
    for i, item in enumerate(el["items"]):
        txt, h = _wrapped(ctx, item, ctx.font, size, st.emission(pal.text), width, x0, top, root)
        # Parented to the upright text, so local +Y is up and +Z points at the camera.
        dot = b.sphere(f"dot_{i}", 0.045, st.emission(pal.accent, 5.0),
                       loc=(-0.25, size * 0.33, 0.02), parent=txt)
        units.append(Unit(txt, [txt, dot]))
        top -= h + 0.22
    return Block(root, -top - 0.22, units)


@element("cards")
def cards(ctx: Ctx, el: dict, root) -> Block:
    pal, b = ctx.pal, ctx.b
    items = el["cards"]
    n = len(items)
    depth = el.get("layout") == "depth"
    gap, pad = 0.26, 0.22
    w = (STAGE_W - gap * (n - 1)) / n
    tsize = 0.21 if n <= 2 else (0.19 if n == 3 else 0.165)
    bsize = tsize * 0.8
    inner = w - 2 * pad

    # Pass 1: make the text and measure it, so every card fits the tallest content.
    contents = []
    for card in items:
        title, th = _wrapped(ctx, card["title"], ctx.font_bold, tsize, st.emission(pal.text), inner,
                             0, 0, root)
        body, bh = (None, 0.0)
        if card.get("body"):
            body, bh = _wrapped(ctx, card["body"], ctx.font, bsize, st.emission(pal.muted), inner, 0,
                                0, root)
        contents.append((title, th, body, bh))
    h = max(pad + 0.16 + th + (0.12 + bh if body else 0) + pad for _, th, body, bh in contents)
    h = max(h, 0.9)

    # Pass 2: panels + placement.
    units = []
    for i, (title, th, body, _) in enumerate(contents):
        x = -STAGE_W / 2 + w / 2 + i * (w + gap)
        y = i * 1.3 if depth else 0.0
        anchor = b.empty(f"card_{i}", loc=(x, y, -h / 2), parent=root)
        panel = b.box(f"panel_{i}", (w, 0.08, h), st.surface(pal.surface, 0.35, pal.accent),
                      parent=anchor, bevel=0.05)
        left, top = -w / 2 + pad, h / 2 - pad
        bar = b.box(f"cardbar_{i}", (min(0.5, inner * 0.4), 0.02, 0.03), st.emission(pal.accent, 6.0),
                    loc=(left + min(0.25, inner * 0.2), -0.06, top), parent=anchor)
        faders = [panel, bar, title]
        title.parent = anchor
        title.location = (left, -0.06, top - 0.16 - tsize * 0.75)
        if body is not None:
            body.parent = anchor
            body.location = (left, -0.06, top - 0.16 - th - 0.12 - bsize * 0.75)
            faders.append(body)
        units.append(Unit(anchor, faders))
    return Block(root, h, units)


@element("stat")
def stat(ctx: Ctx, el: dict, root) -> Block:
    pal, b = ctx.pal, ctx.b
    size, _ = _fit_size(ctx, el["value"], ctx.font_bold, 1.15, 0.5)
    value = b.text(el["value"], ctx.font_bold, size, st.emission(pal.accent, 3.0),
                   loc=(0, 0, -size * 0.55), parent=root)
    units = [_single(value)]
    h = size * 1.1
    if el.get("label"):
        label, lh = _wrapped(ctx, el["label"], ctx.font, 0.22, st.emission(pal.muted), 5.6, 0, -h - 0.15,
                             root, "CENTER")
        units.append(_single(label))
        h += 0.15 + lh
    return Block(root, h, units)


@element("quote")
def quote(ctx: Ctx, el: dict, root) -> Block:
    pal, b = ctx.pal, ctx.b
    mark = b.text("“", ctx.font_bold, 1.1, st.emission(pal.accent, 3.0), loc=(-2.9, 0, -0.45),
                  parent=root)
    text, h = _wrapped(ctx, el["text"], ctx.font, 0.27, st.emission(pal.text), 5.4, -2.5, 0, root)
    units = [_single(mark), _single(text)]
    if el.get("author"):
        author, ah = _wrapped(ctx, "— " + el["author"], ctx.font, 0.17, st.emission(pal.muted), 5.4,
                              -2.5, -h - 0.2, root)
        units.append(_single(author))
        h += 0.2 + ah
    return Block(root, h, units)


@element("image")
def image(ctx: Ctx, el: dict, root) -> Block:
    pal, b = ctx.pal, ctx.b
    img = bpy.data.images.load(el["abs_path"], check_existing=True)
    iw, ih = img.size if img.size[0] else (16, 9)
    max_w, max_h = (5.6, ctx.image_max_h)
    scale = min(max_w / iw, max_h / ih)
    w, h = iw * scale, ih * scale
    frame = b.box("image_frame", (w + 0.12, 0.04, h + 0.12), st.surface(pal.surface, 0.4, pal.accent),
                  loc=(0, 0.03, -h / 2 - 0.06), parent=root, bevel=0.03)
    pic = b.plane("image", w, h, st.image_material(el["abs_path"]), loc=(0, -0.03, 0), parent=frame)
    units = [Unit(frame, [frame, pic])]
    total = h + 0.12
    if el.get("caption"):
        cap, ch = _wrapped(ctx, el["caption"], ctx.font, 0.17, st.emission(pal.muted), 5.6, 0,
                           -total - 0.15, root, "CENTER")
        units.append(_single(cap))
        total += 0.15 + ch
    return Block(root, total, units)
