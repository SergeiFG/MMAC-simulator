"""Пятидневный осенний эксперимент с ИТП и погодозависимой уставкой отопления."""

from copy import deepcopy
from math import isfinite

from basics import MemoryStorage, Parameter, Timer
from heat_exchanger import WaterHeatExchanger
from building import HeatedBuilding
from control_valve import WaterControlValve
from district_heating import ValveDPCircuit
from pid_controller import ValvePIDController
from heating_conditions import AutumnScenario, Curve, HEATING_CURVE, HeatingDisturbances, WeatherCompensator



# Пример: здание площадью около 300 м², теплопотери 15 кВт при +20/-10 °C.
# При внутренних теплопоступлениях 1 кВт отопление должно отдавать около 14 кВт.
# Рабочая точка: подача/обратка СО 55/48,3 °C, расход СО 0,5 кг/с;
# подача/обратка ТС 80/62 °C, расход ТС около 0,186 кг/с.
# Это согласованный расчётный пример, а не паспортный подбор оборудования.
# Начальное состояние: вода и здание при +20 °C, регулирующий клапан закрыт.
# При запуске связи в simulate() заменяют исходные входы данными осеннего сценария.
# У динамических состояний задаём начальные значения, расчётные выходы не перечисляем.

# Параметры теплообменника
heat_exchanger_parameters = {
    # Входные параметры
    "hot_inlet_temperature": Parameter(value=80.0), # Температура подачи ТС, °C
    "cold_inlet_temperature": Parameter(value=20.0), # Начальная температура обратки СО, °C
    "hot_mass_flow": Parameter(value=0.0), # Начальный расход ТС при закрытом клапане, кг/с
    "cold_mass_flow": Parameter(value=0.5), # Расход циркуляции СО, кг/с

    # Константы
    "hot_water_mass": Parameter(value=1.0), # Масса воды со стороны ТС, кг (около 1 л)
    "cold_water_mass": Parameter(value=1.0), # Масса воды со стороны СО, кг (около 1 л)
    "specific_heat": Parameter(value=4180.0), # Удельная теплоёмкость воды, Дж/(кг·К)
    "thermal_conductance": Parameter(value=2000.0), # Эффективная связь объёмов, Вт/К: 14 кВт / (62-55) К
    # Этот коэффициент относится к двум перемешанным объёмам, не к паспортному UA противотока.

    # Начальные значения динамических состояний
    "hot_outlet_temperature": Parameter(value=20.0), # Начальная температура на выходе ТС, °C
    "cold_outlet_temperature": Parameter(value=20.0), # Начальная температура на выходе СО, °C
}

# Параметры здания
building_parameters = {
    # Входные параметры и условия эксплуатации
    "supply_temperature": Parameter(value=20.0), # Начальная температура подачи СО, °C
    "outdoor_temperature": Parameter(value=-10.0), # Температура наружного воздуха, °C
    "internal_gains": Parameter(value=1000.0), # Теплопоступления от людей и оборудования, Вт
    "mass_flow_koef": Parameter(value=1.0), # Отношение сопротивления СО к номинальному, безразмерное

    # Константы
    "mass_flow_nominal": Parameter(value=0.5), # Номинальный расход при поддерживаемом перепаде, кг/с
    "water_mass": Parameter(value=150.0), # Масса воды в СО, кг: около 100 л в приборах и 50 л в трубах
    "specific_heat": Parameter(value=4180.0), # Удельная теплоёмкость воды, Дж/(кг·К)
    "building_capacity": Parameter(value=45000000.0), # Дж/К: 300 м² * 150 кДж/(м²·К), включая конструкции
    "radiator_conductance": Parameter(value=495.0), # Эффективная теплопередача, Вт/К: 14 кВт / (48,3-20) К
    "heat_loss_coefficient": Parameter(value=500.0), # Вт/К: 15 кВт / (20-(-10)) К, ограждения и вентиляция

    # Начальные значения динамических состояний
    "return_temperature": Parameter(value=20.0), # Начальная температура воды в СО (обратки), °C
    "room_temperature": Parameter(value=20.0), # Начальная температура здания, °C
}

# Параметры первичного контура с РПД на регулирующем клапане
district_heating_parameters = {
    # Входные параметры и уставка РПД
    "supply_pressure": Parameter(value=600000.0), # Избыточное давление подачи ТС, Па (6 бар)
    "return_pressure": Parameter(value=500000.0), # Избыточное давление обратки на той же отметке, Па (5 бар)
    "dp_setpoint": Parameter(value=20000.0), # Поддерживаемый перепад на клапане, Па (0,2 бар)
    "valve_area": Parameter(value=0.0), # Начальное проходное сечение закрытого клапана, м²

    # Константы; коэффициент расхода и плотность совпадают с моделью клапана
    "discharge_coefficient": Parameter(value=0.7), # Коэффициент расхода клапана, безразмерный
    "water_density": Parameter(value=980.0), # Постоянная оценка плотности горячей воды ТС, кг/м³
    "pipes_resistance": Parameter(value=40000.0), # Па/(кг/с)²; около 1,4 кПа при рабочем расходе ТС
    "heat_exchanger_resistance": Parameter(value=80000.0), # Па/(кг/с)²; около 2,8 кПа при рабочем расходе ТС
    "regulator_min_resistance": Parameter(value=40000.0), # Па/(кг/с)²; минимум при полном открытии РПД
}

# Параметры регулирующего клапана
control_valve_parameters = {
    # Входные параметры
    "command": Parameter(value=0.0), # Начальное задание открытия, доля хода 0..1
    "pressure_drop": Parameter(value=20000.0), # Начальный перепад на клапане, Па

    # Константы
    "max_area": Parameter(value=0.00007015), # Эквивалентное сечение, м²; при mu=0,7 соответствует Kvs≈2,5 м³/ч
    "discharge_coefficient": Parameter(value=0.7), # Безразмерный; вместе с max_area задаёт пропускную способность
    "water_density": Parameter(value=980.0), # Постоянная оценка плотности горячей воды ТС, кг/м³
    "full_travel_time": Parameter(value=120.0), # Время полного хода привода от 0 до 100%, с

    # Начальное значение динамического состояния
    "opening": Parameter(value=0.0), # Клапан изначально закрыт, доля хода 0..1
}

# Параметры локального регулятора температуры подачи СО
controller_parameters = {
    # Входные параметры и уставка
    "setpoint": Parameter(value=55.0), # Заданная температура подачи СО, °C
    "temperature": Parameter(value=20.0), # Начальная измеренная температура подачи СО, °C

    # Настройки проверены для данного расчётного примера; ki = kp / Ti, Ti = 250 с.
    "kp": Parameter(value=0.05), # Пропорциональный коэффициент, 1/К: ошибка 1 К даёт 5% хода
    "ki": Parameter(value=0.0002), # Интегральный коэффициент, 1/(К·с): при ошибке 1 К рост 0,02%/с
    "kd": Parameter(value=0.0), # Дифференциальный коэффициент, с/К; начинаем с ПИ-регулятора

    # Начальное значение динамического состояния
    "integral": Parameter(value=0.0), # Начальный вклад интегратора в команду открытия
}

def simulate(seconds: float = 5 * 86400, step: float = 5.0, *,
             scenario: AutumnScenario = AutumnScenario(), heating_curve: Curve = HEATING_CURVE):
    """Возвращает MemoryStorage с историями моделей. Длительность и шаг заданы в секундах."""
    if not isfinite(seconds) or seconds < 0 or not isfinite(step) or step <= 0:
        raise ValueError("Длительность должна быть неотрицательной, шаг положительным и конечным.")
    timer = Timer()
    storage = MemoryStorage(first_time=timer.time)
    disturbances = HeatingDisturbances(timer=timer, scenario=scenario, parameters={
        "nominal_gains": deepcopy(building_parameters["internal_gains"]),
        "nominal_heat_loss": deepcopy(building_parameters["heat_loss_coefficient"]),
        "nominal_conductance": deepcopy(heat_exchanger_parameters["thermal_conductance"]),
    })
    weather = WeatherCompensator(timer=timer, curve=heating_curve)
    building = HeatedBuilding(timer=timer, parameters=deepcopy(building_parameters))
    exchanger = WaterHeatExchanger(timer=timer, parameters=deepcopy(heat_exchanger_parameters))
    circuit = ValveDPCircuit(name="DistrictHeating", timer=timer, parameters=deepcopy(district_heating_parameters))
    valve = WaterControlValve(timer=timer, parameters=deepcopy(control_valve_parameters))
    pid = ValvePIDController(timer=timer, parameters=deepcopy(controller_parameters))

    def connect(model, **sources):
        for field, path in sources.items():
            model[field].read = True
            model[field].read_path = path

    connect(weather, outdoor_temperature="Disturbances.outdoor_temperature")
    connect(building, outdoor_temperature="Disturbances.outdoor_temperature",
            internal_gains="Disturbances.internal_gains", heat_loss_coefficient="Disturbances.heat_loss_coefficient",
            mass_flow_koef="Disturbances.mass_flow_koef", supply_temperature="HeatExchanger.cold_outlet_temperature")
    connect(exchanger, hot_inlet_temperature="Disturbances.network_supply_temperature",
            thermal_conductance="Disturbances.thermal_conductance", hot_mass_flow="DistrictHeating.mass_flow",
            cold_inlet_temperature="Building.return_temperature", cold_mass_flow="Building.mass_flow")
    connect(pid, temperature="HeatExchanger.cold_outlet_temperature", setpoint="Weather.setpoint")
    connect(valve, command="Controller.output", pressure_drop="DistrictHeating.valve_pressure_drop")
    connect(circuit, valve_area="ControlValve.area", discharge_coefficient="ControlValve.discharge_coefficient",
            water_density="ControlValve.water_density")

    # На каждом интервале привод получает последнюю команду, здание — последнюю подачу.
    # Расходы и обратка текущего шага поступают в ТО, новый замер замыкает контур ПИД.
    models = (disturbances, weather, valve, circuit, building, exchanger, pid)
    for model in models:
        model.set_storage(storage)
        model.inherit_path()
    exchanger.write_parameters()  # Начальная подача для здания до первого расчёта ТО.
    for model in models:
        model.advance()
    index = 1
    while timer.time < seconds:
        target = min(index * step, seconds)
        timer.advance(target - timer.time)
        storage.advance_step(timer.time)
        for model in models:
            model.advance()
        index += 1
    return storage


if __name__ == "__main__":
    results = simulate()
    for signal in ("Disturbances.outdoor_temperature", "Disturbances.network_supply_temperature",
                   "Weather.setpoint", "HeatExchanger.cold_outlet_temperature", "Building.room_temperature"):
        series = results.data[signal]
        print(f"{signal}: {min(series):.2f} .. {max(series):.2f} °C")
