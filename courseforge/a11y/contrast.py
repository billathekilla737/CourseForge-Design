"""WCAG 2.x contrast ratio checker (ported from the old toolkit's
check_contrast.py). Computes exact ratios instead of eyeballing colors, against
the real thresholds: 4.5:1 normal text, 3.0:1 large text and UI boundaries.

    ratio("#2c3a4d", "#ffffff") -> 10.6...
    check_pair(fg, bg, need=4.5, label=None) -> {"fg", "bg", "ratio", "need", "ok", "label"}
    check_pairs(lines) -> list of results, one per "fg bg [need] [label...]" line
    brand_pairs() -> the pairs the restyler's palette relies on

CLI:
    python -m courseforge.a11y.contrast "#2c3a4d" "#ffffff" [--need 4.5]
    python -m courseforge.a11y.contrast --pairs pairs.txt
    python -m courseforge.a11y.contrast --brand
"""
from __future__ import annotations

import argparse
import re
import sys

from . import restyle


def _expand(hexcolor: str) -> str:
    h = hexcolor.strip().lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    if len(h) != 6:
        raise ValueError("not a hex color: %r" % hexcolor)
    return h


def luminance(hexcolor: str) -> float:
    h = _expand(hexcolor)
    rgb = [int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4)]
    rgb = [(c / 12.92) if c <= 0.04045 else (((c + 0.055) / 1.055) ** 2.4) for c in rgb]
    return 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]


def ratio(a: str, b: str) -> float:
    la, lb = luminance(a), luminance(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def check_pair(fg: str, bg: str, need: float = 4.5, label: str | None = None) -> dict:
    r = ratio(fg, bg)
    return {"fg": fg, "bg": bg, "ratio": round(r, 2), "need": float(need),
            "ok": r >= float(need), "label": label or ""}


def check_pairs(lines) -> list[dict]:
    out = []
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") and not line[1:2].isalnum():
            continue
        if line.startswith("#") and len(line.split()) == 1:
            continue
        parts = line.split(None, 3)
        if len(parts) < 2:
            continue
        fg, bg = parts[0], parts[1]
        need = float(parts[2]) if len(parts) > 2 else 4.5
        label = parts[3] if len(parts) > 3 else None
        out.append(check_pair(fg, bg, need, label))
    return out


# ------------------------------------------------- colours as pages write them

# The named colours course pages actually use. A name not here is "unknown",
# and unknown is never measured: nothing is reported or recoloured on a guess.
NAMED = {
    "black": "#000000", "white": "#ffffff", "red": "#ff0000", "green": "#008000",
    "blue": "#0000ff", "navy": "#000080", "maroon": "#800000", "purple": "#800080",
    "teal": "#008080", "olive": "#808000", "gray": "#808080", "grey": "#808080",
    "silver": "#c0c0c0", "lime": "#00ff00", "aqua": "#00ffff", "cyan": "#00ffff",
    "fuchsia": "#ff00ff", "magenta": "#ff00ff", "yellow": "#ffff00", "orange": "#ffa500",
    "darkblue": "#00008b", "darkred": "#8b0000", "darkgreen": "#006400",
    "darkgray": "#a9a9a9", "darkgrey": "#a9a9a9", "dimgray": "#696969", "dimgrey": "#696969",
    "lightgray": "#d3d3d3", "lightgrey": "#d3d3d3", "gainsboro": "#dcdcdc",
    "whitesmoke": "#f5f5f5", "lightblue": "#add8e6", "lightyellow": "#ffffe0",
    "lightgreen": "#90ee90", "midnightblue": "#191970", "royalblue": "#4169e1",
    "steelblue": "#4682b4", "darkslategray": "#2f4f4f", "darkslategrey": "#2f4f4f",
    "slategray": "#708090", "slategrey": "#708090", "crimson": "#dc143c",
    "firebrick": "#b22222", "goldenrod": "#daa520", "gold": "#ffd700", "beige": "#f5f5dc",
    "ivory": "#fffff0", "linen": "#faf0e6", "brown": "#a52a2a", "indigo": "#4b0082",
    "darkorange": "#ff8c00", "tomato": "#ff6347", "pink": "#ffc0cb", "skyblue": "#87ceeb",
    "forestgreen": "#228b22", "seagreen": "#2e8b57", "darkcyan": "#008b8b",
    "aliceblue": "#f0f8ff", "lavender": "#e6e6fa", "honeydew": "#f0fff0",
}
_NUM = r"[-+]?(?:\d+\.?\d*|\.\d+)"


def _channel(tok: str, scale: float) -> float | None:
    tok = tok.strip()
    try:
        if tok.endswith("%"):
            return max(0.0, min(1.0, float(tok[:-1]) / 100.0))
        return max(0.0, min(1.0, float(tok) / scale))
    except ValueError:
        return None


def _opaque(tok) -> bool:
    if tok is None:
        return True
    v = _channel(tok, 1.0)
    return v is not None and v >= 0.999


def parse_color(value) -> str | None:
    """'#abc', '#aabbcc', 'navy', 'rgb(0,0,0)', 'rgba(..., 1)', 'hsl(...)' ->
    '#rrggbb'. Anything see-through or unrecognised -> None (unknown)."""
    v = (value or "").strip().lower().replace("!important", "").strip()
    if not v:
        return None
    if v in NAMED:
        return NAMED[v]
    m = re.fullmatch(r"#([0-9a-f]{3,8})", v)
    if m:
        h = m.group(1)
        if len(h) in (3, 4):
            if len(h) == 4 and h[3] != "f":
                return None
            return "#" + "".join(c * 2 for c in h[:3])
        if len(h) == 6:
            return "#" + h
        if len(h) == 8:
            return "#" + h[:6] if h[6:] == "ff" else None
        return None
    m = re.fullmatch(r"(rgba?|hsla?)\((.*)\)", v)
    if not m:
        return None
    parts = [p for p in re.split(r"[\s,/]+", m.group(2).strip()) if p]
    if len(parts) not in (3, 4) or not _opaque(parts[3] if len(parts) == 4 else None):
        return None
    if m.group(1).startswith("rgb"):
        ch = [_channel(p, 255.0) for p in parts[:3]]
        if None in ch:
            return None
        return "#%02x%02x%02x" % tuple(int(round(c * 255)) for c in ch)
    import colorsys
    try:
        hue = float(parts[0].replace("deg", "")) % 360 / 360.0
    except ValueError:
        return None
    sat, light = _channel(parts[1], 100.0), _channel(parts[2], 100.0)
    if sat is None or light is None:
        return None
    r, g, b = colorsys.hls_to_rgb(hue, light, sat)
    return "#%02x%02x%02x" % (int(round(r * 255)), int(round(g * 255)), int(round(b * 255)))


def declarations(style: str) -> list[tuple[str, str]]:
    """[(property, value)] in the order written; later ones win, as in CSS."""
    out = []
    for part in re.split(r";(?![^(]*\))", style or ""):
        if ":" not in part:
            continue
        prop, val = part.split(":", 1)
        prop = prop.strip().lower()
        if prop:
            out.append((prop, val.strip()))
    return out


_BG_KEYWORDS = {"none", "transparent", "repeat", "no-repeat", "repeat-x", "repeat-y",
                "center", "top", "bottom", "left", "right", "fixed", "scroll", "local",
                "cover", "contain", "auto", "initial", "inherit", "unset", "border-box",
                "padding-box", "content-box"}
_IMAGE = re.compile(r"url\s*\(|gradient\s*\(|image-set\s*\(|image\s*\(|element\s*\(|cross-fade", re.I)


def resolve(style: str, fg, bg, parent_bg=None):
    """The colour pair an element's text is drawn in, after its own style.

    fg / bg are the inherited ones (None = unknown). Returns
    (fg, bg, sets_fg, sets_any). A background image, gradient or any value
    that cannot be read makes the background unknown (None)."""
    parent_bg = bg if parent_bg is None else parent_bg
    sets_fg = sets_any = False
    # The colour and the picture are tracked apart, as CSS layers them: a
    # background-color after a background-image still sits under the picture.
    image, col, touched = False, None, False
    for prop, val in declarations(style):
        low = val.lower().replace("!important", "").strip()
        if prop == "color":
            sets_fg = sets_any = True
            fg = fg if low in ("inherit", "currentcolor") else parse_color(low)
        elif prop == "background-image":
            sets_any = touched = True
            image = low not in ("none", "initial", "unset")
        elif prop in ("background", "background-color"):
            sets_any = touched = True
            if prop == "background":
                image = bool(_IMAGE.search(low))      # the shorthand resets the picture
            elif _IMAGE.search(low):
                image = True
                continue
            if low in ("transparent", "none", "inherit", "initial", "unset"):
                col = "parent"
                continue
            if prop == "background-color":
                col = parse_color(low) or "unknown"
                continue
            found, unknown = None, False
            for tok in re.findall(r"[a-z-]+\([^)]*\)|[^\s]+", low):
                c = parse_color(tok)
                if c:
                    found = c
                elif _IMAGE.search(tok):
                    continue
                elif tok not in _BG_KEYWORDS and not re.fullmatch(_NUM + r"(px|%|em|rem)?", tok) \
                        and tok != "/":
                    unknown = True
            col = found or ("unknown" if unknown else "parent")
    if touched:
        if image or col == "unknown":
            bg = None
        elif col and col != "parent":
            bg = col
        else:
            bg = parent_bg
    return fg, bg, sets_fg, sets_any


_STYLE_ATTR = re.compile(r"""\bstyle\s*=\s*("([^"]*)"|'([^']*)')""", re.I)
_CR_TOKEN = re.compile(r"<!--.*?-->|<(script|style)\b.*?</\1\s*>|<(/?)([a-zA-Z][a-zA-Z0-9]*)\b([^>]*)>",
                       re.I | re.S)
_CR_VOID = {"br", "hr", "img", "input", "meta", "link", "wbr", "area", "base", "col",
            "embed", "source", "track", "param"}
CANVAS_TEXT = "#2d3b45"           # Canvas's own body text colour on its white page


def char_ratios(h: str, root_fg=CANVAS_TEXT, root_bg="#ffffff") -> list:
    """One entry per visible non-space character, in reading order:
    (ratio or None, owner_start, owner_open_end, bg). The owner is the
    innermost element that sets a colour or background (None at the root)."""
    import html as _html
    out = []
    stack = []        # [tag, fg, bg, owner]
    pos = 0

    def text(chunk):
        if not chunk:
            return
        top = stack[-1] if stack else ["", root_fg, root_bg, None]
        _tag, fg, bg, owner = top
        r = ratio(fg, bg) if fg and bg else None
        for ch in _html.unescape(chunk):
            if not ch.isspace():
                out.append((r, owner[0] if owner else None, owner[1] if owner else None, bg))
    for m in _CR_TOKEN.finditer(h or ""):
        if m.start() > pos:
            text(h[pos:m.start()])
        pos = m.end()
        if m.group(3) is None:
            continue                      # a comment, script or style block
        closing, tag, raw = m.group(2), m.group(3).lower(), m.group(4)
        if closing:
            if any(e[0] == tag for e in stack):
                while stack:
                    if stack.pop()[0] == tag:
                        break
            continue
        top = stack[-1] if stack else ["", root_fg, root_bg, None]
        sm = _STYLE_ATTR.search(raw)
        style = _html.unescape((sm.group(2) if sm.group(2) is not None else sm.group(3)) if sm else "")
        fg, bg, _sf, sets = resolve(style, top[1], top[2])
        if re.search(r"\bdata-cf-bg\s*=", raw, re.I):
            bg, sets = None, True
        owner = (m.start(), m.end()) if sets else top[3]
        if tag not in _CR_VOID and not m.group(0).endswith("/>"):
            stack.append([tag, fg, bg, owner])
    if pos < len(h or ""):
        text(h[pos:])
    return out


def regressions(orig: str, new: str, wrapped: bool = False, need: float = 4.5) -> list:
    """Characters that read worse after an edit and now fall below `need`.

    The text is the same before and after (the text gate proves it), so the
    characters line up one for one; a wrapper only adds text in front."""
    a, b = char_ratios(orig), char_ratios(new)
    if wrapped and len(b) >= len(a):
        b = b[len(b) - len(a):]
    if len(a) != len(b):
        return []
    out = []
    for (ra, *_), rb in zip(a, b):
        if rb[0] is not None and rb[0] < need and (ra is None or rb[0] < ra - 0.05):
            out.append(rb)
    return out


def brand_pairs() -> list[dict]:
    c = restyle.C
    pairs = [
        (c["body_text"], c["card_fill"], 4.5, "body text on a card"),
        (c["body_text"], c["page_bg"], 4.5, "body text on the page"),
        (c["muted_text"], c["card_fill"], 4.5, "muted text on a card"),
        (c["navy"], c["card_fill"], 4.5, "navy headings on white"),
        (c["on_navy_text"], c["navy"], 4.5, "white text on navy"),
        (c["on_navy_muted"], c["navy"], 4.5, "muted text on navy"),
        (c["gold"], c["navy"], 3.0, "gold eyebrow (bold, large) on navy"),
        (c["red"], c["alert_fill"], 4.5, "alert heading on the alert fill"),
        (c["body_text"], c["goal_fill"], 4.5, "body text on the goal fill"),
        (c["body_text"], c["callout_fill"], 4.5, "body text on the callout fill"),
    ]
    return [check_pair(fg, bg, need, label) for fg, bg, need, label in pairs]


def _print(results: list[dict]) -> int:
    for r in results:
        print("  %-4s %6.2f:1  (need %.1f)  %s on %s %s" % (
            "PASS" if r["ok"] else "FAIL", r["ratio"], r["need"], r["fg"], r["bg"], r["label"]))
    fails = sum(1 for r in results if not r["ok"])
    print()
    print("RESULT: %d checked, %d failed" % (len(results), fails))
    return 1 if fails else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("fg", nargs="?", help="foreground/text hex color")
    ap.add_argument("bg", nargs="?", help="background hex color")
    ap.add_argument("--need", type=float, default=4.5, help="minimum ratio (default 4.5, WCAG AA normal text)")
    ap.add_argument("--pairs", help="file of 'fg bg [need] [label...]' lines to check in bulk")
    ap.add_argument("--brand", action="store_true", help="check the pairs brand.json relies on")
    args = ap.parse_args(argv)
    if args.pairs:
        with open(args.pairs, encoding="utf-8") as f:
            results = check_pairs(f.readlines())
    elif args.brand:
        results = brand_pairs()
    elif args.fg and args.bg:
        results = [check_pair(args.fg, args.bg, args.need)]
    else:
        ap.error("pass fg + bg, or --pairs a-file, or --brand")
        return 2
    return _print(results)


if __name__ == "__main__":
    sys.exit(main())
