"""Main application window: dashboard, fine-tuning controls and help."""

from __future__ import annotations

import threading
import tkinter as tk
from tkinter import messagebox, scrolledtext, ttk
from typing import Dict

from .. import __version__
from ..config import Config
from ..core.controller import HeaterController
from ..core.state import AppSnapshot
from . import theme
from .widgets import Card, Gauge, SliderRow, Sparkline, StatusPill, Toggle, Tooltip


class RadiatorApp:
    def __init__(self, root: tk.Tk, config: Config) -> None:
        self.root = root
        self.config = config
        self.controller = HeaterController(config)
        self._stop_event = threading.Event()
        self._worker: threading.Thread | None = None
        self._last_log_count = -1
        self._config_timer: str | None = None
        self._wheel_targets = []
        self.vars: Dict[str, tk.Variable] = {}

        theme.configure(root)
        root.title(f"PC as Radiator — домашний отопитель v{__version__}")
        root.geometry("1240x860")
        root.minsize(980, 620)
        root.protocol("WM_DELETE_WINDOW", self.on_close)

        self._create_variables()
        self._build_ui()
        self._start_worker()
        self.root.after(250, self._refresh)

    # ------------------------------------------------------------- variables
    def _create_variables(self) -> None:
        c = self.config
        self.vars.update({
            "heat_cpu": tk.BooleanVar(value=c.heat_cpu),
            "heat_gpu": tk.BooleanVar(value=c.heat_gpu),
            "base_intensity": tk.DoubleVar(value=c.base_intensity),
            "target_cpu_c": tk.DoubleVar(value=c.target_cpu_c),
            "target_gpu_c": tk.DoubleVar(value=c.target_gpu_c),
            "reserve_cores": tk.DoubleVar(value=c.reserve_cores),
            "max_heater_cores": tk.DoubleVar(value=c.max_heater_cores),
            "fan_mode": tk.StringVar(value=c.fan_mode),
            "fan_min_percent": tk.DoubleVar(value=c.fan_min_percent),
            "fan_max_percent": tk.DoubleVar(value=c.fan_max_percent),
            "fan_manual_percent": tk.DoubleVar(value=c.fan_manual_percent),
            "fan_boost_on_user": tk.BooleanVar(value=c.fan_boost_on_user),
            "fan_boost_percent": tk.DoubleVar(value=c.fan_boost_percent),
            "yield_to_user": tk.BooleanVar(value=c.yield_to_user),
            "user_priority_aggressiveness": tk.DoubleVar(value=c.user_priority_aggressiveness * 100.0),
            "user_idle_threshold_s": tk.DoubleVar(value=c.user_idle_threshold_s),
            "boost_foreground_process": tk.BooleanVar(value=c.boost_foreground_process),
            "protected_processes": tk.StringVar(value=", ".join(c.protected_processes)),
            "lhm_url": tk.StringVar(value=c.lhm_url),
            "hardware_backend": tk.StringVar(value=c.hardware_backend),
            "gpu_backend": tk.StringVar(value=c.gpu_backend),
            "gpu_external_cmd": tk.StringVar(value=c.gpu_external_cmd),
            "hard_limit_cpu_c": tk.DoubleVar(value=c.hard_limit_cpu_c),
            "hard_limit_gpu_c": tk.DoubleVar(value=c.hard_limit_gpu_c),
            "cpu_tdp_w": tk.DoubleVar(value=c.cpu_tdp_w),
            "gpu_tdp_w": tk.DoubleVar(value=c.gpu_tdp_w),
            "restore_fans_on_stop": tk.BooleanVar(value=c.restore_fans_on_stop),
            "boost_power_plan": tk.BooleanVar(value=c.boost_power_plan),
            "log_to_file": tk.BooleanVar(value=c.log_to_file),
        })

    # ------------------------------------------------------------------- UI
    def _build_ui(self) -> None:
        root = self.root
        header = ttk.Frame(root)
        header.pack(fill="x", padx=16, pady=(14, 6))
        ttk.Label(header, text="PC as Radiator", style="Title.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(header, text=" Превращаем ноутбук в отопительный прибор",
                  style="Sub.TLabel").grid(row=0, column=1, sticky="w", padx=(12, 0), pady=(6, 0))
        self.pill = StatusPill(header, "ОЖИДАНИЕ")
        self.pill.grid(row=0, column=2, sticky="e")
        self.backend_pill = StatusPill(header, "")
        self.backend_pill.grid(row=1, column=2, sticky="e", pady=(4, 0))
        header.columnconfigure(2, weight=1)

        self.notebook = ttk.Notebook(root)
        self.notebook.pack(fill="both", expand=True, padx=12, pady=6)
        self.tab_main = ttk.Frame(self.notebook)
        self.tab_settings = ttk.Frame(self.notebook)
        self.tab_help = ttk.Frame(self.notebook)
        self.notebook.add(self.tab_main, text="  Управление  ")
        self.notebook.add(self.tab_settings, text="  Настройки  ")
        self.notebook.add(self.tab_help, text="  Справка  ")

        self._build_main_tab()
        self._build_settings_tab()
        self._build_help_tab()
        self._bind_wheels()

        self.status_bar = ttk.Label(root, text="", style="Muted.TLabel",
                                    anchor="w")
        self.status_bar.pack(fill="x", padx=18, pady=(2, 10))

    def _build_main_tab(self) -> None:
        tab = self.tab_main
        tab.columnconfigure(0, weight=0, minsize=380)
        tab.columnconfigure(1, weight=1)
        tab.rowconfigure(0, weight=1)
        left_outer, left = self._scrollable_column(tab, 380)
        left_outer.grid(row=0, column=0, sticky="nsew", padx=(6, 6), pady=6)
        right_outer, right = self._scrollable_column(tab, 800)
        right_outer.grid(row=0, column=1, sticky="nsew", padx=(6, 6), pady=6)

        # ---------------- right dashboard ----------------
        self.explain = ttk.Label(right, text="Печка выключена.", style="Sub.TLabel",
                                 wraplength=700, justify="left")
        self.explain.pack(fill="x", pady=(0, 8))
        self.warn = tk.Label(right, text="", bg=theme.WARN, fg="#1a1204",
                             font=theme.F_SMALL, wraplength=700, justify="left",
                             padx=10, pady=6)
        self._warning_shown = False

        # ---- quick start presets
        card = Card(left, "Быстрый старт")
        card.pack(fill="x", pady=(0, 8))
        preset_row = ttk.Frame(card.content, style="Card.TFrame")
        preset_row.pack(fill="x")
        for i, (name, values) in enumerate((
            ("Тихо", dict(base_intensity=60, target_cpu_c=75, target_gpu_c=73,
                          fan_min_percent=45, fan_max_percent=80)),
            ("Баланс", dict(base_intensity=100, target_cpu_c=82, target_gpu_c=80,
                            fan_min_percent=35, fan_max_percent=100)),
            ("Максимум", dict(base_intensity=100, target_cpu_c=90, target_gpu_c=88,
                              fan_min_percent=25, fan_max_percent=100)),
        )):
            btn = ttk.Button(preset_row, text=name, command=lambda v=values: self._preset(v))
            btn.grid(row=0, column=i, sticky="ew", padx=(0 if i == 0 else 4, 0))
            preset_row.columnconfigure(i, weight=1)
        ttk.Label(card.content, text="Готовые режимы — можно подкрутить ползунки ниже",
                  style="MutedCard.TLabel", wraplength=330).pack(anchor="w", pady=(6, 0))

        # ---- sources
        card = Card(left, "Источники тепла")
        card.pack(fill="x", pady=(0, 8))
        Tooltip(card, "Отметьте, какие комплектующие греть. Неотмеченные не нагружаются.")
        Toggle(card.content, "Процессор (CPU)", self.vars["heat_cpu"], self.on_config).pack(anchor="w", pady=4)
        Toggle(card.content, "Видеокарта (GPU)", self.vars["heat_gpu"], self.on_config).pack(anchor="w", pady=4)
        ttk.Label(card.content, text="Выберите комплектующие, которые греем",
                  style="MutedCard.TLabel").pack(anchor="w", pady=(2, 0))

        # ---- heat settings
        card = Card(left, "Нагрев")
        card.pack(fill="x", pady=5)
        Tooltip(card, "Цель — держать температуру около целевой: так мощность максимальна "
                      "без троттлинга. Ядра в резерве остаются за вашими задачами.")
        SliderRow(card.content, "Интенсивность", self.vars["base_intensity"],
                  0, 100, 1, "%", self.on_config).pack(fill="x", pady=2)
        SliderRow(card.content, "Цель CPU", self.vars["target_cpu_c"],
                  50, 95, 1, "°C", self.on_config).pack(fill="x", pady=2)
        SliderRow(card.content, "Цель GPU", self.vars["target_gpu_c"],
                  50, 95, 1, "°C", self.on_config).pack(fill="x", pady=2)
        SliderRow(card.content, "Ядер в резерве", self.vars["reserve_cores"],
                  0, 12, 1, "", self.on_config).pack(fill="x", pady=2)
        SliderRow(card.content, "Макс. ядер печки", self.vars["max_heater_cores"],
                  0, 32, 1, "", self.on_config).pack(fill="x", pady=2)

        # ---- fans
        card = Card(left, "Умное управление кулерами")
        card.pack(fill="x", pady=5)
        Tooltip(card, "Auto — обороты зависят от температуры; manual — фиксированные; "
                      "off — управление прошивкой ноутбука.")
        row = ttk.Frame(card.content, style="Card.TFrame")
        row.pack(fill="x", pady=2)
        ttk.Label(row, text="Режим", style="Card.TLabel").pack(side="left")
        combo = ttk.Combobox(row, textvariable=self.vars["fan_mode"],
                             values=("auto", "manual", "off"), state="readonly",
                             width=12)
        combo.pack(side="right")
        combo.bind("<<ComboboxSelected>>", self.on_config)
        SliderRow(card.content, "Мин. обороты", self.vars["fan_min_percent"],
                  0, 100, 1, "%", self.on_config).pack(fill="x", pady=2)
        SliderRow(card.content, "Макс. обороты", self.vars["fan_max_percent"],
                  0, 100, 1, "%", self.on_config).pack(fill="x", pady=2)
        SliderRow(card.content, "Ручные обороты", self.vars["fan_manual_percent"],
                  0, 100, 1, "%", self._on_manual_fan).pack(fill="x", pady=2)
        SliderRow(card.content, "Разгон при активности", self.vars["fan_boost_percent"],
                  0, 60, 1, "%", self.on_config).pack(fill="x", pady=2)
        Toggle(card.content, "Разгонять при работе пользователя",
               self.vars["fan_boost_on_user"], self.on_config).pack(anchor="w", pady=4)
        self.fan_now = ttk.Label(card.content, text="Кулеры: —",
                                 style="MutedCard.TLabel", wraplength=340, justify="left")
        self.fan_now.pack(anchor="w", pady=(6, 0))

        # ---- user priority
        card = Card(left, "Приоритет пользователя")
        card.pack(fill="x", pady=5)
        Tooltip(card, "Браузер, видео и активное окно всегда получают CPU первыми. "
                      "При работе с мышью/клавиатурой нагрев почти останавливается.")
        Toggle(card.content, "Печка уступает пользователю",
               self.vars["yield_to_user"], self.on_config).pack(anchor="w", pady=4)
        SliderRow(card.content, "Агрессивность уступки",
                  self.vars["user_priority_aggressiveness"],
                  0, 100, 1, "%", self.on_config).pack(fill="x", pady=2)
        SliderRow(card.content, "Порог простоя", self.vars["user_idle_threshold_s"],
                  0, 30, 0.5, "с", self.on_config).pack(fill="x", pady=2)
        Toggle(card.content, "Повышать приоритет активного окна",
               self.vars["boost_foreground_process"], self.on_config).pack(anchor="w", pady=4)

        self.start_button = ttk.Button(left, text="🔥  ЗАПУСТИТЬ НАГРЕВ",
                                       style="Start.TButton", command=self.on_toggle)
        self.start_button.pack(fill="x", pady=(12, 0), ipady=6)
        Tooltip(self.start_button, "Включить/выключить нагрев. При перегреве программа "
                                   "остановит его сама и включит кулеры на 100%.")
        self.start_hint = ttk.Label(left, text="", style="Muted.TLabel",
                                    wraplength=340, justify="left")
        self.start_hint.pack(fill="x", pady=(4, 0))

        # ---------------- right dashboard ----------------
        card = Card(right, "Температура компонентов")
        card.pack(fill="x", pady=(0, 8))
        gauge_row = ttk.Frame(card.content, style="Card.TFrame")
        gauge_row.pack()
        self.gauge_cpu = Gauge(gauge_row, "CPU")
        self.gauge_cpu.grid(row=0, column=0, padx=12)
        self.gauge_gpu = Gauge(gauge_row, "GPU")
        self.gauge_gpu.grid(row=0, column=1, padx=12)
        self.temp_detail = ttk.Label(card.content, text="", style="MutedCard.TLabel",
                                     wraplength=760, justify="center")
        self.temp_detail.pack(pady=(6, 0))

        card = Card(right, "История температуры")
        card.pack(fill="x", pady=5)
        self.chart = Sparkline(card.content)
        self.chart.pack(fill="x")

        card = Card(right, "Состояние")
        card.pack(fill="x", pady=5)
        self.stats: Dict[str, ttk.Label] = {}
        stats_grid = ttk.Frame(card.content, style="Card.TFrame")
        stats_grid.pack(fill="x")
        labels = [
            ("Мощность", "power"), ("Энергия", "energy"),
            ("Нагрев сейчас", "intensity"), ("Обороты", "fan"),
            ("Пользователь", "user"), ("Процесс", "process"),
        ]
        for i, (caption, key) in enumerate(labels):
            r, col = divmod(i, 3)
            cell = ttk.Frame(stats_grid, style="Card.TFrame")
            cell.grid(row=r, column=col, sticky="w", padx=(0, 18), pady=4)
            ttk.Label(cell, text=caption, style="MutedCard.TLabel").pack(anchor="w")
            value = ttk.Label(cell, text="—", style="Card.TLabel",
                              font=theme.F_LABEL)
            value.pack(anchor="w")
            self.stats[key] = value

        card = Card(right, "Журнал")
        card.pack(fill="both", expand=True, pady=(8, 0))
        self.log_text = scrolledtext.ScrolledText(
            card.content, height=6, bg=theme.BG_INPUT, fg=theme.FG_MUTED,
            font=theme.F_SMALL, insertbackground=theme.FG, relief="flat",
            borderwidth=0, wrap="word")
        self.log_text.pack(fill="both", expand=True)
        self.log_text.configure(state="disabled")

    def _build_settings_tab(self) -> None:
        tab = self._scrolled_frame(self.tab_settings)
        tab.columnconfigure(0, weight=1)

        card = Card(tab, "Оборудование")
        card.pack(fill="x", padx=12, pady=(10, 6))
        self._entry_row(card.content, "Бэкенд датчиков", "hardware_backend",
                        values=("auto", "lhm_bridge", "lhm", "wmi", "mock"))
        self._entry_row(card.content, "URL LibreHardwareMonitor", "lhm_url")
        self._entry_row(card.content, "Бэкенд GPU", "gpu_backend",
                        values=("auto", "opencl", "torch", "external", "none"))
        self._entry_row(card.content, "Внешняя утилита GPU", "gpu_external_cmd")
        ttk.Label(card.content,
                  text="В комплект встроен мост LibreHardwareMonitor (lhm_bridge.exe) — он "
                       "запускается сам и даёт настоящие температуры, мощности и управление "
                       "кулерами без отдельного окна LHM. Режим auto сначала пробует "
                       "веб-сервер LHM, затем встроенный мост.",
                  style="MutedCard.TLabel", wraplength=800).pack(anchor="w", pady=(8, 0))

        card = Card(tab, "Безопасность и оценка мощности")
        card.pack(fill="x", padx=12, pady=6)
        SliderRow(card.content, "Жёсткий лимит CPU", self.vars["hard_limit_cpu_c"],
                  70, 105, 1, "°C", self.on_config).pack(fill="x", pady=2)
        SliderRow(card.content, "Жёсткий лимит GPU", self.vars["hard_limit_gpu_c"],
                  70, 105, 1, "°C", self.on_config).pack(fill="x", pady=2)
        self._entry_row(card.content, "TDP CPU (Вт)", "cpu_tdp_w", numeric=True)
        self._entry_row(card.content, "TDP GPU (Вт)", "gpu_tdp_w", numeric=True)
        Toggle(card.content, "Восстанавливать кулеры при остановке",
               self.vars["restore_fans_on_stop"], self.on_config).pack(anchor="w", pady=4)
        Toggle(card.content, "Снимать лимит питания CPU при нагреве",
               self.vars["boost_power_plan"], self.on_config).pack(anchor="w", pady=4)
        ttk.Label(card.content, text="Windows может ограничивать процессор (например, 5% — "
                  "тогда нагрев почти не идёт). При нагреве лимит поднимается до 100%, "
                  "после остановки возвращается обратно.",
                  style="MutedCard.TLabel", wraplength=800).pack(anchor="w")
        Toggle(card.content, "Вести файл журнала", self.vars["log_to_file"],
               self.on_config).pack(anchor="w", pady=4)

        card = Card(tab, "Список приоритетных процессов")
        card.pack(fill="x", padx=12, pady=6)
        entry = ttk.Entry(card.content, textvariable=self.vars["protected_processes"])
        entry.pack(fill="x", pady=2)
        entry.bind("<FocusOut>", self.on_config)
        ttk.Label(card.content, text="Через запятую: браузер, видеоплеер, мессенджеры — "
                  "эти процессы всегда получают CPU в первую очередь.",
                  style="MutedCard.TLabel", wraplength=800).pack(anchor="w")

        actions = ttk.Frame(tab)
        actions.pack(fill="x", padx=12, pady=12)
        ttk.Button(actions, text="Сохранить настройки", command=self.on_config).pack(side="left")
        ttk.Button(actions, text="Сбросить счётчик энергии",
                   command=self.controller.reset_energy).pack(side="left", padx=8)

    def _build_help_tab(self) -> None:
        frame = self._scrolled_frame(self.tab_help)
        text = scrolledtext.ScrolledText(
            frame, bg=theme.BG_INPUT, fg=theme.FG, font=theme.F_BODY,
            relief="flat", wrap="word", padx=14, pady=14)
        text.pack(fill="both", expand=True, padx=12, pady=12)
        text.insert("1.0", HELP_TEXT)
        text.configure(state="disabled")

    def _scrollable_column(self, parent, width=None):
        """Outer frame with a vertical scrollbar; returns (outer, inner)."""
        outer = ttk.Frame(parent)
        canvas = tk.Canvas(outer, bg=theme.BG, highlightthickness=0, width=width or 600)
        scroll = ttk.Scrollbar(outer, orient="vertical", command=canvas.yview)
        inner = ttk.Frame(canvas, style="TFrame")
        canvas.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        window_id = canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>",
                   lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        if width:
            canvas.bind("<Configure>",
                        lambda e: canvas.itemconfig(window_id,
                                                    width=max(1, e.width - 16)))
        self._wheel_targets.append((inner, canvas))
        return outer, inner

    def _scrolled_frame(self, parent) -> ttk.Frame:
        outer, inner = self._scrollable_column(parent)
        outer.pack(fill="both", expand=True)
        return inner

    def _bind_wheels(self) -> None:
        """Mouse wheel must work even when the pointer is over a child widget."""
        for inner, canvas in self._wheel_targets:
            def scroll(event, c=canvas):
                c.yview_scroll(int(-event.delta / 120), "units")
                return "break"
            canvas.bind("<MouseWheel>", scroll)
            stack = [inner]
            while stack:
                widget = stack.pop()
                widget.bind("<MouseWheel>", scroll)
                stack.extend(widget.winfo_children())

    def _entry_row(self, parent, caption: str, key: str,
                   values=(), numeric: bool = False) -> None:
        row = ttk.Frame(parent, style="Card.TFrame")
        row.pack(fill="x", pady=2)
        ttk.Label(row, text=caption, style="Card.TLabel", width=30).pack(side="left")
        if values:
            widget = ttk.Combobox(row, textvariable=self.vars[key], values=values,
                                  state="readonly", width=32)
            widget.bind("<<ComboboxSelected>>", self.on_config)
        else:
            widget = ttk.Entry(row, textvariable=self.vars[key], width=34)
            widget.bind("<FocusOut>", self.on_config)
        widget.pack(side="left", fill="x", expand=True)

    # -------------------------------------------------------------- handlers
    def on_config(self, *_args) -> None:
        c = self.config
        c.heat_cpu = self.vars["heat_cpu"].get()
        c.heat_gpu = self.vars["heat_gpu"].get()
        c.base_intensity = self.vars["base_intensity"].get()
        c.target_cpu_c = self.vars["target_cpu_c"].get()
        c.target_gpu_c = self.vars["target_gpu_c"].get()
        c.reserve_cores = int(self.vars["reserve_cores"].get())
        c.max_heater_cores = int(self.vars["max_heater_cores"].get())
        c.fan_mode = self.vars["fan_mode"].get()
        c.fan_min_percent = self.vars["fan_min_percent"].get()
        c.fan_max_percent = self.vars["fan_max_percent"].get()
        c.fan_manual_percent = self.vars["fan_manual_percent"].get()
        c.fan_boost_on_user = self.vars["fan_boost_on_user"].get()
        c.fan_boost_percent = self.vars["fan_boost_percent"].get()
        c.yield_to_user = self.vars["yield_to_user"].get()
        c.user_priority_aggressiveness = (self.vars["user_priority_aggressiveness"].get() / 100.0)
        c.user_idle_threshold_s = self.vars["user_idle_threshold_s"].get()
        c.boost_foreground_process = self.vars["boost_foreground_process"].get()
        c.protected_processes = [p.strip() for p in
                                 self.vars["protected_processes"].get().split(",") if p.strip()]
        c.lhm_url = self.vars["lhm_url"].get()
        c.hardware_backend = self.vars["hardware_backend"].get()
        c.gpu_backend = self.vars["gpu_backend"].get()
        c.gpu_external_cmd = self.vars["gpu_external_cmd"].get()
        c.hard_limit_cpu_c = self.vars["hard_limit_cpu_c"].get()
        c.hard_limit_gpu_c = self.vars["hard_limit_gpu_c"].get()
        c.cpu_tdp_w = self.vars["cpu_tdp_w"].get()
        c.gpu_tdp_w = self.vars["gpu_tdp_w"].get()
        c.restore_fans_on_stop = self.vars["restore_fans_on_stop"].get()
        c.boost_power_plan = self.vars["boost_power_plan"].get()
        c.log_to_file = self.vars["log_to_file"].get()
        c.validate()
        # Reflect clamped values back into the UI.
        self.vars["user_priority_aggressiveness"].set(c.user_priority_aggressiveness * 100.0)
        # Debounce: one disk write / controller update after the user stops moving.
        if self._config_timer is not None:
            try:
                self.root.after_cancel(self._config_timer)
            except ValueError:
                pass
        self._config_timer = self.root.after(350, self._commit_config)

    def _commit_config(self) -> None:
        self._config_timer = None
        self.controller.apply_config(self.config)

    def _preset(self, values) -> None:
        for key, value in values.items():
            if key in self.vars:
                self.vars[key].set(value)
        self.on_config()

    def _on_manual_fan(self) -> None:
        """Dragging the manual-speed slider implies manual fan mode."""
        if str(self.vars["fan_mode"].get()) != "manual":
            self.vars["fan_mode"].set("manual")
        self.on_config()

    def on_toggle(self) -> None:
        if self.controller.running:
            self.controller.stop()
        else:
            self.controller.start()
        self._update_button(self.controller.running)

    def _update_button(self, running: bool) -> None:
        if running:
            self.start_button.configure(text="⏹  ОСТАНОВИТЬ И ОХЛАДИТЬ",
                                        style="Stop.TButton")
            self.start_hint.configure(
                text="Повторное нажатие выключит нагрев и вернёт кулеры в авторежим.")
        else:
            self.start_button.configure(text="🔥  ЗАПУСТИТЬ НАГРЕВ",
                                        style="Start.TButton")
            self.start_hint.configure(
                text="Нагрев начнётся сразу. Пользовательские задачи всегда приоритетнее.")

    # ------------------------------------------------------------- background
    def _start_worker(self) -> None:
        self._worker = threading.Thread(target=self.controller.run_forever,
                                        args=(self._stop_event,), daemon=True,
                                        name="controller")
        self._worker.start()

    def _refresh(self) -> None:
        try:
            snap = self.controller.get_snapshot()
            h, a, ht = snap.hardware, snap.activity, snap.heater
            self.gauge_cpu.set(h.cpu_temp_c, max(100.0, self.config.hard_limit_cpu_c))
            self.gauge_gpu.set(h.gpu_temp_c, max(100.0, self.config.hard_limit_gpu_c))
            self.chart.set(snap.cpu_history, snap.gpu_history)
            plan = self.controller.power_plan
            plan_note = ""
            if plan.engaged and plan.saved_percent() is not None and plan.saved_percent() < 100:
                plan_note = f" | Лимит CPU: {plan.saved_percent()}%→100%"
            self.temp_detail.configure(
                text=("⚠ ОЦЕНКА (реальных датчиков нет) — " if h.estimated else "")
                     + f"Бэкенд: {h.backend_name} | CPU power: {_fmt(h.cpu_power_w)} Вт "
                       f"| GPU power: {_fmt(h.gpu_power_w)} Вт | "
                       f"Кулер: {_fmt(h.fan_rpm)} RPM" + plan_note)
            self.stats["power"].configure(text=f"{snap.power_w:.0f} Вт")
            self.stats["energy"].configure(text=f"{snap.energy_wh:.2f} Вт·ч")
            self.stats["intensity"].configure(
                text=f"{ht.effective_intensity:.0f}%"
                     + (f" ({ht.cpu_workers} ядер)" if ht.cpu_active else ""))
            self.stats["fan"].configure(text=f"{_fmt(ht.fan_percent)}%")
            self.stats["user"].configure(
                text="да" if a.user_active else "нет")
            self.stats["process"].configure(
                text=(a.foreground_name or a.active_processes[0])[:24] if
                (a.foreground_name or a.active_processes) else "—")

            if ht.emergency:
                self.pill.set("АВАРИЯ", theme.DANGER)
                self.explain.configure(
                    text=f"Перегрев ({ht.emergency_reason}). Нагрев остановлен, "
                         "кулеры работают на 100%. Дождитесь остывания.")
            elif not ht.running:
                self.pill.set("ОЖИДАНИЕ", "#3a4759", theme.FG)
                self.explain.configure(
                    text="Печка выключена. Выберите источники и нажмите «Запустить нагрев».")
            elif a.user_active:
                self.pill.set("УСТУПАЕТ ПОЛЬЗОВАТЕЛЮ", theme.WARN, "#1a1204")
                self.explain.configure(
                    text=f"Вы работаете ({a.foreground_name or 'приложение'}). "
                         f"Печка уступает ресурсы: {ht.effective_intensity:.0f}% мощности, "
                         f"кулеры {_fmt(ht.fan_percent)}%.")
            else:
                self.pill.set("ПЕЧКА АКТИВНА", theme.ACCENT)
                self.explain.configure(
                    text=f"Греем {'CPU' if ht.cpu_active else ''}"
                         f"{' + GPU' if ht.gpu_active else ''} до целевой температуры. "
                         f"Мощность {snap.power_w:.0f} Вт, кулеры {_fmt(ht.fan_percent)}%.")
            self.backend_pill.set(f"{h.backend_name} · {len(self.controller.fans)} кул.",
                                  "#26313f", theme.FG_MUTED)

            rpm_values = [r.value for r in h.readings
                          if r.unit == "RPM" and r.value is not None]
            if hasattr(self, "fan_now"):
                if rpm_values:
                    rpm_text = " / ".join(f"{v:.0f}" for v in rpm_values) + " RPM"
                else:
                    rpm_text = "—"
                self.fan_now.configure(
                    text=f"Кулеры: {rpm_text} · задано {_fmt(ht.fan_percent)}% "
                         f"(режим: {self.config.fan_mode})")

            warnings = []
            if h.estimated and not h.ok:
                warnings.append(
                    "Реальные датчики температуры не найдены. Нагрев идёт, но шкалы "
                    "показывают ОЦЕНКУ. Проверьте, что встроенный мост запускается "
                    "(папка vendor/LibreHardwareMonitor) и приложение запущено от администратора.")
            if not h.estimated and h.ok and len(self.controller.fans) == 0:
                warnings.append(
                    "Контроллер вентиляторов не найден (LHM его не видит на этой модели). "
                    "Охлаждением управляет прошивка ноутбука по своей кривой — она сама "
                    "раскрутит кулеры при нагреве.")
            if (ht.running and self.config.heat_gpu and not ht.gpu_active
                    and ht.gpu_backend == "none"):
                warnings.append(
                    "GPU-нагрев не запустился: нет OpenCL/CUDA и внешней утилиты. "
                    "Снимите галочку GPU или установите pyopencl.")
            if warnings:
                self.warn.configure(text="\n".join(warnings))
                if not self._warning_shown:
                    self.warn.pack(fill="x", pady=(0, 8))
                    self._warning_shown = True
            elif self._warning_shown:
                self.warn.pack_forget()
                self._warning_shown = False

            self.status_bar.configure(
                text=f"Время работы: {_uptime(snap.uptime_s)} | Тик: {snap.tick_count} | "
                     f"Источники: CPU {'вкл' if ht.cpu_active else 'выкл'}, "
                     f"GPU {'вкл' if ht.gpu_active else 'выкл'} ({ht.gpu_backend})"
                     + (f" | {h.error}" if h.error else ""))
            self._update_button(ht.running)
            if len(snap.messages) != self._last_log_count:
                self._last_log_count = len(snap.messages)
                self.log_text.configure(state="normal")
                self.log_text.delete("1.0", "end")
                self.log_text.insert("1.0", "\n".join(snap.messages[-40:]))
                self.log_text.configure(state="disabled")
        except Exception:  # keep the UI alive even if a widget update fails
            pass
        self.root.after(350, self._refresh)

    def on_close(self) -> None:
        self._stop_event.set()
        if self._config_timer is not None:
            try:
                self.root.after_cancel(self._config_timer)
            except ValueError:
                pass
            self._commit_config()
        try:
            self.controller.close()
        except Exception:
            pass
        self.controller.log.info("Приложение закрыто пользователем")
        self.root.destroy()


def _fmt(value) -> str:
    return "—" if value is None else f"{value:.0f}"


def _uptime(seconds: float) -> str:
    seconds = int(seconds)
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


HELP_TEXT = """КАК ЭТО РАБОТАЕТ

Любая потребляемая компьютером энергия в итоге превращается в тепло —
КПД превращения в тепло почти 100%. Значит «эффективнее греть» =
«потреблять больше ватт устойчиво, не перегреваясь». Программа держит
комплектующие возле заданной температуры, не давая им троттлить.

ИСТОЧНИКИ ТЕПЛА
• CPU — один процесс на каждое свободное ядро, тяжёлая float64-математика
  (FMA), низкий приоритет и привязка к ядру. Задача — делать тепло, а не
  мешать вам.
• GPU — OpenCL-ядро, CUDA (PyTorch) или внешняя утилита (например FurMark).
  Бэкенд выбирается автоматически; при отсутствии статус отображается в журнале.

УМНЫЕ КУЛЕРЫ
Auto: обороты растут по мере приближения к целевой температуре и дополнительно
при активности пользователя. Manual: фиксированная скорость. Off: вернуть
управление прошивке ноутбука. При перегреве — 100% и аварийный останов нагрева.
На ноутбуках Acer (Nitro/Predator) кулеры управляются через фирменный
WMI-интерфейс AcerGamingFunction — тот же, что у NitroSense. Если модель не
поддерживается, охлаждением управляет прошивка по своей кривой.

ПРИОРИТЕТ ПОЛЬЗОВАТЕЛЯ (п. 4 и 5 ТЗ)
• Часть логических ядер всегда зарезервирована за вашими задачами.
• Воркеры печки работают с пониженным приоритетом.
• Процессы из списка (браузер, видео, мессенджеры) и активное окно получают
  повышенный приоритет, а печка приглушается пропорционально их загрузке.
• При прямом взаимодействии с мышью/клавиатурой нагрев почти полностью
  уступает — браузер и видео не будут тормозить.

ЛИМИТ ПИТАНИЯ ПРОЦЕССОРА
Windows умеет ограничивать CPU настройкой «Максимальное состояние процессора»
(часто 5–50% после «оптимизаций»). Тогда любой нагрев даёт всего несколько
ватт. Программа на время нагрева поднимает лимит до 100%, а после остановки
возвращает исходное значение. Если приложение было закрыто аварийно, лимит
восстановится при следующем запуске.

ДАТЧИКИ И КУЛЕРЫ (ВСТРОЕНО)
В комплект входит мост LibreHardwareMonitor (vendor/LibreHardwareMonitor):
он запускается автоматически и даёт реальные температуры, мощности, загрузку
и обороты. Отдельное окно LibreHardwareMonitor не нужно.
Если нужен внешний LHM по HTTP — включите в нём Remote Web Server (порт 8085)
и выберите бэкенд lhm/auto.

БЕЗОПАСНОСТЬ
Жёсткие лимиты (по умолчанию 95°C CPU / 92°C GPU) вызывают аварийный останов
и 100% обороты. Не используйте устройство на аккумуляторе и не перекрывайте
вентиляционные решётки. Следите за состоянием ноутбука.
"""
