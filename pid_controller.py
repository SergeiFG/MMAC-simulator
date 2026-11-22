"""Локальный ПИД-регулятор температуры подачи вторичного контура."""

from basics import Model, Parameter, Timer


class ValvePIDController(Model):
    """Задание открытия клапана по температуре выхода теплообменника.

    e = setpoint - temperature;
    P = kp * e;
    I[k] = I[k-1] + ki * e * dt (с защитой от насыщения);
    D = -kd * (temperature[k] - temperature[k-1]) / dt;
    output = clip(P + I + D, 0, 1).

    Положительные коэффициенты соответствуют нагреву: увеличение открытия
    клапана повышает температуру выхода вторичного контура. D вычисляется
    по измерению без фильтра, чтобы исключить дифференциальный удар уставки.
    Интеграл хранит уже взвешенный вклад I в выход, а не сумму ошибки.
    Защита ограничивает накопление I при насыщении команды 0..1;
    ограничение скорости самого привода здесь отдельно не учитывается.
    Коэффициенты по умолчанию начальные, для конкретного объекта нужна настройка.

    Связи через Parameter.read_path:
    temperature <- HeatExchanger.cold_outlet_temperature;
    ControlValve.command <- Controller.output.
    """

    def __init__(
        self,
        name: str = "Controller",
        parameters: dict[str, Parameter] | None = None,
        timer: Timer | None = None,
    ):
        super().__init__(name=name, timer=timer)

        # Уставка и измеренная температура выхода вторичного контура (°C).
        self.setpoint = Parameter(value=55.0)
        self.temperature = Parameter(value=20.0)

        # Параллельная форма ПИД: kp (1/К), ki (1/(К·с)), kd (с/К).
        self.kp = Parameter(value=0.05)
        self.ki = Parameter(value=0.0005)
        self.kd = Parameter(value=0.1)

        # Ошибка (К), составляющие регулятора и команда открытия (0..1).
        self.error = Parameter(value=0.0)
        self.proportional = Parameter(value=0.0)
        self.integral = Parameter(value=0.0)
        self.derivative = Parameter(value=0.0)
        self.output = Parameter(value=0.0)

        self.__dict__.update(parameters or {})
        self._last_time = self.time
        self._last_temperature = None

    def calculate(self):
        """Рассчитать команду клапану; запись выполняет Model.advance().

        Первый замер задаёт начальную точку для производной.
        Повторный вызов на той же отметке не продвигает I и D.
        """
        if self._last_time is None:
            self._last_time = self.time
        if self._last_temperature is None:
            self._last_temperature = self.temperature
        dt = self.time - self._last_time

        self.error = self.setpoint - self.temperature
        self.proportional = self.kp * self.error

        if dt > 0:
            self.derivative = -self.kd * (self.temperature - self._last_temperature) / dt
            increment = self.ki * self.error * dt
            unconstrained = self.proportional + self.integral + self.derivative

            # Интегрируем до границы выхода; за границей разрешаем только
            # изменение I, возвращающее команду в диапазон 0..1.
            if increment > 0:
                self.integral += min(increment, max(0.0, 1.0 - unconstrained))
            elif increment < 0:
                self.integral += max(increment, min(0.0, -unconstrained))

            self._last_temperature = self.temperature

        self.output = min(1.0, max(0.0, self.proportional + self.integral + self.derivative))
        self._last_time = self.time
