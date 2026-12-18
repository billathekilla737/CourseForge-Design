"""Make Canvas rich text safe and self-contained enough to render in this app.

Canvas assignment descriptions are real web pages. A live one from this
instructor's own course carries a `<script src=...s3.amazonaws.com...>` and a
`<link rel="stylesheet">` pointing at an account-wide CSS file. Dropping that
straight into the page would run someone else's script inside the tool and let a
remote stylesheet restyle the whole app, so the HTML goes through an allow list
on the way out.

Three decisions worth knowing about:

* **`class` is dropped, `style` is kept.** A description written against the
  institution's own CSS classes would otherwise collide with this app's
  stylesheet -- a `class="btn"` in a description would pick up the app's button
  styling. Inline styles are what make a description look the way its author
  intended, and they cannot reach outside the element they sit on.
* **Relative links are made absolute.** Canvas writes `/courses/1/files/2` and
  the app is served from localhost, where that path means nothing. Resolving
  against the Canvas host makes images and links work.
* **Anything that loads or runs code is removed, not escaped.** Scripts, styles,
  iframes, objects and form controls go; an iframe is replaced by a plain link so
  an embedded video is still reachable.
"""
from __future__ import annotations

import re
from html import escape
from html.parser import HTMLParser
from urllib.parse import urljoin

# Structural and text tags only. Everything else is unwrapped (its text is kept)
# or dropped entirely if it is in DROP_WHOLE.
ALLOWED: dict[str, set[str]] = {
    # style too: many home pages are built from links styled as buttons, and a
    # preview that drew them as plain links read as "the restyle lost my buttons".
    # It passes _safe_style like every other style here.
    "a": {"href", "title", "style"},
    "p": {"style"}, "div": {"style"}, "span": {"style"}, "br": set(), "hr": set(),
    "h1": {"style"}, "h2": {"style"}, "h3": {"style"}, "h4": {"style"},
    "h5": {"style"}, "h6": {"style"},
    "ul": {"style"}, "ol": {"style", "start"}, "li": {"style"},
    "strong": {"style"}, "b": {"style"}, "em": {"style"}, "i": {"style"},
    "u": set(), "s": set(), "sup": set(), "sub": set(), "small": set(),
    "blockquote": {"style"}, "code": set(), "pre": {"style"},
    "table": {"style", "border", "cellpadding", "cellspacing"},
    "thead": {"style"}, "tbody": {"style"}, "tfoot": {"style"},
    "tr": {"style"}, "th": {"style", "colspan", "rowspan", "scope"},
    "td": {"style", "colspan", "rowspan"},
    "caption": {"style"},
    "img": {"src", "alt", "width", "height", "style", "title"},
    "figure": {"style"}, "figcaption": {"style"},
    "dl": set(), "dt": set(), "dd": set(),
}

VOID = {"br", "hr", "img"}

# Content that must not survive at all, text included. These have closing tags,
# so everything up to the matching close is skipped.
DROP_WHOLE = {"script", "style", "noscript", "svg", "math", "object", "applet",
              "form", "select", "textarea", "button", "template"}

# The same intent, but for void elements. These never close, so they must drop
# themselves and nothing more: treating <link> as a container swallowed every
# real description, because Canvas opens with a stylesheet link and the "skip
# until the close tag" state then never ended.
DROP_VOID = {"link", "meta", "base", "input", "param", "track", "area", "col",
             "wbr", "keygen"}

# Replaced by a link to whatever it was embedding, so a video stays reachable.
EMBED = {"iframe", "video", "audio", "source"}

SAFE_SCHEME = re.compile(r"^(?:https?:|mailto:|tel:|/|#|\./|\.\./)", re.I)

# Inline styles are kept one declaration at a time, from an allow-list of the
# properties a course page uses to look like itself. Everything else is
# dropped on its own, so one bad declaration no longer costs a page its
# colours. Positioning, transforms, z-index, offsets, negative margins and
# viewport units are never kept: in a preview they could lay a course page's
# link over the app's own buttons. url(), image-set() and expression() fetch
# or run something and are never kept either. Comments and CSS escapes are
# undone first, so "position:/**/fixed" and "\66ixed" are seen for what they are.
STYLE_PROPS = {
    "color", "background", "background-color",
    "font", "font-family", "font-size", "font-weight", "font-style", "font-variant",
    "text-align", "text-decoration", "text-decoration-line", "text-decoration-color",
    "text-decoration-style", "text-transform", "text-indent", "letter-spacing",
    "word-spacing", "white-space", "line-height", "vertical-align", "word-break",
    "overflow-wrap",
    "border", "border-top", "border-right", "border-bottom", "border-left",
    "border-width", "border-style", "border-color", "border-radius",
    "border-top-width", "border-right-width", "border-bottom-width", "border-left-width",
    "border-top-style", "border-right-style", "border-bottom-style", "border-left-style",
    "border-top-color", "border-right-color", "border-bottom-color", "border-left-color",
    "border-top-left-radius", "border-top-right-radius", "border-bottom-left-radius",
    "border-bottom-right-radius", "border-collapse", "border-spacing",
    "padding", "padding-top", "padding-right", "padding-bottom", "padding-left",
    "margin", "margin-top", "margin-right", "margin-bottom", "margin-left",
    "display", "width", "max-width", "min-width", "height", "max-height", "min-height",
    "list-style", "list-style-type", "list-style-position",
    "gap", "row-gap", "column-gap", "flex-wrap", "flex-direction", "justify-content",
    "align-items", "align-content", "flex", "flex-grow", "flex-shrink", "flex-basis",
    "grid-template-columns", "grid-template-rows", "float", "clear",
    "table-layout", "caption-side", "empty-cells",
    "overflow", "overflow-x", "overflow-y",       # the tool's own wide-table wrapper scrolls sideways
}
OVERFLOW_OK = {"auto", "hidden", "visible", "scroll", "clip"}
# Lengths here must be non-negative and are capped, in px-equivalents.
SIZE_CAP = {"width": 1600, "max-width": 1600, "min-width": 1600, "height": 2400,
            "max-height": 2400, "min-height": 2400, "padding": 200, "margin": 200,
            "gap": 200, "row-gap": 200, "column-gap": 200, "font-size": 96,
            "border-radius": 999, "text-indent": 200, "letter-spacing": 40,
            "line-height": 200, "flex-basis": 1600}
DISPLAY_OK = {"block", "inline", "inline-block", "flex", "inline-flex", "grid", "inline-grid",
              "table", "table-row", "table-cell", "table-caption", "table-row-group",
              "table-header-group", "table-footer-group", "list-item", "none", "contents"}
BAD_VALUE = re.compile(r"url\s*\(|image-set|image\s*\(|expression|javascript:|@import|"
                       r"behaviou?r|-moz-binding|\b(?:\d*\.?\d+)\s*(?:vw|vh|vmin|vmax|svh|lvh|dvh)\b|"
                       r"\bcalc\s*\(|\bvar\s*\(|\benv\s*\(|attr\s*\(|[<>\\]", re.I)
FUNCS_OK = re.compile(r"^(?:rgba?|hsla?|repeat|minmax)$", re.I)
LENGTH = re.compile(r"^(-?)(\d*\.?\d+)(px|em|rem|%|pt|ch|ex)?$", re.I)
UNIT_PX = {None: 1, "px": 1, "pt": 1.34, "em": 16, "rem": 16, "ch": 8, "ex": 8, "%": None}
IMAGE_IN = re.compile(r"url\s*\(|gradient\s*\(|image-set|image\s*\(", re.I)


def _safe_url(value: str, base: str) -> str | None:
    value = (value or "").strip().replace("\x00", "")
    if not value or not SAFE_SCHEME.match(value):
        return None                     # javascript:, data:, vbscript:, ...
    if base and not re.match(r"^(?:https?:|mailto:|tel:|#)", value, re.I):
        return urljoin(base.rstrip("/") + "/", value.lstrip("/"))
    return value


def css_decode(value: str) -> str:
    """Comments removed and CSS escapes (\\66, \\72 , \\r) resolved."""
    value = re.sub(r"/\*.*?\*/", "", value or "", flags=re.S)
    value = re.sub(r"/\*.*$", "", value, flags=re.S)

    def esc(m):
        if m.group(1):
            try:
                return chr(int(m.group(1), 16))
            except (ValueError, OverflowError):
                return ""
        return m.group(2)
    return re.sub(r"\\(?:([0-9a-fA-F]{1,6})\s?|(.))", esc, value, flags=re.S)


def _lengths_ok(prop: str, value: str) -> bool:
    cap_key = next((k for k in SIZE_CAP if prop == k or prop.startswith(k + "-")), None)
    cap = SIZE_CAP.get(cap_key)
    for tok in re.findall(r"[^\s,/]+", value):
        m = LENGTH.match(tok)
        if not m:
            continue                    # a keyword or a colour: judged elsewhere
        if m.group(1) and float(m.group(2)) != 0:
            return False                # nothing negative
        if cap is not None:
            unit = (m.group(3) or "").lower() or None
            if unit == "%":
                if float(m.group(2)) > 100:
                    return False
            elif float(m.group(2)) * UNIT_PX.get(unit, 1) > cap:
                return False
    return True


def _safe_style(value: str):
    """(kept style or None, True when a background picture was dropped)."""
    value = css_decode((value or "")[:4000])
    kept, had_image = [], False
    for part in re.split(r";(?![^(]*\))", value):
        if ":" not in part:
            continue
        prop, val = part.split(":", 1)
        prop, val = prop.strip().lower(), val.strip()
        if not prop or not val or prop not in STYLE_PROPS:
            continue
        if prop in ("background", "background-color") and IMAGE_IN.search(val):
            had_image = True
            from .a11y.contrast import parse_color
            col = next((c for c in (parse_color(t) for t in
                                    re.findall(r"[a-z-]+\([^)]*\)|[^\s]+", val.lower())) if c), None)
            if col:
                kept.append("background-color:" + col)
            continue
        if BAD_VALUE.search(val):
            continue
        if any(not FUNCS_OK.match(f) for f in re.findall(r"([a-zA-Z-]+)\s*\(", val)):
            continue
        if prop == "display" and val.lower().replace("!important", "").strip() not in DISPLAY_OK:
            continue
        if prop.startswith("overflow") and not set(
                val.lower().replace("!important", "").split()) <= OVERFLOW_OK:
            continue
        if not _lengths_ok(prop, val):
            continue
        kept.append("%s:%s" % (prop, val))
    return ("; ".join(kept) or None), had_image


class _Cleaner(HTMLParser):
    def __init__(self, base: str = ""):
        super().__init__(convert_charrefs=True)
        self.base = base
        self.out: list[str] = []
        self.dropping = 0               # depth inside a DROP_WHOLE element
        self.open_tags: list[str] = []

    # -------------------------------------------------------------- handlers
    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in DROP_VOID:
            return                      # never opens a region: drop just this
        if self.dropping:
            if tag in DROP_WHOLE:
                self.dropping += 1
            return
        if tag in DROP_WHOLE:
            self.dropping = 1
            return
        if tag in EMBED:
            href = _safe_url(dict(attrs).get("src") or "", self.base)
            if href:
                self.out.append(
                    f'<p><a href="{escape(href, quote=True)}" target="_blank" '
                    'rel="noopener noreferrer">Embedded media (opens in a new '
                    "tab)</a></p>")
            return
        if tag not in ALLOWED:
            return                      # unwrap: keep the text, lose the tag
        kept = []
        for name, value in attrs:
            name = (name or "").lower()
            if name.startswith("on") or name not in ALLOWED[tag]:
                continue
            if name in ("href", "src"):
                value = _safe_url(value or "", self.base)
                if not value:
                    continue
            elif name == "style":
                value, had_image = _safe_style(value or "")
                if had_image:
                    # the picture is gone from the preview; say so, so nothing
                    # measures text against a background that is not there
                    kept.append('data-cf-bg="image"')
                if not value:
                    continue
            # An attribute written with no value (<img alt>) is an empty one, not the word "None".
            kept.append(f'{name}="{escape(str(value if value is not None else ""), quote=True)}"')
        if tag == "a":
            kept.append('target="_blank"')
            kept.append('rel="noopener noreferrer"')
        if tag == "img":
            kept.append('loading="lazy"')
        attrs_text = (" " + " ".join(kept)) if kept else ""
        if tag in VOID:
            self.out.append(f"<{tag}{attrs_text}>")
        else:
            self.out.append(f"<{tag}{attrs_text}>")
            self.open_tags.append(tag)

    def handle_endtag(self, tag):
        tag = tag.lower()
        if self.dropping:
            if tag in DROP_WHOLE:
                self.dropping -= 1
            return
        if tag in VOID or tag in EMBED or tag not in ALLOWED:
            return
        if tag in self.open_tags:
            # Close anything left open inside it, so a stray </div> cannot
            # unbalance the page around it.
            while self.open_tags:
                current = self.open_tags.pop()
                self.out.append(f"</{current}>")
                if current == tag:
                    break

    def handle_data(self, data):
        if not self.dropping:
            self.out.append(escape(data))

    def close(self):
        super().close()
        while self.open_tags:
            self.out.append(f"</{self.open_tags.pop()}>")


def clean(html: str, base_url: str = "") -> str:
    """Sanitised HTML, safe to insert into the app's own page."""
    if not html or not html.strip():
        return ""
    cleaner = _Cleaner(base_url)
    cleaner.feed(html)
    cleaner.close()
    text = "".join(cleaner.out)
    # Collapse the runs of blank markup Canvas's editor leaves behind.
    text = re.sub(r"(?:<p>\s*</p>\s*)+", "", text)
    return text.strip()


def looks_empty(html: str) -> bool:
    """True when there is nothing a person would call content."""
    return not re.sub(r"<[^>]+>|&nbsp;|\s", "", html or "")
