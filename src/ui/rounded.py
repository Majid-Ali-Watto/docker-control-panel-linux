"""
Rounded corners for the UI.

Tk has no border-radius, so two techniques are used:
  * ttk widgets (buttons, entries, comboboxes, label frames): the rectangular border
    element of each style is swapped for an anti-aliased, nine-slice image drawn with
    the colours the ttkbootstrap theme already defines for every state.
  * plain tk surfaces (banner, count badge, loading card): ``RoundedPanel`` draws the
    rounded background on a Canvas and hosts the content in ``.body``.
"""

import itertools
import tkinter as tk
from tkinter import ttk

from PIL import Image, ImageColor, ImageDraw

RADIUS = 8
_TILE = 128                     # side of the nine-slice source images
_SCALE = 4                      # supersampling factor for smooth edges
_COLORS = ("primary", "secondary", "success", "info", "warning", "danger", "light", "dark")

_images = {}                    # keeps PhotoImages alive and caches identical ones
_element_ids = itertools.count()
_panels = []
BUTTON_PALETTE = {}             # style name -> {state: (fill, text)} as actually drawn (for audits)
_tk_colors = []                 # (widget, {"bg"/"fg": colour}) for widgets built by make()
_theme_colors = {}              # (theme, style name) -> the theme's own colours, read before they are restyled

# Semantic text colours: "<Tone>.TLabel" styles in the theme's own accent, legible on its surface.
# Use them (or tone_color) instead of colour names such as "green", so text follows the theme.
TONES = {"Success": "success", "Danger": "danger", "Warning": "warning", "Info": "info", "Accent": "primary"}
_TONE_FALLBACK = {"success": "#2e9e5b", "danger": "#dc3545", "warning": "#d98200",
                  "info": "#17a2b8", "primary": "#0066cc"}


def _rgb(color):
    """(r, g, b) of any Tk colour. Pillow parses #hex and CSS names; Tk's own names (X11 has "gray50",
    "NavyBlue" ...) only Tk can resolve."""
    try:
        return tuple(ImageColor.getrgb(color)[:3])
    except ValueError:
        root = tk._default_root
        if root is None:
            raise
        try:
            return tuple(round(v / 257) for v in root.winfo_rgb(color))
        except tk.TclError as exc:
            raise ValueError(f"unknown color specifier: {color!r}") from exc


def _luminance(color):
    r, g, b = [v / 255 for v in _rgb(color)]
    lin = lambda v: v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)


def contrast(a, b):
    """WCAG contrast ratio between two colours (1 = identical, 21 = black on white)."""
    hi, lo = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def _hex(rgb):
    return "#%02x%02x%02x" % tuple(round(v) for v in rgb)


def _blend(a, b, t):
    ra, rb = _rgb(a), _rgb(b)
    return _hex([x + (y - x) * t for x, y in zip(ra, rb)])


def mix_colors(a, b, t):
    """`a` blended towards `b` by `t` (0..1), as #hex; accepts any Tk colour."""
    return _blend(a, b, t)


def readable(fg, bg, need=4.5):
    """`fg` itself when it is legible on `bg`; otherwise the same hue pushed towards black or
    white (whichever contrasts more) until it reaches `need`."""
    if not fg or not bg or contrast(fg, bg) >= need:
        return fg
    target = "#000000" if contrast("#000000", bg) >= contrast("#ffffff", bg) else "#ffffff"
    for step in range(1, 21):
        candidate = _blend(fg, target, step / 20)
        if contrast(candidate, bg) >= need:
            return candidate
    return target


def on_fill(fill, preferred, need=4.5):
    """Text colour for a filled surface: `preferred` if legible, else black or white."""
    if not preferred or contrast(preferred, fill) >= need:
        return preferred
    return "#000000" if contrast("#000000", fill) >= contrast("#ffffff", fill) else "#ffffff"


def surface_color():
    """Colour of ordinary (ttk) frames in the current theme."""
    return str(ttk.Style().lookup("TFrame", "background") or "#ffffff")


def theme_colors():
    """The ttkbootstrap palette of the current theme (``Style.colors``), or None under plain ttk."""
    try:
        from ttkbootstrap import Style
    except ImportError:
        return None
    colors = getattr(Style.instance, "colors", None)
    return colors if isinstance(getattr(colors, "bg", None), str) else None   # not a stub


def tone_color(tone, need=4.5):
    """Theme accent `tone` ("success", "danger", "warning", "info", "primary") legible on the surface."""
    colors = theme_colors()
    color = (colors.get(tone) if colors else None) or _TONE_FALLBACK[tone]
    return readable(color, surface_color(), need)


def surface_palette():
    """Colours for plain tk surfaces, derived from the theme so they match the ttk widgets around
    them: surface, text, field / field_text (text areas), line (separators, table grid), stripe
    (alternate table rows) and accent (selection markers, 3:1 like other non-text UI)."""
    colors = theme_colors()
    surface = surface_color()
    text = (colors.fg if colors else None) or str(ttk.Style().lookup("TLabel", "foreground") or "#000000")
    return {
        "surface": surface,
        "text": text,
        "field": (colors.inputbg if colors else None) or surface,
        "field_text": (colors.inputfg if colors else None) or text,
        "line": _blend(surface, text, 0.14),
        "stripe": _blend(surface, text, 0.05),
        "accent": readable((colors.primary if colors else None) or _TONE_FALLBACK["primary"], surface, 3),
    }


def stripe_rows(tree):
    """Alternating row colours (the 'evenrow' / 'oddrow' tags) for a Treeview, kept in step with the theme."""
    def paint(_event=None):
        palette = surface_palette()
        tree.tag_configure("evenrow", background=palette["surface"])
        tree.tag_configure("oddrow", background=palette["stripe"])
    paint()
    tree.bind("<<ThemeChanged>>", paint, add="+")


def readable_color(color, need=4.5):
    """Any Tk colour (name or #hex) adjusted to be legible on the current surface."""
    root = tk._default_root
    if root is not None and not str(color).startswith("#"):
        color = _hex([v / 257 for v in root.winfo_rgb(color)])
    return readable(color, surface_color(), need)


def _corners(radius, fill, outline, behind):
    """{anchor: image} of a rounded rectangle's corners, blended onto the colour `behind`. Opaque on
    purpose: Tk reads the screen back for every piece of a see-through image it draws (40x slower)."""
    side, s = 2 * radius + 8, _SCALE
    img = Image.new("RGB", (side * s, side * s), _rgb(behind))
    draw = ImageDraw.Draw(img)
    end = side * s - 1
    draw.rounded_rectangle((0, 0, end, end), radius * s, fill=_rgb(outline or fill))
    if outline:
        draw.rounded_rectangle((s, s, end - s, end - s), max(radius - 1, 0) * s, fill=_rgb(fill))
    img = img.resize((side, side), Image.LANCZOS)
    far = side - radius
    return {"nw": img.crop((0, 0, radius, radius)), "ne": img.crop((far, 0, side, radius)),
            "sw": img.crop((0, far, radius, side)), "se": img.crop((far, far, side, side))}


def _photo(master, img):
    data = b"P6 %d %d 255\n" % img.size + img.tobytes()      # PPM: no PNG round trip
    return tk.PhotoImage(master=master, data=data, format="ppm")


def _cached(master, key, build):
    images = _images.get(key)
    if images is None or images[0].tk is not master.tk:      # not ones left by a destroyed Tk
        images = _images[key] = build()
    return images


def _corner_photos(master, radius, fill, outline, behind):
    """The four corners as PhotoImages, in the order nw, ne, sw, se."""
    return _cached(master, (radius, fill, outline, behind),
                   lambda: [_photo(master, img) for img in _corners(radius, fill, outline, behind).values()])


def _tile_photo(master, size, radius, fill, outline, behind):
    """Square nine-slice source image: a plain (outlined) square with rounded corners."""
    def build():
        img = Image.new("RGB", (size, size), _rgb(fill))
        if outline:
            ImageDraw.Draw(img).rectangle((0, 0, size - 1, size - 1), outline=_rgb(outline))
        for anchor, corner in _corners(radius, fill, outline, behind).items():
            img.paste(corner, (size - radius if "e" in anchor else 0, size - radius if "s" in anchor else 0))
        return [_photo(master, img)]
    return _cached(master, (size, radius, fill, outline, behind), build)[0]


def _swap_element(layout, old, new):
    """Copy of a ttk layout with element `old` renamed to `new` (its fixed border dropped).

    A style that inherits its layout may already carry another style's rounded element
    (named ``Rounded<N>.<old>``), so those are replaced too.
    """
    result = []
    for name, opts in layout:
        opts = dict(opts)
        if name == old or (name.startswith("Rounded") and name.endswith("." + old)):
            name = new
            opts.pop("border", None)
        if "children" in opts:
            opts["children"] = _swap_element(opts["children"], old, new)
        result.append((name, opts))
    return result


def _install(style, root, style_name, old_element, states, surface, radius=RADIUS, padding=1):
    """Create an image element from `states` and make `style_name` use it.

    states: list of (state-tuple, fill, outline); the first entry is the normal look. Without a
    fill the element shows `surface`, the colour its corners are blended onto.
    """
    # Tk tiles the nine-slice centre; a large centre slice means few tiles to draw (a 3px
    # centre made wide widgets take seconds to repaint). width/height keep the minimum
    # widget size small regardless of the image size.
    size = _TILE
    images = [(st, _tile_photo(root, size, radius, fill or surface, outline, surface)) for st, fill, outline in states]
    name = f"Rounded{next(_element_ids)}.{old_element}"
    normal = images[0][1]
    style.element_create(name, "image", normal,
                         *[(*st, img) for st, img in images[1:] if st],
                         border=radius, padding=padding, sticky="nsew",
                         width=radius * 2 + 3, height=radius * 2 + 3)
    layout = style.layout(style_name)
    style.layout(style_name, _swap_element(layout, old_element, name))


def _lookup(style, name, option, state=None):
    value = style.lookup(name, option, state)
    return str(value) if value not in (None, "") else None


def _theme_original(style, name, options, states):
    """{state: {option: colour}} of `name` as the theme defines it.

    Read only the first time a theme is rounded: ttk keeps style settings per theme and
    ttkbootstrap does not rebuild a theme's styles when it is selected again, so a second read
    would return the colours written below (background = surface …) and every switch back to a
    theme would draw it differently."""
    key = (style.theme_use(), name)
    if key not in _theme_colors:
        _theme_colors[key] = {st: {opt: _lookup(style, name, opt, list(st) or None) for opt in options}
                              for st in states}
    return _theme_colors[key]


def _paint_behind(style, name, surface):
    """ttk paints the widget window with the style's `background`; it must equal the parent's
    colour in every state or the transparent corners would show a coloured square."""
    style.configure(name, background=surface)
    style.map(name, background=[])


def _round_buttons(style, root, surface):
    names = ["TButton"] + [f"{c}.TButton" for c in _COLORS] + [f"{c}.Outline.TButton" for c in _COLORS]
    # ttkbootstrap builds a style the first time a widget uses it; force them all to exist
    probes = [ttk.Button(root, style=n) for n in names]
    for probe in probes:
        probe.destroy()
    for name in names:
        theme = _theme_original(style, name, ("background", "bordercolor", "foreground"),
                                ((), ("disabled",), ("pressed",), ("hover",), ("active",)))
        base_fill = theme[()]["background"]
        base_edge = theme[()]["bordercolor"] or base_fill
        outline = base_edge != base_fill          # outline buttons: coloured ring, plain fill
        fills, texts, edges = {}, {}, {}
        for st, colors in theme.items():
            fill = colors["background"]
            edge = colors["bordercolor"] or fill
            text = colors["foreground"]
            need = 3 if st == ("disabled",) else 4.5
            if outline and not st:
                # accent-coloured text/ring on the theme surface: darken or lighten the accent
                accent = readable(edge, surface)
                fills[st], edges[st], texts[st] = fill, accent, accent
            else:
                fills[st] = fill
                edges[st] = edge if (outline or st == ("disabled",)) and edge != fill else None
                texts[st] = on_fill(fill, text, need) if not (outline and st == ("disabled",)) \
                    else readable(text, fill, need)
        states = [(st, fills[st], edges[st]) for st in fills]
        BUTTON_PALETTE[name] = {st: (fills[st], texts[st]) for st in fills}
        _install(style, root, name, "Button.border", states, surface)
        _paint_behind(style, name, surface)
        style.configure(name, foreground=texts[()])
        style.map(name, foreground=[("disabled", texts[("disabled",)]),
                                    ("pressed", "!disabled", texts[("pressed",)]),
                                    ("hover", "!disabled", texts[("hover",)])])


def _round_fields(style, root, surface):
    for name, element, widget in (("TEntry", "Entry.field", ttk.Entry),
                                  ("TCombobox", "combo.Spinbox.field", ttk.Combobox)):
        widget(root).destroy()
        theme = _theme_original(style, name, ("fieldbackground", "bordercolor", "foreground"),
                                ((), ("disabled",), ("readonly",), ("invalid",), ("focus",), ("hover",)))
        states = [(st, c["fieldbackground"], c["bordercolor"]) for st, c in theme.items()]
        _install(style, root, name, element, states, surface, padding=2)
        base_fill = theme[()]["fieldbackground"]
        dim = theme[("disabled",)]["foreground"]
        if dim and base_fill:
            style.map(name, foreground=[("disabled", readable(dim, base_fill, 3))])
        # the dropdown arrow is bottom-aligned by default; centre it vertically
        style.layout(name, _set_sticky(style.layout(name), "Combobox.downarrow", ""))
        _paint_behind(style, name, surface)


def _set_sticky(layout, element, sticky):
    result = []
    for name, opts in layout:
        opts = dict(opts)
        if name == element:
            opts["sticky"] = sticky
        if "children" in opts:
            opts["children"] = _set_sticky(opts["children"], element, sticky)
        result.append((name, opts))
    return result


def _round_frames(style, root, surface):
    ttk.Labelframe(root).destroy()
    edge = _lookup(style, "TLabelframe", "bordercolor")
    _install(style, root, "TLabelframe", "Labelframe.border", [((), None, edge)], surface, padding=0)


def _muted_label(style, surface):
    """"Muted.TLabel": the theme's text colour faded towards the surface, kept at 4.5:1 or more
    (ttkbootstrap's own ``secondary.TLabel`` is 1.6:1 on Darkly and Superhero)."""
    text = _lookup(style, "TLabel", "foreground")
    if text:
        style.configure("Muted.TLabel", foreground=readable(_blend(text, surface, 0.35), surface))


def _tone_labels(style):
    """"Success.TLabel", "Danger.TLabel" … in this theme's accents (see TONES)."""
    for prefix, tone in TONES.items():
        style.configure(f"{prefix}.TLabel", foreground=tone_color(tone))


def apply_rounded_styles(style, root):
    """Round the ttk widgets of the current theme. Call again after every theme change."""
    surface = _lookup(style, "TFrame", "background") or "#222222"
    _muted_label(style, surface)
    _tone_labels(style)
    _round_buttons(style, root, surface)
    _round_fields(style, root, surface)
    _round_frames(style, root, surface)
    refresh_panels()


def _surface_of(widget):
    """Background colour a widget's parent shows (tk or ttk)."""
    try:
        return widget.cget("bg")
    except tk.TclError:
        return ttk.Style().lookup(widget.winfo_class(), "background") or "#ffffff"


class RoundedPanel(tk.Canvas):
    """A rounded, filled surface. Put content in ``panel.body`` (a tk.Frame)."""

    def __init__(self, parent, fill, radius=10, outline=None, padding=0, fit_width=False):
        super().__init__(parent, highlightthickness=0, bd=0)
        self.configure(bg=_surface_of(parent))
        self.fill, self.outline, self.radius = fill, outline, radius
        # inset the body so its square corners stay inside the rounded outline
        self._pad, self._fit_width = max(padding, -(-radius * 3 // 10) + 1), fit_width
        self._photos = None
        self.body = tk.Frame(self)
        self.body.configure(bg=fill)
        self._window = self.create_window(padding, padding, window=self.body, anchor="nw")
        self._centered = False
        self.bind("<Configure>", self._on_resize)
        self.body.bind("<Configure>", self._on_body_resize)
        _panels.append(self)

    def _on_body_resize(self, _event=None):
        height = self.body.winfo_reqheight() + 2 * self._pad
        self.configure(height=height)
        if self._fit_width:
            self.configure(width=self.body.winfo_reqwidth() + 2 * self._pad)

    def _on_resize(self, event):
        if self._fit_width:          # shrink-to-content panels: centre the body in the pill
            self.coords(self._window, event.width / 2, event.height / 2)
            self.itemconfigure(self._window, anchor="center")
        else:
            self.itemconfigure(self._window, width=max(event.width - 2 * self._pad, 1))
        self._redraw(event.width, event.height)

    def _redraw(self, width, height):
        if width < 2 or height < 2:
            return
        self.delete("surface")
        self.create_rectangle(0, 0, width - 1, height - 1, fill=self.fill, outline=self.outline or self.fill,
                              tags="surface")
        # only the corners are images, so a resize draws (and caches) nothing new
        self._photos = _corner_photos(self, min(self.radius, width // 2, height // 2), self.fill, self.outline,
                                      self.cget("bg"))
        for photo, anchor in zip(self._photos, ("nw", "ne", "sw", "se")):
            self.create_image(width if "e" in anchor else 0, height if "s" in anchor else 0,
                              image=photo, anchor=anchor, tags="surface")
        self.tag_lower("surface")

    def destroy(self):
        if self in _panels:          # short-lived panels (popup menus) must not pile up here
            _panels.remove(self)
        super().destroy()

    def refresh(self):
        """Re-read the parent's colour (after a theme change) and redraw."""
        self.configure(bg=_surface_of(self.master))
        self.body.configure(bg=self.fill)
        self._redraw(self.winfo_width(), self.winfo_height())


class RoundedBadge(RoundedPanel):
    """Small pill with text, e.g. the row-count badge."""

    def __init__(self, parent, text="", fill="#2563eb", fg="#ffffff", font=("Arial", 9, "bold"), radius=9):
        super().__init__(parent, fill, radius=radius, fit_width=True)
        self.label = tk.Label(self.body, text=text, font=font, padx=6, pady=1)
        self.label.configure(bg=fill, fg=fg)
        _tk_colors.append((self.label, {"bg": fill, "fg": fg}))
        self.label.pack()

    def set_text(self, text):
        self.label.configure(text=text)


def make(widget_class, parent, **options):
    """Create a plain tk widget and apply colours/fonts afterwards.

    ttkbootstrap restyles tk widgets at construction time and would discard bg/fg passed
    to the constructor; options given through configure() are kept. ttkbootstrap also resets
    tk widget colours when the theme changes, so the colours are remembered and restored by
    refresh_panels().
    """
    widget = widget_class(parent)
    widget.configure(**options)
    colors = {k: v for k, v in options.items() if k in ("bg", "fg")}
    if colors:
        _tk_colors.append((widget, colors))
    return widget


def _alive(widget):
    try:
        return bool(widget.winfo_exists())
    except tk.TclError:          # its Tk application is gone
        return False


def refresh_panels():
    """Redraw live panels (theme changes alter the colour behind their corners)."""
    _panels[:] = [p for p in _panels if _alive(p)]
    for panel in _panels:
        panel.refresh()
    _tk_colors[:] = [(w, c) for w, c in _tk_colors if _alive(w)]
    for widget, colors in _tk_colors:
        widget.configure(**colors)
