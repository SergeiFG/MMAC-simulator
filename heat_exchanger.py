"""Простейшая динамическая модель пластинчатого водяного теплообменника."""

import numpy as np
from scipy.linalg import expm

from basics import Model, Parameter, Timer


class WaterHeatExchanger(Model):
    """Два перемешанных объёма воды; их температуры равны выходным.

    Инерция определяется массами воды. Потери тепла и отдельная
    теплоёмкость пластин не учитываются.

    Q = UA * (T_h - T_c) - тепло, переданное от горячей воды к холодной (Вт)
    m_h * cp * dT_h/dt = G_h * cp * (T_h_in - T_h) - Q
    m_c * cp * dT_c/dt = G_c * cp * (T_c_in - T_c) + Q
    
    Тепловой баланс читается так. 
    m_h, m_c - массы воды (кг), которая помещается в теплообменник
    cp - теплоёмкость воды (Дж/(кг·К))
    G_h, G_c - массовые расходы воды (кг/с), проходящие через теплообменник
    T_h_in, T_c_in - температуры воды на входе (°C) контура (h - горячая=первичный контур, теплосеть; c - холодная = вторичный контур, СО)
    thermal_conductance = UA - коэффициент теплопередачи (Вт/К), который зависит от конструкции теплообменника и свойств воды
    """

    def __init__(
        self,
        name: str = "HeatExchanger",
        parameters: dict[str, Parameter] | None = None,
        timer: Timer | None = None,
    ):
        super().__init__(name=name, timer=timer)

        # Входные температуры (°C) и массовые расходы (кг/с).
        self.hot_inlet_temperature = Parameter(value=80.0)
        self.cold_inlet_temperature = Parameter(value=40.0)
        self.hot_mass_flow = Parameter(value=0.5)
        self.cold_mass_flow = Parameter(value=0.5)

        # Массы воды (кг), теплоёмкость (Дж/(кг·К)) и UA (Вт/К).
        self.hot_water_mass = Parameter(value=10.0)
        self.cold_water_mass = Parameter(value=10.0)
        self.specific_heat = Parameter(value=4180.0)
        self.thermal_conductance = Parameter(value=2000.0)

        # Начальные температуры (°C) и выходные мощности (Вт).
        self.hot_outlet_temperature = Parameter(value=20.0)
        self.cold_outlet_temperature = Parameter(value=20.0)
        self.heat_flow = Parameter(value=0.0)
        self.hot_power = Parameter(value=0.0)
        self.cold_power = Parameter(value=0.0)

        # При необходимости заменить параметры переданными объектами Parameter.
        self.__dict__.update(parameters or {})
        self._last_time = self.time

    def calculate(self):
        """Вычислить температуры и мощности на текущей отметке таймера.

        Входы постоянны внутри шага. После позднего подключения таймера
        первый вызов фиксирует начальное состояние без интегрирования.
        """
        if self._last_time is None:
            self._last_time = self.time
        dt = self.time - self._last_time

        if dt > 0:
            hot_capacity = self.hot_water_mass * self.specific_heat
            cold_capacity = self.cold_water_mass * self.specific_heat
            hot_rate = self.hot_mass_flow / self.hot_water_mass
            cold_rate = self.cold_mass_flow / self.cold_water_mass
            hot_transfer = self.thermal_conductance / hot_capacity
            cold_transfer = self.thermal_conductance / cold_capacity

            # Тепловой баланс в виде d[T_h, T_c, 1]/dt = A @ [T_h, T_c, 1].
            matrix = np.array([
                [-hot_rate - hot_transfer, hot_transfer, hot_rate * self.hot_inlet_temperature],
                [cold_transfer, -cold_rate - cold_transfer, cold_rate * self.cold_inlet_temperature],
                [0.0, 0.0, 0.0],
            ])
            state = expm(matrix * dt) @ [self.hot_outlet_temperature, self.cold_outlet_temperature, 1.0]
            self.hot_outlet_temperature = float(state[0])
            self.cold_outlet_temperature = float(state[1])

        self.heat_flow = self.thermal_conductance * (self.hot_outlet_temperature - self.cold_outlet_temperature)
        self.hot_power = self.hot_mass_flow * self.specific_heat * (self.hot_inlet_temperature - self.hot_outlet_temperature)
        self.cold_power = self.cold_mass_flow * self.specific_heat * (self.cold_outlet_temperature - self.cold_inlet_temperature)
        self._last_time = self.time
