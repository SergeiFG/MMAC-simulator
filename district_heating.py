"""Первичный контур теплосети с идеальным регулятором перепада давления."""

from math import sqrt

from basics import Model, Parameter, Timer


class ValveDPCircuit(Model):
    """РПД поддерживает перепад непосредственно на регулирующем клапане.

    Все элементы соединены последовательно; массовый расход G общий.
    dp_network = dp_valve + R_hex*G² + R_pipes*G² + dp_regulator.
    Для клапана G² = B*dp_valve, где B = 2*rho*(mu*A)².

    При достаточном давлении dp_valve = dp_setpoint. При нехватке давления
    РПД полностью открыт, dp_regulator = R_regulator_min*G², и расход
    определяется располагаемым давлением и всеми сопротивлениями.

    РПД действует мгновенно и может полностью закрыться. Его динамика,
    погрешность, ограничения по максимальному перепаду и кавитация
    не учитываются. При supply_pressure <= return_pressure расход нулевой;
    естественная циркуляция и обратный поток не моделируются.
    Давления заданы на одной высотной отметке, плотность воды постоянна.

    Вход valve_area берётся из ControlValve.area. Также следует передать
    discharge_coefficient и water_density этого клапана. Вход
    HeatExchanger.hot_mass_flow связывается с PrimaryCircuit.mass_flow:
    именно контур определяет общий расход, а не отдельная модель клапана.
    """

    _include_heat_exchanger = False

    def __init__(
        self,
        name: str = "PrimaryCircuit",
        parameters: dict[str, Parameter] | None = None,
        timer: Timer | None = None,
    ):
        super().__init__(name=name, timer=timer)

        # Давления подачи и обратки теплосети, уставка РПД (Па).
        self.supply_pressure = Parameter(value=600000.0)
        self.return_pressure = Parameter(value=500000.0)
        self.dp_setpoint = Parameter(value=20000.0)

        # Фактическое сечение клапана (м²), коэффициент расхода, плотность (кг/м³).
        self.valve_area = Parameter(value=0.0)
        self.discharge_coefficient = Parameter(value=0.7)
        self.water_density = Parameter(value=1000.0)

        # Сопротивления R в dp = R*G², Па/(кг/с)². Значения иллюстративные.
        self.pipes_resistance = Parameter(value=40000.0)
        self.heat_exchanger_resistance = Parameter(value=80000.0)
        self.regulator_min_resistance = Parameter(value=40000.0)

        # Общий расход (кг/с) и распределение перепада давления (Па).
        self.mass_flow = Parameter(value=0.0)
        self.available_pressure = Parameter(value=0.0)
        self.valve_pressure_drop = Parameter(value=0.0)
        self.heat_exchanger_pressure_drop = Parameter(value=0.0)
        self.pipes_pressure_drop = Parameter(value=0.0)
        self.regulator_pressure_drop = Parameter(value=0.0)
        self.controlled_pressure_drop = Parameter(value=0.0)
        self.pressure_limited = Parameter(value=False)

        self.__dict__.update(parameters or {})

    def calculate(self):
        """Алгебраически рассчитать расход и перепады на текущем шаге.

        Формулы через B не требуют деления на сечение и работают при A = 0.
        При нулевом сечении распределение статического давления принято
        по пределу A -> 0; запертые объёмы и их давление не моделируются.
        """
        self.available_pressure = max(0.0, self.supply_pressure - self.return_pressure)
        valve_conductance = 2 * self.water_density * (
            self.discharge_coefficient * max(0.0, self.valve_area)
        ) ** 2

        # Во втором варианте импульсные линии охватывают также теплообменник.
        controlled_resistance = self.heat_exchanger_resistance if self._include_heat_exchanger else 0.0
        other_resistance = (
            self.pipes_resistance + self.heat_exchanger_resistance
            + self.regulator_min_resistance
        )

        # Перепад на клапане, нужный для уставки РПД, и максимально доступный
        # перепад при полностью открытом РПД. Меньший задаёт реальный расход.
        target_valve_dp = max(0.0, self.dp_setpoint) / (
            1.0 + valve_conductance * controlled_resistance
        )
        available_valve_dp = self.available_pressure / (
            1.0 + valve_conductance * other_resistance
        )
        self.valve_pressure_drop = min(target_valve_dp, available_valve_dp)
        self.pressure_limited = available_valve_dp < target_valve_dp

        flow_squared = valve_conductance * self.valve_pressure_drop
        self.mass_flow = sqrt(flow_squared)
        self.heat_exchanger_pressure_drop = self.heat_exchanger_resistance * flow_squared
        self.pipes_pressure_drop = self.pipes_resistance * flow_squared
        self.regulator_pressure_drop = max(0.0, self.available_pressure - (
            self.valve_pressure_drop + self.heat_exchanger_pressure_drop + self.pipes_pressure_drop
        ))
        self.controlled_pressure_drop = (
            self.valve_pressure_drop + controlled_resistance * flow_squared
        )


class ValveHeatExchangerDPCircuit(ValveDPCircuit):
    """РПД поддерживает суммарный перепад на клапане и теплообменнике.

    При достаточном давлении:
        dp_valve + dp_hex = dp_setpoint;
        G² = B*dp_setpoint / (1 + B*R_hex).

    Потери труб находятся вне участка между импульсными линиями РПД.
    При нехватке давления расход рассчитывается так же, как в ValveDPCircuit:
    по полному сопротивлению контура с полностью открытым РПД.
    Параметры и вычисления унаследованы; меняется только контролируемый участок.
    """

    _include_heat_exchanger = True
