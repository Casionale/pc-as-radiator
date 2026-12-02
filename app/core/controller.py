"""Main control loop: heating, fan management, user-priority arbitration and safety."""

from __future__ import annotations

import os
import threading
import time
from typing import List, Optional

from .. import __version__
from ..config import Config
from ..heating.cpu import CpuHeater
from ..heating.gpu import GpuHeater
from ..hardware.base import HardwareBackend
from ..hardware.factory import create_backend
from ..hardware.mock import MockBackend
from ..logging_setup import get_logger
from .activity import WindowsActivityMonitor
from .power import PowerEstimator
from .power_plan import ProcessorPowerPlan
from .safety import SafetyGuard
from .state import (ActivitySnapshot, AppSnapshot, HardwareSnapshot, HeaterState)


class HeaterController:
    """Owns all background work; the GUI only calls start/stop/tick/get_snapshot."""

    def __init__(self, config: Config) -> None:
        self.config = config
        self.log = get_logger()
        self.lock = threading.RLock()

        self.backend: HardwareBackend = create_backend(config)
        self._backend_choice = config.hardware_backend
        self.fans: List[str] = []
        try:
            self.fans = self.backend.discover_fans()
        except Exception:  # noqa: BLE001
            self.fans = []

        self.activity_monitor = WindowsActivityMonitor(config, os.cpu_count() or 4)
        self.safety = SafetyGuard(config)
        self.power = PowerEstimator(config)
        try:
            ProcessorPowerPlan.restore_stale_backup()
        except Exception:  # noqa: BLE001
            pass
        self.power_plan = ProcessorPowerPlan(config.boost_power_plan)
        self.cpu_heater = CpuHeater(config)
        self.gpu_heater = GpuHeater(config)

        self.running = False
        self._start_time: Optional[float] = None
        self._last_fan_percent: Optional[float] = None
        self._fan_reset_done = False
        self._cpu_eff = 0.0
        self._gpu_eff = 0.0
        self._ticks = 0
        self._budgets = {"cpu": 100.0, "gpu": 100.0}
        self._hot_ticks = {"cpu": 0, "gpu": 0}
        self._cool_ticks = {"cpu": 0, "gpu": 0}
        self._last_temp = {"cpu": None, "gpu": None}
        self._cpu_temp_smooth: List[float] = []
        self._gpu_temp_smooth: List[float] = []
        self._cpu_history: List[float] = []
        self._gpu_history: List[float] = []
        self._messages: List[str] = []

        self.log.info("PC as Radiator v%s запущен; бэкенд: %s; кулеров: %d",
                      __version__, self.backend.name, len(self.fans))

    # ---------------------------------------------------------------- public
    def start(self) -> bool:
        with self.lock:
            if self.running:
                return True
            self.safety.manual_reset()
            self._budgets = {"cpu": 100.0, "gpu": 100.0}
            self._hot_ticks = {"cpu": 0, "gpu": 0}
            self._cool_ticks = {"cpu": 0, "gpu": 0}
            self._last_temp = {"cpu": None, "gpu": None}
            if self.config.heat_cpu:
                self._engage_power_plan()
            started_any = False
            if self.config.heat_cpu:
                started_any |= self.cpu_heater.start(self.config.base_intensity)
            if self.config.heat_gpu:
                started_any |= self.gpu_heater.start(self.config.base_intensity)
            self.running = True
            self._start_time = time.monotonic()
            self._fan_reset_done = False
            self._say(f"Режим «печка» включён (CPU={self.config.heat_cpu}, "
                      f"GPU={self.config.heat_gpu})")
            if not started_any and (self.config.heat_cpu or self.config.heat_gpu):
                self._say("Внимание: ни один источник тепла не запустился")
            return True

    def stop(self) -> None:
        with self.lock:
            if not self.running:
                return
            self.cpu_heater.stop()
            self.gpu_heater.stop()
            self.activity_monitor.release_boosts()
            self._restore_power_plan()
            self.running = False
            self._cpu_eff = 0.0
            self._gpu_eff = 0.0
            self._last_fan_percent = None
            self._restore_fans()
            self._say("Режим «печка» выключен, кулеры восстановлены")

    def tick(self) -> None:
        """One control cycle. Slow hardware I/O never holds the GUI snapshot lock."""
        if getattr(self, "_pending_backend", None) and \
                self._pending_backend != self._backend_choice:
            self._swap_backend(self.config)
        self._tick_unlocked()

    def run_forever(self, stop_event: threading.Event) -> None:
        self.log.info("Контроллер запущен (шаг %.1f с)", self.config.tick_interval_s)
        while not stop_event.is_set():
            try:
                self.tick()
            except Exception as exc:  # noqa: BLE001
                self.log.exception("Ошибка в цикле управления: %s", exc)
            stop_event.wait(max(0.25, self.config.tick_interval_s))

    def get_snapshot(self) -> AppSnapshot:
        with self.lock:
            snap = AppSnapshot()
            snap.hardware = HardwareSnapshot(**vars(self._last_hw)) \
                if hasattr(self, "_last_hw") else HardwareSnapshot()
            snap.activity = ActivitySnapshot(**vars(self._last_activity)) \
                if hasattr(self, "_last_activity") else ActivitySnapshot()
            snap.heater = HeaterState(
                running=self.running,
                cpu_active=self.cpu_heater.active,
                gpu_active=self.gpu_heater.active,
                cpu_workers=self.cpu_heater.workers,
                gpu_backend=self.gpu_heater.backend or "none",
                requested_intensity=self.config.base_intensity,
                effective_intensity=max(self._cpu_eff, self._gpu_eff),
                fan_percent=self._last_fan_percent,
                emergency=self.safety.latched,
                emergency_reason=self.safety.reason,
            )
            snap.power_w = self._last_power
            snap.energy_wh = self.power.energy_wh
            snap.uptime_s = time.monotonic() - self._start_time if self._start_time else 0.0
            snap.tick_count = self._ticks
            snap.cpu_history = list(self._cpu_history)
            snap.gpu_history = list(self._gpu_history)
            snap.messages = list(self._messages)
            return snap

    def apply_config(self, config: Config) -> None:
        with self.lock:
            self.config = config
            config.save()
            self.activity_monitor.config = config
            self.cpu_heater.config = config
            self.gpu_heater.config = config
            self.power.config = config
            self.safety.config = config
            self.power_plan.enabled = config.boost_power_plan
            if not config.boost_power_plan:
                self.power_plan.restore()
            # Defer potentially slow backend creation to the controller thread.
            self._pending_backend = config.hardware_backend
            if isinstance(self.backend, MockBackend):
                self.backend.config = config
            self.log.info("Настройки применены")

    def reset_energy(self) -> None:
        with self.lock:
            self.power.reset_energy()
            self._say("Счётчик энергии сброшен")

    def close(self) -> None:
        self.stop()
        if self.power_plan.engaged:
            self.power_plan.restore()
        try:
            self.backend.close()
        except Exception:  # noqa: BLE001
            pass

    # --------------------------------------------------------------- private
    def _swap_backend(self, config: Config) -> None:
        """Runs in the controller thread only."""
        try:
            self.backend.close()
        except Exception:  # noqa: BLE001
            pass
        self.backend = create_backend(config)
        self._backend_choice = config.hardware_backend
        self._pending_backend = None
        try:
            self.fans = self.backend.discover_fans()
        except Exception:  # noqa: BLE001
            self.fans = []
        self._say(f"Бэкенд датчиков: {self.backend.name}, кулеров: {len(self.fans)}")

    def _tick_unlocked(self) -> None:
        self._ticks += 1
        hw = self._read_hardware()
        activity = self.activity_monitor.snapshot()
        # Safety works on the raw (instantaneous) readings.
        decision = self.safety.evaluate(hw)

        # Tctl/Tdie exposes short per-core spikes; average them for control and
        # for the dashboard so the heater holds a steady temperature.
        hw.cpu_temp_c = self._smooth(self._cpu_temp_smooth, hw.cpu_temp_c)
        hw.gpu_temp_c = self._smooth(self._gpu_temp_smooth, hw.gpu_temp_c)

        if decision.emergency and not self._was_emergency:
            self._say(f"АВАРИЯ: {decision.reason} — нагрев остановлен, кулеры на 100%")
            self.log.error("Thermal emergency: %s", decision.reason)
        self._was_emergency = decision.emergency

        # --- user priority: boost protected apps before throttling the heater
        if self.running and not decision.emergency:
            if activity.user_active and self.config.boost_foreground_process:
                self.activity_monitor.boost_foreground()
            elif activity.idle_s > self.config.user_idle_threshold_s * 2:
                self.activity_monitor.release_boosts()

        cpu_eff, gpu_eff = self._effective_intensities(hw, activity, decision.emergency)
        self._cpu_eff, self._gpu_eff = cpu_eff, gpu_eff

        # Without real sensors the dashboard would look dead. Provide a clearly
        # labelled estimate derived from the actual applied load.
        if hw.cpu_temp_c is None:
            hw.cpu_temp_c = round(33.0 + 0.52 * cpu_eff + 4.0, 1)
            hw.estimated = True
        if hw.gpu_temp_c is None and gpu_eff > 0:
            hw.gpu_temp_c = round(31.0 + 0.58 * gpu_eff + 4.0, 1)
            hw.estimated = True

        self._apply_heat(cpu_eff, gpu_eff)
        self._apply_fans(hw, activity, decision)

        estimate = self.power.estimate(hw, cpu_eff, gpu_eff)
        # Publish a consistent snapshot with a very short lock hold.
        with self.lock:
            self._last_hw = hw
            self._last_activity = activity
            self._last_power = estimate.total_w
            if hw.cpu_temp_c is not None:
                self._cpu_history.append(hw.cpu_temp_c)
            if hw.gpu_temp_c is not None:
                self._gpu_history.append(hw.gpu_temp_c)
            del self._cpu_history[:-120]
            del self._gpu_history[:-120]

    def _read_hardware(self) -> HardwareSnapshot:
        if isinstance(self.backend, MockBackend):
            self.backend.set_load(self._cpu_eff, self._gpu_eff)
        try:
            return self.backend.read()
        except Exception as exc:  # noqa: BLE001
            self.log.warning("Ошибка чтения датчиков: %s", exc)
            return HardwareSnapshot(backend_name=self.backend.name,
                                    error=str(exc), ok=False)

    def _effective_intensities(self, hw: HardwareSnapshot, activity: ActivitySnapshot,
                               emergency: bool):
        if not self.running or emergency:
            return 0.0, 0.0

        pressure = max(activity.user_cpu_fraction, activity.foreground_cpu_fraction)
        user_factor = 1.0
        if self.config.yield_to_user and activity.user_active:
            ratio = pressure / max(0.01, self.config.user_load_threshold)
            ratio = max(0.0, min(1.0, ratio))
            user_factor = 1.0 - self.config.user_priority_aggressiveness * ratio
            # Direct interaction: give nearly all CPU to the user.
            if activity.idle_s < 1.5 and pressure >= self.config.user_load_threshold:
                user_factor *= 0.15
            if user_factor < 0.05:
                self._say_once("yield", "Пользователь активен — печка приглушена")

        cpu = self._component_intensity("cpu", self.config.heat_cpu,
                                        self.config.base_intensity, hw.cpu_temp_c,
                                        self.config.target_cpu_c,
                                        self.config.hard_limit_cpu_c, user_factor)
        gpu = self._component_intensity("gpu", self.config.heat_gpu,
                                        self.config.base_intensity, hw.gpu_temp_c,
                                        self.config.target_gpu_c,
                                        self.config.hard_limit_gpu_c, user_factor)
        return cpu, gpu

    def _component_intensity(self, name: str, enabled: bool, base: float,
                             temp: Optional[float], target: float, hard_limit: float,
                             user_factor: float) -> float:
        if not enabled:
            return 0.0
        if temp is None:
            # No sensor -> no thermal feedback. Stay conservative.
            self._say_once(f"no_temp_{name}",
                           f"Нет датчика температуры {name.upper()} — нагрев ограничен 70%")
            return round(max(0.0, min(100.0, base * 0.7 * user_factor)), 1)

        # Integral (thermostat) control: the load budget keeps changing until the
        # temperature reaches the target, so steady-state offset is impossible.
        budget = self._budgets.get(name, 100.0)

        last = self._last_temp.get(name)
        trend = (temp - last) if last is not None else 0.0
        self._last_temp[name] = temp

        # Predict a couple of seconds ahead so the loop starts easing off before
        # the temperature actually overshoots.
        predicted = temp + max(-2.0, min(2.0, trend)) * 2.0
        error = target - predicted    # positive = too cold, negative = too hot

        if error < -1.5:               # above target: shed load
            step = min(12.0, 1.4 * (-error - 1.5))
            if trend < -0.3:           # already cooling down -> do not overshoot
                step *= 0.3
            budget -= step
        elif error > 2.0:              # below target: add load
            step = min(5.0, 0.5 * (error - 2.0))
            if trend > 0.3:            # already warming up -> ease off
                step *= 0.3
            budget += step
        # inside the dead band (±1.5..2 °C) the budget is held

        if temp >= hard_limit - 1.0:   # pre-emptive safety
            budget = 0.0

        budget = max(0.0, min(100.0, budget))
        self._budgets[name] = budget

        # If we already cut the load completely and the temperature stays above
        # target, explain why (shared cooling, GPU load, ventilation).
        if budget <= 0.5 and temp > target + 3.0:
            self._hot_ticks[name] = self._hot_ticks.get(name, 0) + 1
            if self._hot_ticks[name] == 15:
                self._say_once(
                    f"{name}_target_unreachable",
                    f"{name.upper()}: {temp:.0f}°C при цели {target:.0f}°C даже без нагрузки. "
                    "Общая теплоотдача не позволяет — снизьте цель, отключите второй "
                    "источник тепла или проверьте вентиляцию.")
        else:
            self._hot_ticks[name] = 0

        intensity = budget * (base / 100.0) * max(0.0, min(1.0, user_factor))

        # GPU that stays far below target at full load is simply at its power cap.
        if name == "gpu" and intensity >= 99.0 and temp < target - 15.0:
            self._cool_ticks[name] = self._cool_ticks.get(name, 0) + 1
            if self._cool_ticks[name] == 30:
                self._say_once(
                    "gpu_power_cap",
                    f"GPU: {temp:.0f}°C при цели {target:.0f}°C — видеокарта уже на пределе "
                    "мощности, сильнее её не нагрузить. Это нормально для ноутбука.")
        else:
            self._cool_ticks[name] = 0

        return round(max(0.0, min(100.0, intensity)), 1)

    @staticmethod
    def _smooth(history: List[float], value: Optional[float]) -> Optional[float]:
        if value is None:
            return None
        history.append(float(value))
        del history[:-4]
        return round(sum(history) / len(history), 1)

    def _apply_heat(self, cpu_eff: float, gpu_eff: float) -> None:
        if self.config.heat_cpu:
            if cpu_eff > 0 or self.cpu_heater.active:
                if not self.cpu_heater.active:
                    if not self.cpu_heater.start(cpu_eff):
                        self._say_once("cpu_fail",
                                       f"CPU-нагрев недоступен: {self.cpu_heater.last_error}")
                else:
                    self.cpu_heater.set_intensity(cpu_eff)
        elif self.cpu_heater.active:
            self.cpu_heater.stop()

        if self.config.heat_gpu:
            if gpu_eff > 0 or self.gpu_heater.active:
                if not self.gpu_heater.active:
                    if not self.gpu_heater.start(gpu_eff):
                        self._say_once("gpu_fail",
                                       f"GPU-нагрев недоступен: {self.gpu_heater.last_error}")
                else:
                    self.gpu_heater.set_intensity(gpu_eff)
        elif self.gpu_heater.active:
            self.gpu_heater.stop()

    def _apply_fans(self, hw: HardwareSnapshot, activity: ActivitySnapshot,
                    decision) -> None:
        if not self.fans:
            return
        if decision.emergency:
            target = decision.fan_override_percent or 100.0
        elif self.config.fan_mode == "off":
            if not self._fan_reset_done:
                try:
                    self.backend.reset_fans(self.fans)
                except Exception:  # noqa: BLE001
                    pass
                self._fan_reset_done = True
                self._last_fan_percent = None
                self._say("Кулеры переведены в режим «Авто» прошивки")
            return
        elif self.config.fan_mode == "manual":
            target = self.config.fan_manual_percent
        else:
            temps = []
            if hw.cpu_temp_c is not None:
                temps.append((hw.cpu_temp_c, self.config.target_cpu_c))
            if hw.gpu_temp_c is not None:
                temps.append((hw.gpu_temp_c, self.config.target_gpu_c))
            if not temps:
                target = self.config.fan_min_percent
            else:
                deviation = max((t - (limit - 12.0)) / 18.0 for t, limit in temps)
                deviation = max(0.0, min(1.0, deviation))
                target = (self.config.fan_min_percent
                          + deviation * (self.config.fan_max_percent
                                         - self.config.fan_min_percent))
            if (self.config.fan_boost_on_user and activity.user_active
                    and self.running and not decision.emergency):
                target += self.config.fan_boost_percent
            target = max(self.config.fan_min_percent,
                         min(self.config.fan_max_percent, target))

        target = max(0.0, min(100.0, target))
        smooth = self.config.fan_mode != "manual"
        if smooth and self._last_fan_percent is not None:
            target = self._last_fan_percent * 0.6 + target * 0.4
        self._last_fan_percent = round(target, 1)
        self._fan_reset_done = False
        try:
            self.backend.apply_fans({fan: target for fan in self.fans})
        except Exception as exc:  # noqa: BLE001
            self._say_once("fan_fail", f"Не удалось задать обороты: {exc}")

    def _restore_fans(self) -> None:
        if not self.config.restore_fans_on_stop:
            return
        try:
            self.backend.reset_fans(self.fans)
        except Exception:  # noqa: BLE001
            pass

    def _engage_power_plan(self) -> None:
        if not self.config.boost_power_plan:
            return
        if self.power_plan.engage():
            saved = self.power_plan.saved_percent()
            if saved is not None and saved < 100:
                self._say(f"Лимит питания CPU был {saved}% — поднят до 100% на время нагрева")
        else:
            self._say_once("power_plan",
                           "Не удалось снять лимит питания CPU — нагрев может быть слабым")

    def _restore_power_plan(self) -> None:
        saved = self.power_plan.saved_percent()
        was_engaged = self.power_plan.engaged
        self.power_plan.restore()
        if was_engaged and saved is not None:
            self.log.info("Лимит питания CPU восстановлен (%s%%)", saved)

    def _say(self, message: str) -> None:
        with self.lock:
            self._messages.append(message)
            del self._messages[:-25]
        self.log.info(message)

    def _say_once(self, key: str, message: str) -> None:
        if not hasattr(self, "_said_once"):
            self._said_once = set()
        if key in self._said_once:
            return
        self._said_once.add(key)
        self._say(message)

    # initial values used before the first tick
    _last_hw = HardwareSnapshot()
    _last_activity = ActivitySnapshot()
    _last_power = 0.0
    _was_emergency = False
