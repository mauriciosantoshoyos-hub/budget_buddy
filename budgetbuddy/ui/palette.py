"""Colors and the Qt style sheet for the Light and Dark themes (§5.1a). No Qt.

Pure: every color comes from one :class:`Palette` per theme, and
:func:`stylesheet` turns a palette and a text size into the style sheet the
shell installs. :func:`contrast` is the WCAG contrast ratio the tests check
the palettes against (text pairs 4.5:1, chart series 3:1).
"""

from __future__ import annotations

from dataclasses import dataclass, fields

THEME_IDS = ("light", "dark")
THEME_LABELS = {"light": "Light", "dark": "Dark"}


@dataclass(frozen=True, slots=True)
class Palette:
    """One theme's semantic colors, as ``#rrggbb``.

    bg: window background. surface: cards, tables, dialogs. surface_alt: section
    rows, table headers, inputs. text / muted: main and secondary text.
    border: lines and the chart's $0 line. accent / accent_text: primary
    buttons and the selected nav tab (text drawn on accent). selection: the
    selected table row. focus: keyboard focus ring. paid / paid_bg: the Paid
    chip. due / due_bg: the Due chip; due_row: the light tint of a Due row.
    warn: warnings and negative money. good: positive money (Left over).
    edit / edit_bg: buttons that change the selected item (Edit, Deactivate…).
    tool / tool_bg: buttons that check or bring in data (Run Audit, What-if…, Import).
    danger_bg: the tint of buttons that delete (their text is ``warn``).
    series: the chart line colors, cycled per account.
    chips: the Type chip (text, fill) per kind, in :data:`CHIP_KINDS` order.
    """

    dark: bool
    bg: str
    surface: str
    surface_alt: str
    text: str
    muted: str
    border: str
    accent: str
    accent_hover: str
    accent_text: str
    selection: str
    hover: str
    focus: str
    paid: str
    paid_bg: str
    due: str
    due_bg: str
    due_row: str
    warn: str
    good: str
    edit: str
    edit_bg: str
    tool: str
    tool_bg: str
    danger_bg: str
    series: tuple[str, str, str, str, str, str]
    chips: tuple[tuple[str, str], tuple[str, str], tuple[str, str], tuple[str, str], tuple[str, str]]


LIGHT = Palette(
    dark=False,
    bg="#f3f5f9",
    surface="#ffffff",
    surface_alt="#eef1f7",
    text="#1a2030",
    muted="#596377",
    border="#d9dfea",
    accent="#4f46e5",
    accent_hover="#4338ca",
    accent_text="#ffffff",
    selection="#e2e6ff",
    hover="#f4f5fe",
    focus="#6366f1",
    paid="#166534",
    paid_bg="#dcfce7",
    due="#92400e",
    due_bg="#fdecc8",
    due_row="#fff8e8",
    warn="#b91c1c",
    good="#13723a",
    edit="#1d4ed8",
    edit_bg="#e6eeff",
    tool="#0f6b62",
    tool_bg="#dcf5f1",
    danger_bg="#fde8e8",
    series=("#4f46e5", "#0d9488", "#c2410c", "#be185d", "#0369a1", "#7c3aed"),
    chips=(
        ("#1e40af", "#dbe7ff"),  # checking: blue
        ("#9a3412", "#ffe9d9"),  # expense: orange
        ("#6b21a8", "#f1e4ff"),  # card: purple
        ("#9d174d", "#fde4ef"),  # loan: rose
        ("#166534", "#dcfce7"),  # income: green
    ),
)

DARK = Palette(
    dark=True,
    bg="#0e1320",
    surface="#161c2b",
    surface_alt="#1e2638",
    text="#e7eaf3",
    muted="#a1aabd",
    border="#2c3549",
    accent="#818cf8",
    accent_hover="#a5b4fc",
    accent_text="#0e1320",
    selection="#2e3568",
    hover="#1d2436",
    focus="#a5b4fc",
    paid="#86efac",
    paid_bg="#123222",
    due="#fcd34d",
    due_bg="#3b2c0b",
    due_row="#2a2416",
    warn="#fca5a5",
    good="#86efac",
    edit="#93c5fd",
    edit_bg="#172a4a",
    tool="#5eead4",
    tool_bg="#11312f",
    danger_bg="#3a1a1f",
    series=("#818cf8", "#2dd4bf", "#fb923c", "#f472b6", "#38bdf8", "#c4b5fd"),
    chips=(
        ("#93c5fd", "#172a4a"),  # checking: blue
        ("#fdba74", "#3a2412"),  # expense: orange
        ("#d8b4fe", "#2e1a47"),  # card: purple
        ("#f9a8d4", "#3d1a2c"),  # loan: rose
        ("#86efac", "#123222"),  # income: green
    ),
)

PALETTES = {"light": LIGHT, "dark": DARK}

CHIP_KINDS = ("checking", "expense", "card", "loan", "income")


def kind_chip(p: Palette, kind: str) -> tuple[str, str]:
    """Return the Type chip's (text, fill) colors for an entity of ``kind``.

    Args:
        p: the theme's colors.
        kind: an entity kind; an unknown one gets muted text on surface_alt.
    """
    if kind in CHIP_KINDS:
        return p.chips[CHIP_KINDS.index(kind)]
    return (p.muted, p.surface_alt)


def mix(a: str, b: str, share: float) -> str:
    """Return ``#rrggbb`` that is ``share`` (0 … 1) of the way from color ``a`` to color ``b``."""
    ra, rb = a.lstrip("#"), b.lstrip("#")
    out = []
    for i in (0, 2, 4):
        x, y = int(ra[i : i + 2], 16), int(rb[i : i + 2], 16)
        out.append(round(x + (y - x) * share))
    return "#" + "".join(f"{v:02x}" for v in out)


def palette_for(theme: str) -> Palette:
    """Return the palette of ``theme``; anything but "dark" gives Light (§5.1a default).

    Args:
        theme: a theme id from :data:`THEME_IDS`.
    """
    return DARK if theme == "dark" else LIGHT


def other_theme(theme: str) -> str:
    """Return the theme Ctrl+T switches to from ``theme`` (§5.1b)."""
    return "light" if theme == "dark" else "dark"


HOVER_SHARE = 0.12  # how far a tinted button's hover moves toward its text color
BORDER_SHARE = 0.35  # how far a tinted button's border moves toward its text color


def _channel(value: int) -> float:
    c = value / 255
    return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4


def luminance(color: str) -> float:
    """Return the WCAG relative luminance of a ``#rrggbb`` color (0 black … 1 white)."""
    raw = color.lstrip("#")
    r, g, b = (int(raw[i : i + 2], 16) for i in (0, 2, 4))
    return 0.2126 * _channel(r) + 0.7152 * _channel(g) + 0.0722 * _channel(b)


def contrast(a: str, b: str) -> float:
    """Return the WCAG contrast ratio between two colors (1 … 21)."""
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def text_pairs(p: Palette) -> tuple[tuple[str, str, str], ...]:
    """Return the (name, foreground, background) pairs that must meet 4.5:1 (§5.1a)."""
    pairs: list[tuple[str, str, str]] = []
    for bg_name in ("bg", "surface", "surface_alt"):
        bg = getattr(p, bg_name)
        for fg_name in ("text", "muted", "warn", "good"):
            pairs.append((f"{fg_name} on {bg_name}", getattr(p, fg_name), bg))
    pairs += [
        ("accent on surface", p.accent, p.surface),
        ("accent_text on accent", p.accent_text, p.accent),
        ("text on selection", p.text, p.selection),
        ("text on due_row", p.text, p.due_row),
        ("warn on due_row", p.warn, p.due_row),
        ("paid on paid_bg", p.paid, p.paid_bg),
        ("due on due_bg", p.due, p.due_bg),
        ("edit on edit_bg", p.edit, p.edit_bg),
        ("edit on its hover", p.edit, mix(p.edit_bg, p.edit, HOVER_SHARE)),
        ("tool on tool_bg", p.tool, p.tool_bg),
        ("tool on its hover", p.tool, mix(p.tool_bg, p.tool, HOVER_SHARE)),
        ("warn on danger_bg", p.warn, p.danger_bg),
        ("warn on its hover", p.warn, mix(p.danger_bg, p.warn, HOVER_SHARE)),
    ]
    pairs += [(f"{kind} chip", fg, bg) for kind, (fg, bg) in zip(CHIP_KINDS, p.chips, strict=True)]
    return tuple(pairs)


def color_names() -> tuple[str, ...]:
    """Return the names of the palette's single-color fields (for tests)."""
    return tuple(f.name for f in fields(Palette) if f.name not in ("dark", "series", "chips"))


# Inter if installed; then each system's own UI font (Linux, Windows, macOS), then any sans-serif.
FONT_FAMILIES = ('"Inter", "Noto Sans", "Cantarell", "DejaVu Sans", "Segoe UI", ".AppleSystemUIFont", '
                 '"Helvetica Neue", sans-serif')


def stylesheet(p: Palette, size: int, icons: str = "") -> str:
    """Return the application style sheet for palette ``p`` at text size ``size``.

    Args:
        p: the theme's colors.
        size: the base text size in points (8–32, §5.1a); headings and the
            big numbers on the stat cards scale from it.
        icons: the folder holding ``check-*.svg`` (the tick in a checked box) and
            ``chevron-*.svg`` (a combobox's arrow); "" leaves them out.

    Every size is in points so it follows the screen's DPI; paddings are in
    ``em`` of the widget's own font so spacing grows with the text.
    """
    big = round(size * 1.75)
    title = round(size * 1.45)
    heading = round(size * 1.15)
    small = max(size - 2, 7)
    tick = f"{icons}/check-{'dark' if p.dark else 'light'}.svg" if icons else ""
    check = f'image: url("{tick}");' if tick else ""
    chevron = f"{icons}/chevron-{'dark' if p.dark else 'light'}.svg" if icons else ""
    arrow = f'image: url("{chevron}"); width: 0.75em; height: 0.75em;' if chevron else ""
    return f"""
* {{ font-family: {FONT_FAMILIES}; font-size: {size}pt; }}
QWidget {{ color: {p.text}; background: transparent; }}
QMainWindow, QDialog, #Page, QScrollArea, QScrollArea > QWidget > QWidget, QStackedWidget {{ background: {p.bg}; }}
QToolTip {{ color: {p.text}; background: {p.surface}; border: 1px solid {p.border}; padding: 6px 9px; border-radius: 6px; }}

#Header {{ background: {p.surface}; border-bottom: 1px solid {p.border}; }}
#Logo {{ background: {p.accent}; color: {p.accent_text}; border-radius: 9px; font-weight: 700; font-size: {heading}pt; }}
#AppTitle {{ font-size: {title}pt; font-weight: 700; }}
#AppSub, .muted, QLabel[muted="true"] {{ color: {p.muted}; }}
QLabel[role="heading"] {{ font-size: {heading}pt; font-weight: 650; }}
QLabel[role="title"] {{ font-size: {title}pt; font-weight: 700; }}
QLabel[role="caption"] {{ color: {p.muted}; font-size: {small}pt; font-weight: 600; letter-spacing: 0.4px; }}
QLabel[role="error"] {{ color: {p.warn}; }}
QLabel[role="stat"] {{ font-size: {big}pt; font-weight: 700; }}
QLabel[tone="good"] {{ color: {p.good}; }}
QLabel[tone="warn"] {{ color: {p.warn}; }}
QLabel[role="kbd"] {{ background: {p.surface_alt}; border: 1px solid {p.border}; border-radius: 5px; padding: 1px 6px; font-weight: 600; }}

#NavButton {{ border: none; border-radius: 9px; padding: 0.4em 1.1em; color: {p.muted}; font-weight: 600; }}
#NavButton:hover {{ background: {p.surface_alt}; color: {p.text}; }}
#NavButton:checked {{ background: {p.accent}; color: {p.accent_text}; }}

#Card {{ background: {p.surface}; border: 1px solid {p.border}; border-radius: 12px; }}
#StatCard {{ background: {p.surface}; border: 1px solid {p.border}; border-radius: 12px; }}

QPushButton {{ background: {p.surface}; border: 1px solid {p.border}; border-radius: 8px; padding: 0.35em 0.9em; }}
QPushButton:hover {{ background: {p.surface_alt}; }}
QPushButton:pressed {{ background: {p.selection}; }}
QPushButton:focus {{ border: 2px solid {p.focus}; }}
QPushButton:disabled {{ color: {p.muted}; background: {p.bg}; border-color: {p.border}; }}
QPushButton[primary="true"] {{ background: {p.accent}; color: {p.accent_text}; border: 1px solid {p.accent}; font-weight: 600; }}
QPushButton[primary="true"]:hover {{ background: {p.accent_hover}; border-color: {p.accent_hover}; }}
QPushButton[primary="true"]:disabled {{ background: {p.surface_alt}; color: {p.muted}; border-color: {p.border}; }}
QPushButton[danger="true"] {{ color: {p.warn}; background: {p.danger_bg}; border-color: {mix(p.danger_bg, p.warn, BORDER_SHARE)}; font-weight: 600; }}
QPushButton[danger="true"]:hover {{ background: {mix(p.danger_bg, p.warn, HOVER_SHARE)}; border-color: {p.warn}; }}
QPushButton[tone="edit"] {{ color: {p.edit}; background: {p.edit_bg}; border-color: {mix(p.edit_bg, p.edit, BORDER_SHARE)}; font-weight: 600; }}
QPushButton[tone="edit"]:hover {{ background: {mix(p.edit_bg, p.edit, HOVER_SHARE)}; border-color: {p.edit}; }}
QPushButton[tone="tool"] {{ color: {p.tool}; background: {p.tool_bg}; border-color: {mix(p.tool_bg, p.tool, BORDER_SHARE)}; font-weight: 600; }}
QPushButton[tone="tool"]:hover {{ background: {mix(p.tool_bg, p.tool, HOVER_SHARE)}; border-color: {p.tool}; }}
QPushButton[danger="true"]:disabled, QPushButton[tone]:disabled {{ color: {p.muted}; background: {p.bg}; border-color: {p.border}; font-weight: 400; }}
QPushButton[danger="true"]:focus, QPushButton[tone]:focus {{ border: 2px solid {p.focus}; }}
QPushButton[segment="true"] {{ border-radius: 0; padding: 0.3em 0.8em; }}
QPushButton[segment="left"] {{ border-top-right-radius: 0; border-bottom-right-radius: 0; padding: 0.3em 0.8em; }}
QPushButton[segment="right"] {{ border-top-left-radius: 0; border-bottom-left-radius: 0; padding: 0.3em 0.8em; }}
QPushButton[segment]:checked {{ background: {p.accent}; color: {p.accent_text}; border-color: {p.accent}; }}
QPushButton[flat="true"] {{ border: none; background: transparent; }}
QPushButton[step="true"] {{ font-size: {title}pt; font-weight: 700; padding: 0 0.5em; }}
QPushButton[flat="true"]:hover {{ background: {p.surface_alt}; }}

QLineEdit, QComboBox, QSpinBox, QPlainTextEdit {{
    background: {p.surface}; border: 1px solid {p.border}; border-radius: 7px; padding: 0.25em 0.5em;
    selection-background-color: {p.accent}; selection-color: {p.accent_text};
}}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QPlainTextEdit:focus {{ border: 2px solid {p.focus}; }}
QLineEdit:disabled, QComboBox:disabled {{ color: {p.muted}; background: {p.bg}; }}
QComboBox::drop-down {{ border: none; width: 1.6em; }}
QComboBox::down-arrow {{ {arrow} }}
QComboBox QAbstractItemView {{ background: {p.surface}; border: 1px solid {p.border}; selection-background-color: {p.selection}; selection-color: {p.text}; outline: 0; }}
QCheckBox, QRadioButton {{ spacing: 0.5em; }}
QCheckBox::indicator, QTreeView::indicator {{
    width: 1.05em; height: 1.05em; border: 1.5px solid {p.muted}; border-radius: 4px; background: {p.surface};
}}
QCheckBox::indicator:checked, QTreeView::indicator:checked {{ background: {p.accent}; border-color: {p.accent}; {check} }}
QCheckBox::indicator:disabled, QTreeView::indicator:disabled {{ border-color: {p.border}; background: {p.bg}; }}
QRadioButton::indicator {{ width: 1.05em; height: 1.05em; border: 1.5px solid {p.muted}; border-radius: 0.55em; background: {p.surface}; }}
QRadioButton::indicator:checked {{
    border-color: {p.accent};
    background: qradialgradient(cx:0.5, cy:0.5, radius:0.5, fx:0.5, fy:0.5, stop:0 {p.accent}, stop:0.45 {p.accent}, stop:0.55 {p.surface}, stop:1 {p.surface});
}}
QRadioButton::indicator:disabled {{ border-color: {p.border}; background: {p.bg}; }}
QCheckBox:disabled, QRadioButton:disabled {{ color: {p.muted}; }}

QTreeView, QTableView, QListView {{
    background: {p.surface}; alternate-background-color: {p.surface}; border: 1px solid {p.border}; border-radius: 12px;
    selection-background-color: {p.selection}; selection-color: {p.text}; outline: 0;
}}
QTreeView::item, QTableView::item {{ padding: 0.32em 0.4em; border: none; }}
QTreeView::item:hover, QTableView::item:hover {{ background: {p.hover}; }}
QTreeView::item:selected, QTableView::item:selected {{ background: {p.selection}; color: {p.text}; }}
QTreeView:focus, QTableView:focus {{ border: 1px solid {p.focus}; }}
QHeaderView {{ background: transparent; }}
QHeaderView::section {{
    background: {p.surface}; color: {p.muted}; border: none; border-bottom: 1px solid {p.border};
    padding: 0.45em 0.5em; font-size: {small}pt; font-weight: 700;
}}

QScrollBar:vertical {{ background: transparent; width: 12px; margin: 2px; }}
QScrollBar:horizontal {{ background: transparent; height: 12px; margin: 2px; }}
QScrollBar::handle {{ background: {p.border}; border-radius: 4px; min-height: 28px; min-width: 28px; }}
QScrollBar::handle:hover {{ background: {p.muted}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

QSplitter::handle {{ background: transparent; }}
QSplitter::handle:vertical {{ height: 10px; }}
QSplitter::handle:horizontal {{ width: 10px; }}
QProgressBar {{ background: {p.surface_alt}; border: none; border-radius: 4px; max-height: 8px; }}
QProgressBar::chunk {{ background: {p.paid}; border-radius: 4px; }}
QFrame[role="separator"] {{ background: {p.border}; max-height: 1px; min-height: 1px; border: none; }}
#EmptyHint {{ background: {p.surface}; border: 1px dashed {p.border}; border-radius: 12px; }}
#CellError {{ color: {p.warn}; background: {p.surface}; border: 1px solid {p.warn}; border-radius: 6px; padding: 2px 6px; }}
#CellHint {{ color: {p.muted}; background: {p.surface}; padding: 2px 6px; }}
"""
