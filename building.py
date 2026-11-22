"""Простая модель отапливаемого здания во вторичном водяном контуре."""

import numpy as np
from scipy.linalg import expm

from basics import Model, Parameter, Timer


class HeatedBuilding(Model):
    """Две температуры: вода системы отопления и помещение.

    Вода в отопительных приборах и трубах считается перемешанной:
    её температура T_w равна температуре обратки. Здание представлено
    одной эффективной теплоёмкостью C_b (воздух, конструкции и обстановка)
    с температурой T_b. Отдельная теплоёмкость металла приборов не учтена.

    Q_heat = K_r * (T_w - T_b)       — передача тепла от воды зданию, Вт;
    Q_loss = K_b * (T_b - T_out)     — потери тепла наружу, Вт;
    m_w * cp * dT_w/dt = G * cp * (T_supply - T_w) - Q_heat;
    C_b * dT_b/dt = Q_heat + Q_internal - Q_loss.

    K_r — суммарная теплопередача отопительных приборов, Вт/К;
    K_b — суммарные теплопотери через ограждения и вентиляцию, Вт/К.
    Коэффициенты постоянные. Гидравлика и транспортное запаздывание
    не моделируются. При нулевом расходе оставшаяся вода продолжает
    обмениваться теплом со зданием. Значения по умолчанию иллюстративные.

    Связи с теплообменником через Parameter.read_path:
    supply_temperature <- HeatExchanger.cold_outlet_temperature;
    HeatExchanger.cold_mass_flow <- Building.mass_flow;
    HeatExchanger.cold_inlet_temperature <- Building.return_temperature.
    """

    def __init__(
        self,
        name: str = "Building",
        parameters: dict[str, Parameter] | None = None,
        timer: Timer | None = None,
    ):
        super().__init__(name=name, timer=timer)

        # Входы вторичного контура: подача (°C) и массовый расход (кг/с).
        self.supply_temperature = Parameter(value=55.0)
        
        # Массовый расход воды в отопительном контуре (кг/с) и его номинальное значение.
        self.mass_flow = Parameter(value=0.5)
        self.mass_flow_nominal = Parameter(value=0.5)
        self.mass_flow_koef = Parameter(value=1)

        # Наружная температура (°C) и внутренние теплопоступления (Вт).
        self.outdoor_temperature = Parameter(value=-10.0)
        self.internal_gains = Parameter(value=0.0)

        # Вода внутри системы отопления: масса (кг) и теплоёмкость (Дж/(кг·К)).
        self.water_mass = Parameter(value=100.0)
        self.specific_heat = Parameter(value=4180.0)

        # Эффективная теплоёмкость здания (Дж/К), теплопередача и потери (Вт/К).
        self.building_capacity = Parameter(value=20000000.0)
        self.radiator_conductance = Parameter(value=600.0)
        self.heat_loss_coefficient = Parameter(value=500.0)

        # Начальные температуры (°C) и выходные мощности (Вт).
        self.return_temperature = Parameter(value=20.0)
        self.room_temperature = Parameter(value=20.0)
        self.water_power = Parameter(value=0.0)
        self.heating_power = Parameter(value=0.0)
        self.heat_loss = Parameter(value=0.0)

        self.__dict__.update(parameters or {})
        self._last_time = self.time

    def calculate(self):
        """Рассчитать обратку, температуру помещения и тепловые мощности.

        Входы постоянны внутри шага. После позднего подключения таймера
        первый вызов фиксирует начальное состояние без интегрирования.
        """
        if self._last_time is None:
            self._last_time = self.time
        dt = self.time - self._last_time
        # Гидравлический расход соответствует текущему сопротивлению уже на t=0.
        self.mass_flow = self.mass_flow_nominal / self.mass_flow_koef**0.5

        if dt > 0:
            water_capacity = self.water_mass * self.specific_heat
            flow_rate = self.mass_flow / self.water_mass
            water_transfer = self.radiator_conductance / water_capacity
            room_transfer = self.radiator_conductance / self.building_capacity
            loss_rate = self.heat_loss_coefficient / self.building_capacity

            # Тепловой баланс: d[T_water, T_room, 1]/dt = A @ [T_water, T_room, 1].
            matrix = np.array([
                [-flow_rate - water_transfer, water_transfer,
                 flow_rate * self.supply_temperature],
                [room_transfer, -room_transfer - loss_rate,
                 loss_rate * self.outdoor_temperature + self.internal_gains / self.building_capacity],
                [0.0, 0.0, 0.0],
            ])
            state = expm(matrix * dt) @ [self.return_temperature, self.room_temperature, 1.0]
            self.return_temperature = float(state[0])
            self.room_temperature = float(state[1])

        self.water_power = self.mass_flow * self.specific_heat * (self.supply_temperature - self.return_temperature)
        self.heating_power = self.radiator_conductance * (self.return_temperature - self.room_temperature)
        self.heat_loss = self.heat_loss_coefficient * (self.room_temperature - self.outdoor_temperature)
        self._last_time = self.time
