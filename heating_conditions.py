"""Возмущения для небольшого ИТП и погодозависимое задание температуры подачи СО.

Профиль погоды описывает ноябрьское похолодание и оттепель в Московском регионе.
Ориентиры для магистрали — 85 °C при 0 °C снаружи и 111 °C при −10 °C
(https://www.moek.ru/d/textpage/3c/316/otchet-ob-ustojchivom-razvitii-moehk-2022.pdf).
Для входа ИТП принимаем температуру по графику ТС при текущей погоде сценария.
ТС — первичный контур теплосети, СО — вторичный контур системы отопления,
ТО — теплообменник между ними. Время Timer измеряется в секундах.
"""

from bisect import bisect_right
from dataclasses import dataclass
from math import isfinite

from basics import Model, Parameter, Timer


@dataclass(frozen=True)
class Curve:
    """Ломаная по парам (x, y). За концами удерживает крайнее значение.

    Для суточного расписания задайте period=24 и точки от 0 до 24 часов.
    Одна точка задаёт постоянное значение.
    """

    points: tuple[tuple[float, float], ...]  # Узлы в порядке возрастания x
    period: float | None = None  # Период в единицах x. None задаёт однократный график.

    def __post_init__(self):
        points = tuple((float(x), float(y)) for x, y in self.points)
        if not points or not all(isfinite(x) and isfinite(y) for x, y in points):
            raise ValueError("Графику нужны точки с конечными координатами.")
        if any(a[0] >= b[0] for a, b in zip(points, points[1:])):
            raise ValueError("Координаты x должны строго возрастать.")
        if self.period is not None and (
            not isfinite(self.period) or self.period <= 0
            or points[0][0] != 0 or points[-1][0] != self.period
        ):
            raise ValueError("Периодический график должен охватывать интервал от 0 до period.")
        # Сохраняем неизменяемую копию узлов, даже если при создании передали список.
        object.__setattr__(self, "points", points)

    def __call__(self, x: float) -> float:
        if self.period is not None:
            x %= self.period  # В начале нового периода возвращаемся к первому узлу.
        # i указывает на первый узел правее x. Соседние узлы задают отрезок интерполяции.
        i = bisect_right(self.points, x, key=lambda point: point[0])
        if i == 0:
            return self.points[0][1]
        if i == len(self.points):
            return self.points[-1][1]
        x0, y0 = self.points[i - 1]
        x1, y1 = self.points[i]
        return y0 + (y1 - y0) * (x - x0) / (x1 - x0)


@dataclass(frozen=True)
class AutumnScenario:
    """Синтетическая рабочая неделя. Час 0 — полночь понедельника по Москве.

    Графики задаются при создании сценария. Для постоянного сопротивления СО
    на уровне номинального передайте resistance_factor=Curve(((0, 1),)).
    У flow_transfer аргументом служит относительный расход, у network_curve —
    температура. Остальные графики привязаны ко времени.
    """

    # Часы от начала опыта → °C. Сначала мягко, затем похолодание и оттепель.
    outdoor: Curve = Curve(((0, 3), (6, 1), (15, 6), (24, 3), (30, 2), (39, 6),
                            (48, 1), (54, -2), (63, 2), (72, -1), (78, -4),
                            (87, 0), (96, -2), (102, -3), (111, 3), (120, 2)))
    # Часы местных суток → доля номинальных теплопоступлений от людей и техники.
    gains_factor: Curve = Curve(((0, 0.3), (7, 0.3), (9, 1.8), (17, 1.8),
                                 (19, 0.3), (24, 0.3)), period=24)
    # Часы опыта → множитель общих теплопотерь. Усиленный воздухообмен на 3–4-е сутки.
    loss_factor: Curve = Curve(((0, 1), (51, 1), (53, 1.18), (79, 1.18), (82, 1)))
    # Часы опыта → относительное гидросопротивление СО при частичном закрытии ветвей.
    resistance_factor: Curve = Curve(((0, 1), (30, 1), (32, 2.25), (46, 2.25),
                                      (48, 1), (100, 1), (102, 2.25), (114, 2.25), (116, 1)))
    # Часы опыта → состояние поверхности ТО. Например, ((0, 0.85),) для отдельного
    # опыта с уже загрязнённым аппаратом. По умолчанию поверхность чистая.
    exchanger_factor: Curve = Curve(((0, 1),))
    # G_со / G_ном → доля номинальной теплопередачи ТО. Принятая характеристика
    # для циркулирующей воды в рабочем диапазоне расходов.
    flow_transfer: Curve = Curve(((2 / 3, 0.85), (1, 1)))
    # Текущая наружная температура → подача ТС, °C. Ориентир — московская
    # магистраль (отчёт МОЭК за 2022 г.). Подменяется графиком конкретного ввода.
    network_curve: Curve = Curve(((-10, 111), (0, 85), (5, 75), (10, 75)))

    def __post_init__(self):
        for curve in (self.resistance_factor, self.loss_factor,
                      self.exchanger_factor, self.flow_transfer):
            if any(y <= 0 for _, y in curve.points):
                raise ValueError("Множители сопротивления, потерь и теплопередачи должны быть положительными.")


class HeatingDisturbances(Model):
    """Формирует входы здания, теплообменника и погодозависимого регулятора.

    scenario хранит графики эксперимента. Числовые сигналы объявлены как Parameter,
    поэтому Model.advance() записывает их значения в историю на каждом шаге.
    """

    def __init__(
        self,
        name: str = "Disturbances",
        parameters: dict[str, Parameter] | None = None,
        timer: Timer | None = None,
        scenario: AutumnScenario = AutumnScenario(),
    ):
        super().__init__(name=name, timer=timer)
        self.scenario = scenario
        # Номиналы из конфигурации объекта. При множителях 1 получаем эти значения.
        self.nominal_gains = Parameter(value=1000.0)        # Тепло от людей и техники, Вт
        self.nominal_heat_loss = Parameter(value=500.0)     # Потери здания на 1 °C разности температур, Вт/К
        self.nominal_conductance = Parameter(value=2000.0)  # Теплопередача чистого ТО при номинальном расходе, Вт/К

        # Графики первичной подачи и уставки СО используют одну наружную температуру.
        self.outdoor_temperature = Parameter()          # Наружный воздух для здания и регулятора СО, °C
        self.network_supply_temperature = Parameter()   # Температура воды на первичном входе ТО, °C

        self.internal_gains = Parameter()         # Текущие внутренние теплопоступления в здание, Вт
        self.heat_loss_coefficient = Parameter()  # Коэффициент потерь через ограждения и вентиляцию, Вт/К
        self.mass_flow_koef = Parameter()         # Отношение сопротивления СО к номинальному, безразмерное
        self.thermal_conductance = Parameter()    # Эффективная теплопередача ТО в текущем режиме, Вт/К
        self.__dict__.update(parameters or {})

    def calculate(self):
        """Рассчитать возмущения на текущей отметке Timer."""
        hour = self.time / 3600
        scenario = self.scenario
        self.outdoor_temperature = scenario.outdoor(hour)
        self.network_supply_temperature = scenario.network_curve(self.outdoor_temperature)

        self.internal_gains = self.nominal_gains * scenario.gains_factor(hour)
        self.heat_loss_coefficient = self.nominal_heat_loss * scenario.loss_factor(hour)
        self.mass_flow_koef = scenario.resistance_factor(hour)
        # При постоянном перепаде G/G_ном = 1/sqrt(k_R), как в HeatedBuilding:
        # k_R = 2,25 даёт 2/3 расхода и по штатному графику 85 % теплопередачи ТО.
        flow_ratio = self.mass_flow_koef ** -0.5
        self.thermal_conductance = (
            self.nominal_conductance * scenario.exchanger_factor(hour) * scenario.flow_transfer(flow_ratio)
        )


# T_наруж → T_подачи СО, °C. Баланс здания при +20 °C, внутренних 1 кВт
# и G=0,5 кг/с даёт T_подачи ≈ 42,5 − 1,25*T_наруж. За границами — ограничение.
HEATING_CURVE = Curve(((-20, 67.5), (-10, 55), (0, 42.5), (10, 30)))


class WeatherCompensator(Model):
    """Формирует уставку ПИД-регулятора по наружному датчику и графику СО."""

    def __init__(
        self,
        name: str = "Weather",
        parameters: dict[str, Parameter] | None = None,
        timer: Timer | None = None,
        curve: Curve = HEATING_CURVE,
    ):
        super().__init__(name=name, timer=timer)
        self.curve = curve  # Отопительный график здания (T наружного воздуха → T подачи СО)
        self.outdoor_temperature = Parameter(value=0.0)  # Вход от наружного датчика, °C
        self.setpoint = Parameter()  # Выход на уставку локального ПИД-регулятора подачи, °C
        self.__dict__.update(parameters or {})

    def calculate(self):
        self.setpoint = self.curve(self.outdoor_temperature)
