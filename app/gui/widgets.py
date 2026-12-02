"""Reusable themed widgets: cards, toggles, sliders, gauges and a live chart."""

from __future__ import annotations

import math
import tkinter as tk
from tkinter import ttk
from typing import Callable, List, Optional

from . import theme


class Card(ttk.Frame):
    """Elevated panel with a bold caption."""

    def __init__(self, master, title: str, **kwargs) -> None:
        super().__init__(master, style="Card.TFrame", **kwargs)
        self.columnconfigure(0, weight=1)
        header = ttk.Label(self, text=title, style="Card.TLabel",
                           font=theme.F_LABEL)
        header.grid(row=0, column=0, sticky="w", padx=14, pady=(8, 2))
        self.content = ttk.Frame(self, style="Card.TFrame")
        self.content.grid(row=1, column=0, sticky="nsew", padx=14, pady=(2, 9))
        self.content.columnconfigure(0, weight=1)


class Toggle(ttk.Frame):
    """Custom checkbox with a sliding knob."""

    def __init__(self, master, text: str, variable: tk.BooleanVar,
                 command: Optional[Callable] = None) -> None:
        super().__init__(master, style="Card.TFrame")
        self.variable = variable
        self.command = command
        self.canvas = tk.Canvas(self, width=38, height=22, bg=theme.BG_CARD,
                                highlightthickness=0, cursor="hand2")
        self.canvas.grid(row=0, column=0, padx=(0, 8))
        self.label = ttk.Label(self, text=text, style="Card.TLabel")
        self.label.grid(row=0, column=1, sticky="w")
        self.canvas.bind("<Button-1>", self._click)
        self.label.bind("<Button-1>", self._click)
        variable.trace_add("write", lambda *_: self._draw())
        self._draw()

    def _click(self, _event=None) -> None:
        self.variable.set(not self.variable.get())
        if self.command:
            self.command()

    def _draw(self) -> None:
        self.canvas.delete("all")
        on = self.variable.get()
        bg = theme.ACCENT if on else "#3a4354"
        self._rounded(self.canvas, 1, 1, 37, 21, radius=10, fill=bg)
        knob_x = 27 if on else 11
        self.canvas.create_oval(knob_x - 8, 3, knob_x + 8, 19,
                                fill="#ffffff", outline="")
        self.label.configure(foreground=theme.FG if on else theme.FG_MUTED)

    @staticmethod
    def _rounded(canvas, x0, y0, x1, y1, radius: float, fill: str) -> None:
        canvas.create_arc(x0, y0, x0 + 2 * radius, y0 + 2 * radius,
                          start=90, extent=90, style="pie", fill=fill, outline=fill)
        canvas.create_arc(x1 - 2 * radius, y0, x1, y0 + 2 * radius,
                          start=0, extent=90, style="pie", fill=fill, outline=fill)
        canvas.create_arc(x0, y1 - 2 * radius, x0 + 2 * radius, y1,
                          start=180, extent=90, style="pie", fill=fill, outline=fill)
        canvas.create_arc(x1 - 2 * radius, y1 - 2 * radius, x1, y1,
                          start=270, extent=90, style="pie", fill=fill, outline=fill)
        canvas.create_rectangle(x0 + radius, y0, x1 - radius, y1,
                                fill=fill, outline=fill)
        canvas.create_rectangle(x0, y0 + radius, x1, y1 - radius,
                                fill=fill, outline=fill)


class SliderRow(ttk.Frame):
    """Label + ttk scale + live value readout."""

    def __init__(self, master, text: str, variable: tk.DoubleVar,
                 from_: float = 0, to: float = 100, resolution: float = 1,
                 suffix: str = "", command: Optional[Callable] = None,
                 tip: str = "") -> None:
        super().__init__(master, style="Card.TFrame")
        self.variable = variable
        self.command = command
        self.suffix = suffix
        self.resolution = float(resolution)
        self.min_value, self.max_value = float(from_), float(to)
        self.columnconfigure(1, weight=1)
        ttk.Label(self, text=text, style="Card.TLabel").grid(row=0, column=0, sticky="w")
        self.value_label = ttk.Label(self, text="", style="MutedCard.TLabel")
        self.value_label.grid(row=0, column=1, sticky="e")
        self.scale = ttk.Scale(self, from_=from_, to=to,
                               variable=variable, command=self._on_scale)
        self.scale.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(2, 1))
        if tip:
            self._tip = tip
        self._render()

    def _on_scale(self, value) -> None:
        if self.resolution > 0:
            rounded = round(float(value) / self.resolution) * self.resolution
            rounded = max(self.min_value, min(self.max_value, rounded))
            if abs(rounded - float(value)) > 1e-9:
                self.variable.set(rounded)
        self._render()
        if self.command:
            self.command()

    def _render(self) -> None:
        try:
            value = float(self.variable.get())
        except (ValueError, TypeError):
            value = 0.0
        decimals = 1 if self.resolution < 1 else 0
        self.value_label.configure(text=f"{value:.{decimals}f}{self.suffix}")

    def refresh(self) -> None:
        self._render()


class Gauge(tk.Canvas):
    """Circular arc gauge for a temperature reading."""

    def __init__(self, master, title: str, size: int = 148) -> None:
        super().__init__(master, width=size, height=size, bg=theme.BG_CARD,
                         highlightthickness=0)
        self.title = title
        self.size = size
        self.value: Optional[float] = None
        self.max_value = 100.0
        self.draw(None)

    def set(self, value: Optional[float], max_value: float = 100.0) -> None:
        self.value = value
        self.max_value = max_value
        self.draw(value)

    def draw(self, value: Optional[float]) -> None:
        self.delete("all")
        s = self.size
        cx, cy = s / 2, s / 2
        r = s * 0.38
        self.create_arc(cx - r, cy - r, cx + r, cy + r, start=135, extent=270,
                        style="arc", width=12, outline="#2d3748")
        if value is not None:
            fraction = max(0.0, min(1.0, value / max(1.0, self.max_value)))
            color = (theme.DANGER if fraction > 0.9 else
                     theme.WARN if fraction > 0.78 else theme.ACCENT)
            self.create_arc(cx - r, cy - r, cx + r, cy + r, start=135,
                            extent=270 * fraction, style="arc", width=12,
                            outline=color)
            text = f"{value:.0f}°"
            text_color = color
        else:
            text, text_color = "—°", theme.FG_MUTED
        self.create_text(cx, cy - 6, text=text, fill=text_color,
                         font=theme.F_BIG)
        self.create_text(cx, cy + 24, text=self.title, fill=theme.FG_MUTED,
                         font=theme.F_SMALL)


class Sparkline(tk.Canvas):
    """Two-series scrolling temperature chart."""

    def __init__(self, master, width: int = 470, height: int = 150) -> None:
        super().__init__(master, width=width, height=height, bg=theme.BG_CARD,
                         highlightthickness=0)
        self.width, self.height = width, height
        self.cpu: List[float] = []
        self.gpu: List[float] = []
        self.draw()

    def set(self, cpu: List[float], gpu: List[float]) -> None:
        self.cpu, self.gpu = cpu[-90:], gpu[-90:]
        self.draw()

    def draw(self) -> None:
        self.delete("all")
        w, h = self.width, self.height
        pad = 10
        for frac in (0.0, 0.25, 0.5, 0.75, 1.0):
            y = pad + frac * (h - 2 * pad)
            self.create_line(0, y, w, y, fill="#252f3d", dash=(2, 4))
        all_values = self.cpu + self.gpu
        if not all_values:
            self.create_text(w / 2, h / 2, text="Нет данных", fill=theme.FG_MUTED,
                             font=theme.F_SMALL)
            return
        low = min(30.0, min(all_values) - 5)
        high = max(95.0, max(all_values) + 5)
        span = max(1.0, high - low)
        for name, values, color in (("CPU", self.cpu, theme.ACCENT),
                                    ("GPU", self.gpu, theme.ACCENT_2)):
            if len(values) < 2:
                continue
            points = []
            for i, value in enumerate(values):
                x = i / (len(values) - 1) * (w - 2 * pad) + pad
                y = h - pad - (value - low) / span * (h - 2 * pad)
                points.extend((x, y))
            self.create_line(*points, fill=color, width=2, smooth=True)
        self.create_text(w - 12, 12, text="CPU", fill=theme.ACCENT,
                         anchor="ne", font=theme.F_SMALL)
        self.create_text(w - 52, 12, text="GPU", fill=theme.ACCENT_2,
                         anchor="ne", font=theme.F_SMALL)


class StatusPill(tk.Label):
    """Small coloured status badge."""

    def __init__(self, master, text: str = "", **kwargs) -> None:
        super().__init__(master, text=text, bg="#2b3546", fg=theme.FG,
                         font=theme.F_SMALL, padx=10, pady=3, **kwargs)

    def set(self, text: str, color: str, fg: str = "#11151c") -> None:
        self.configure(text=text, bg=color, fg=fg)


class Tooltip:
    """Lightweight hover hint — no extra dependencies."""

    def __init__(self, widget, text: str, delay: int = 400) -> None:
        self.widget = widget
        self.text = text
        self.delay = delay
        self._after = None
        self._tip = None
        widget.bind("<Enter>", self._schedule)
        widget.bind("<Leave>", self._hide)
        widget.bind("<ButtonPress>", self._hide)

    def _schedule(self, _event=None) -> None:
        self._after = self.widget.after(self.delay, self._show)

    def _show(self) -> None:
        if self._tip is not None:
            return
        x = self.widget.winfo_pointerx() + 14
        y = self.widget.winfo_pointery() + 14
        tip = tk.Toplevel(self.widget)
        tip.wm_overrideredirect(True)
        tip.wm_geometry(f"+{x}+{y}")
        label = tk.Label(tip, text=self.text, justify="left",
                         bg="#0b0f15", fg=theme.FG, font=theme.F_SMALL,
                         padx=8, pady=6, relief="flat", wraplength=320)
        label.pack()
        self._tip = tip

    def _hide(self, _event=None) -> None:
        if self._after is not None:
            try:
                self.widget.after_cancel(self._after)
            except ValueError:
                pass
            self._after = None
        if self._tip is not None:
            self._tip.destroy()
            self._tip = None
