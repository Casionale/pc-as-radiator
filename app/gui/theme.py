"""Dark 'thermal' theme palette and ttk style configuration."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

BG = "#11151c"
BG_ELEV = "#171d27"
BG_CARD = "#1b222e"
BG_INPUT = "#0e1219"
BORDER = "#2a3444"
FG = "#e8edf5"
FG_MUTED = "#8b9bb2"
ACCENT = "#ff7a3d"       # heat
ACCENT_2 = "#39c6e6"     # cooling
GOOD = "#57d38c"
WARN = "#ffc857"
DANGER = "#ff5c5c"

FONT = "Segoe UI"
F_SMALL = (FONT, 9)
F_BODY = (FONT, 10)
F_LABEL = (FONT, 10, "bold")
F_TITLE = (FONT, 18, "bold")
F_SUB = (FONT, 10)
F_BIG = (FONT, 28, "bold")
F_BUTTON = (FONT, 12, "bold")


def configure(root: tk.Tk) -> ttk.Style:
    root.configure(bg=BG)
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass

    style.configure(".", background=BG, foreground=FG, font=F_BODY,
                    borderwidth=0, focuscolor=BORDER)
    style.configure("TFrame", background=BG)
    style.configure("Card.TFrame", background=BG_CARD, relief="flat")
    style.configure("TLabel", background=BG, foreground=FG, font=F_BODY)
    style.configure("Card.TLabel", background=BG_CARD, foreground=FG)
    style.configure("Muted.TLabel", background=BG, foreground=FG_MUTED, font=F_SMALL)
    style.configure("MutedCard.TLabel", background=BG_CARD, foreground=FG_MUTED, font=F_SMALL)
    style.configure("Title.TLabel", background=BG, foreground=FG, font=F_TITLE)
    style.configure("Sub.TLabel", background=BG, foreground=FG_MUTED, font=F_SUB)
    style.configure("Value.TLabel", background=BG_CARD, foreground=ACCENT, font=F_BIG)

    style.configure("TButton", background=BG_ELEV, foreground=FG, font=F_BODY,
                    padding=(10, 6), borderwidth=1, relief="flat")
    style.map("TButton", background=[("active", "#242f3f")],
              bordercolor=[("focus", ACCENT)])

    style.configure("Start.TButton", background=ACCENT, foreground="#1a0d06",
                    font=F_BUTTON, padding=(14, 10))
    style.map("Start.TButton", background=[("active", "#ff945f")])
    style.configure("Stop.TButton", background="#2b3546", foreground=FG,
                    font=F_BUTTON, padding=(14, 10))
    style.map("Stop.TButton", background=[("active", "#3a4759")])

    style.configure("TNotebook", background=BG, borderwidth=0)
    style.configure("TNotebook.Tab", background=BG_ELEV, foreground=FG_MUTED,
                    padding=(16, 8), font=F_LABEL)
    style.map("TNotebook.Tab",
              background=[("selected", BG_CARD)],
              foreground=[("selected", FG)])

    style.configure("TScale", background=BG_CARD, troughcolor=BG_INPUT,
                    borderwidth=0, sliderlength=16)
    style.configure("TCombobox", fieldbackground=BG_INPUT, background=BG_ELEV,
                    foreground=FG, arrowcolor=FG_MUTED)
    style.map("TCombobox", fieldbackground=[("readonly", BG_INPUT)])

    style.configure("TEntry", fieldbackground=BG_INPUT, foreground=FG,
                    insertcolor=FG, borderwidth=1)
    style.configure("TCheckbutton", background=BG_CARD, foreground=FG)
    style.configure("TScrollbar", background=BG_ELEV, troughcolor=BG_CARD,
                    borderwidth=0)
    return style


def mix(color_a: str, color_b: str, t: float) -> str:
    """Linear blend between two #rrggbb colours."""
    a = [int(color_a[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(color_b[i:i + 2], 16) for i in (1, 3, 5)]
    t = max(0.0, min(1.0, t))
    parts = [round(x + (y - x) * t) for x, y in zip(a, b)]
    return "#{:02x}{:02x}{:02x}".format(*parts)
