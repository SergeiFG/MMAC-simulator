"""Простая модель регулирующего клапана первичного водяного контура."""

from math import sqrt

from basics import Model, Parameter, Timer


class WaterControlValve(Model):
    """Клапан с линейной зависимостью проходного сечения от открытия.

    dx/dt = sign(u - x) / T  — постоянная скорость до достижения задания;
    A = A_max * x            — проходное сечение, м²;
    G = mu * A * sqrt(2 * rho * dp) — массовый расход, кг/с.

    u — задание, x — фактическое открытие (0..1), T — время полного хода (с).
    При достижении задания привод останавливается. Перепад dp задан
    непосредственно на клапане, а не на всём первичном контуре.
    Гидравлика считается мгновенной; сопротивление теплообменника,
    кавитация, протечка закрытого клапана и обратный поток не учитываются.
    При dp <= 0 расход принят равным нулю.
    """

    def __init__(
        self,
        name: str = "ControlValve",
        parameters: dict[str, Parameter] | None = None,
        timer: Timer | None = None,
    ):
        super().__init__(name=name, timer=timer)

        # Входы: требуемое открытие (0..1) и перепад давления на клапане (Па).
        self.command = Parameter(value=0.0)
        self.pressure_drop = Parameter(value=100000.0)

        # Максимальное сечение (м²), коэффициент расхода и плотность воды (кг/м³).
        self.max_area = Parameter(value=0.0001)
        self.discharge_coefficient = Parameter(value=0.7)
        self.water_density = Parameter(value=1000.0)

        # Время хода от 0 до 100% (с); 0 означает мгновенное перемещение.
        self.full_travel_time = Parameter(value=120.0)

        # Начальное открытие (0..1) и выходы: сечение (м²), расход (кг/с).
        self.opening = Parameter(value=0.0)
        self.area = Parameter(value=0.0)
        self.mass_flow = Parameter(value=0.0)

        self.__dict__.update(parameters or {})
        self._last_time = self.time

    def calculate(self):
        """Рассчитать открытие, сечение и расход на текущей отметке Timer.

        Задание постоянно внутри шага. После позднего подключения таймера
        первый вызов фиксирует начальную отметку без продвижения динамики.
        """
        if self._last_time is None:
            self._last_time = self.time
        dt = self.time - self._last_time

        command = min(1.0, max(0.0, self.command))
        if self.full_travel_time == 0:
            self.opening = command
        elif dt > 0:
            max_change = dt / self.full_travel_time
            error = command - self.opening
            if abs(error) <= max_change:
                self.opening = command
            else:
                self.opening += max_change if error > 0 else -max_change

        self.opening = min(1.0, max(0.0, self.opening))
        self.area = self.max_area * self.opening
        self.mass_flow = self.discharge_coefficient * self.area * sqrt(
            2 * self.water_density * max(0.0, self.pressure_drop)
        )
        self._last_time = self.time
