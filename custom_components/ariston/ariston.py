"""Suppoort for Ariston."""
import copy
import datetime
import logging
import re
import threading
import json
import os
from typing import Union

from .api_client import AristonApiClient


def _histogram_period_slots(histogram_data, tab, series, period):
    """Return 12 two-hour slot values for one histogram series.

    Index 0 is 00:00-02:00 and index 11 is 22:00-00:00. A negative reading is
    Ariston's placeholder for a bin that is not filled in yet, so it stays None.
    Returns None when that period is absent from the response.
    """
    if not isinstance(histogram_data, list):
        return None
    for item in histogram_data:
        if not isinstance(item, dict):
            continue
        if (
            item.get("tab") != tab
            or item.get("period") != period
            or item.get("series") != series
        ):
            continue
        values = [None] * 12
        for slot_idx, data_point in enumerate(item.get("items") or []):
            if slot_idx > 11 or not isinstance(data_point, dict):
                continue
            try:
                point_val = float(data_point.get("y", 0))
            except (TypeError, ValueError):
                continue
            if point_val < 0:
                continue
            values[slot_idx] = point_val
        return values
    return None


class AristonHandler:
    """
    ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

    Ariston NET Remotethermo API

    'username' - mandatory username;

    'password' - mandatory password;

    'sensors' - list of wanted sensors to be monitored. Check class method api_data or method supported_sensors_get

    'period_request' - period to send requests (minimum is 30 seconds)

    'polling' - defines multiplication factor for waiting periods to get or set the data;

    'logging_level' - defines level of logging - allowed values [CRITICAL, ERROR, WARNING, INFO, DEBUG, NOTSET=(default)]
    ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
    """

    _VERSION = "2.0.16"


    # API configuration
    _MAX_RETRIES = 5
    _GET_SENSORS_PERIOD_SECONDS = 30
    _SET_SENSORS_PERIOD_SECONDS = 30
    _MAX_ERRORS = 5
    _WAIT_PERIOD_MULTIPLYER = 5
    _TIME_SPLIT = 0.1

    # Log levels
    _LEVEL_CRITICAL = "CRITICAL"
    _LEVEL_ERROR = "ERROR"
    _LEVEL_WARNING = "WARNING"
    _LEVEL_INFO = "INFO"
    _LEVEL_DEBUG = "DEBUG"
    _LEVEL_NOTSET = "NOTSET"
    _LOGGING_LEVELS = [
        _LEVEL_CRITICAL,
        _LEVEL_ERROR,
        _LEVEL_WARNING,
        _LEVEL_INFO,
        _LEVEL_DEBUG,
        _LEVEL_NOTSET
    ]

    # All sensors names
    _PARAM_ACCOUNT_CH_ELECTRICITY = "account_ch_electricity"
    _PARAM_ACCOUNT_DHW_ELECTRICITY = "account_dhw_electricity"
    _PARAM_CH_ANTIFREEZE_TEMPERATURE = "ch_antifreeze_temperature"
    _PARAM_CH_MODE = "ch_mode"
    _PARAM_CH_SET_TEMPERATURE = "ch_set_temperature"
    _PARAM_CH_COMFORT_TEMPERATURE = "ch_comfort_temperature"
    _PARAM_CH_ECONOMY_TEMPERATURE = "ch_economy_temperature"
    _PARAM_CH_DETECTED_TEMPERATURE = "ch_detected_temperature"
    _PARAM_CH_DEROGA_TEMPERATURE = "ch_deroga_temperature"
    _PARAM_CH_PROGRAM = "ch_program"
    _PARAM_ERRORS_COUNT = "errors_count"
    _PARAM_DHW_COMFORT_FUNCTION = "dhw_comfort_function"
    _PARAM_DHW_MODE = "dhw_mode"
    _PARAM_DHW_PROGRAM = "dhw_program"
    _PARAM_DHW_SET_TEMPERATURE = "dhw_set_temperature"
    _PARAM_DHW_STORAGE_TEMPERATURE = "dhw_storage_temperature"
    _PARAM_DHW_COMFORT_TEMPERATURE = "dhw_comfort_temperature"
    _PARAM_DHW_ECONOMY_TEMPERATURE = "dhw_economy_temperature"
    _PARAM_MODE = "mode"
    _PARAM_OUTSIDE_TEMPERATURE = "outside_temperature"
    _PARAM_SIGNAL_STRENGTH = "signal_strength"
    _PARAM_UNITS = "units"
    _PARAM_THERMAL_CLEANSE_CYCLE = "dhw_thermal_cleanse_cycle"
    _PARAM_ELECTRICITY_COST = "electricity_cost"
    _PARAM_CH_AUTO_FUNCTION = "ch_auto_function"
    _PARAM_HEAT_PUMP = "heat_pump"
    _PARAM_HOLIDAY_MODE = "holiday_mode"
    _PARAM_INTERNET_TIME = "internet_time"
    _PARAM_INTERNET_WEATHER = "internet_weather"
    _PARAM_WEATHER = 'weather'
    _PARAM_THERMAL_CLEANSE_FUNCTION = "dhw_thermal_cleanse_function"
    _PARAM_CH_PILOT = "ch_pilot"
    _PARAM_UPDATE = "update"
    _PARAM_ONLINE_VERSION = "online_version"
    _PARAM_PRESSURE = "pressure"
    _PARAM_CH_FLOW_TEMP = 'ch_flow_temperature'
    _PARAM_CH_FIXED_TEMP = 'ch_fixed_temperature'
    _PARAM_CH_ENERGY2_TODAY = 'ch_energy2_today'
    _PARAM_DHW_ENERGY2_TODAY = 'dhw_energy2_today'
    _PARAM_HP_CH_PRODUCED_TODAY = 'hp_ch_produced_today'
    _PARAM_HP_DHW_PRODUCED_TODAY = 'hp_dhw_produced_today'
    _PARAM_HP_CH_CONSUMED_TODAY = 'hp_ch_consumed_today'
    _PARAM_HP_DHW_CONSUMED_TODAY = 'hp_dhw_consumed_today'
    _PARAM_HP_CH_PRODUCED_LIFETIME = 'hp_ch_produced_lifetime'
    _PARAM_HP_DHW_PRODUCED_LIFETIME = 'hp_dhw_produced_lifetime'
    _PARAM_HP_CH_CONSUMED_LIFETIME = 'hp_ch_consumed_lifetime'
    _PARAM_HP_DHW_CONSUMED_LIFETIME = 'hp_dhw_consumed_lifetime'
    _PARAM_HP_CH_COP = 'hp_ch_cop'
    _PARAM_HP_DHW_COP = 'hp_dhw_cop'
    _PARAM_HP_TOTAL_PRODUCED_TODAY = 'hp_total_produced_today'
    _PARAM_HP_TOTAL_CONSUMED_TODAY = 'hp_total_consumed_today'
    _PARAM_HP_TOTAL_COP = 'hp_total_cop'
    _PARAM_HEATING_FLOW_TEMP = "ch_heating_flow_temp"
    _PARAM_HEATING_FLOW_OFFSET = "ch_heating_flow_offset"

    # Ariston parameter codes in the menu
    _ARISTON_DHW_COMFORT_TEMP = "U6_9_0"
    _ARISTON_DHW_COMFORT_FUNCTION = "U6_9_2"
    _ARISTON_DHW_TIME_PROG_COMFORT = "U6_9_1_0_0"
    _ARISTON_DHW_TIME_PROG_ECONOMY = "U6_9_1_0_1"
    _ARISTON_SIGNAL_STRENGHT = "U6_16_5"
    _ARISTON_INTERNET_TIME = "U6_16_6"
    _ARISTON_INTERNET_WEATHER = "U6_16_7"
    _ARISTON_CH_COMFORT_TEMP = "U6_3_1_0_0"
    _ARISTON_CH_COMFORT_TEMP_ZONE_2 = "U6_3_1_1_0"
    _ARISTON_CH_COMFORT_TEMP_ZONE_3 = "U6_3_1_2_0"
    _ARISTON_CH_ECONOMY_TEMP = "U6_3_1_0_1"
    _ARISTON_CH_ECONOMY_TEMP_ZONE_2 = "U6_3_1_1_1"
    _ARISTON_CH_ECONOMY_TEMP_ZONE_3 = "U6_3_1_2_1"
    _ARISTON_CH_AUTO_FUNCTION = "U6_3_3"
    _ARISTON_THERMAL_CLEANSE_FUNCTION = "U6_9_5_0"
    _ARISTON_THERMAL_CLEANSE_CYCLE = "U6_9_5_1"
    _ARISTON_S_W_FUNCTION_ACTIVATION = "U6_3_5_0_0"
    _ARISTON_S_W_FUNCTION_ACTIVATION_ZONE_2 = "U6_3_5_1_0"
    _ARISTON_S_W_FUNCTION_ACTIVATION_ZONE_3 = "U6_3_5_2_0"
    _ARISTON_S_W_TEMPERATURE_THRESHOLD = "U6_3_5_0_1"
    _ARISTON_S_W_TEMPERATURE_THRESHOLD_ZONE_2 = "U6_3_5_1_1"
    _ARISTON_S_W_TEMPERATURE_THRESHOLD_ZONE_3 = "U6_3_5_2_1"
    _ARISTON_S_W_DELAY_TIME = "U6_3_5_0_2"
    _ARISTON_S_W_DELAY_TIME_ZONE_2 = "U6_3_5_1_2"
    _ARISTON_S_W_DELAY_TIME_ZONE_3 = "U6_3_5_2_2"
    _ARISTON_PROGRAM_MANUAL_ZONE_1 = "U0_0"
    _ARISTON_PROGRAM_MANUAL_ZONE_2 = "U0_1"
    _ARISTON_PROGRAM_MANUAL_ZONE_3 = "U0_2"
    _ARISTON_PROGRAM_MANUAL_ZONE_4 = "U0_3"
    _ARISTON_PROGRAM_MANUAL_ZONE_5 = "U0_4"
    _ARISTON_PROGRAM_MANUAL_ZONE_6 = "U0_5"
    _ARISTON_PROGRAM_MANUAL_DHW = "U0_6"
    _ARISTON_PV_OFFSET_DHW = "U6_15_2"
    _ARISTON_QUITET_MODE_HHP = "U6_15_0_1"
    _ARISTON_HYBRID_MODE = "U6_12_1"
    _ARISTON_ENERGY_MANAGER_LOGIC = "U6_12_0"
    _ARISTON_BUFFER_ACTIVATION = "U6_10_0"
    _ARISTON_BUFFER_COMFORT_SETPOINT = "U6_10_1"
    _ARISTON_BUFFER_SETPOINT_HEATING = "U6_10_2"
    _ARISTON_BUFFER_SETPOINT_MODE = "U6_10_5"
    _ARISTON_DHW_TANK_CHARGE_MODE = "U6_9_3"
    _ARISTON_CH_FIXED_TEMP = "U6_3_0_1"
    _ARISTON_CH_FIXED_TEMP_ZONE_2 = "U6_3_0_3"
    _ARISTON_CH_FIXED_TEMP_ZONE_3 = "U6_3_0_5"

    # Ariston parameters in Android api
    _ARISTON_PAR_PRESSURE = 'HeatingCircuitPressure'
    _ARISTON_PAR_CH_FLOW_TEMP = 'ChFlowSetpointTemp'
    _ARISTON_PAR_CH_ANTIFREEZE_TEMP = 'ChAntiFreezeTemp'
    _ARISTON_PAR_OUTSIDE_TEMP = 'OutsideTemp'
    _ARISTON_PAR_WEATHER = 'Weather'
    _ARISTON_PAR_PLANT_MODE = 'PlantMode'
    _ARISTON_PAR_HOLIDAY = 'Holiday'
    _ARISTON_PAR_FLAME = 'IsFlameOn'
    _ARISTON_PAR_DHW_TEMP = 'DhwTemp'
    _ARISTON_PAR_ZONE_HEAT_REQUEST = 'ZoneHeatRequest'
    _ARIZTON_PAR_ZONE_MODE = 'ZoneMode'
    _ARISTON_PAR_ZONE_DESIRED_TEMP = 'ZoneDesiredTemp'
    _ARISTON_PAR_ZONE_MEAS_TEMP = 'ZoneMeasuredTemp'
    _ARISTON_PAR_ZONE_DEROGA_TEMP = 'ZoneDeroga'
    _ARISTON_PAR_ZONE_CONFORT_TEMP = 'ZoneComfortTemp'
    _ARISTON_PAR_ZONE_PILOT = 'IsZonePilotOn'
    _ARISTON_PAR_ZONE_ECONOMY_TEMP = 'ZoneEconomyTemp'
    _ARISTON_PAR_AUTO_HEATING = "AutomaticThermoregulation"
    _ARISTON_PAR_HEATING_FLOW_TEMP = "HeatingFlowTemp"
    _ARISTON_PAR_HEATING_FLOW_OFFSET = "HeatingFlowOffset"
    _ARISTON_PAR_DHW_MODE = "DhwMode"
    _ARISTON_PAR_DHW_STORAGE_TEMP = "DhwStorageTemperature"
    _ARISTON_PAR_DHW_COMFORT_TEMP = "DhwTimeProgComfortTemp"
    _ARISTON_PAR_DHW_ECONOMY_TEMP = "DhwTimeProgEconomyTemp"
    _ARISTON_PAR_HEAT_PUMP = 'IsHeatingPumpOn'

    # Parameters in Android api within zone 0, mapping to parameter names
    _MAP_ARISTON_ZONE_0_PARAMS = {
        _PARAM_CH_FLOW_TEMP: _ARISTON_PAR_CH_FLOW_TEMP,
        _PARAM_CH_ANTIFREEZE_TEMPERATURE: _ARISTON_PAR_CH_ANTIFREEZE_TEMP,
        _PARAM_PRESSURE: _ARISTON_PAR_PRESSURE,
        _PARAM_OUTSIDE_TEMPERATURE: _ARISTON_PAR_OUTSIDE_TEMP,
        _PARAM_WEATHER: _ARISTON_PAR_WEATHER,
        _PARAM_MODE: _ARISTON_PAR_PLANT_MODE,
        _PARAM_HOLIDAY_MODE: _ARISTON_PAR_HOLIDAY,
        _PARAM_DHW_SET_TEMPERATURE: _ARISTON_PAR_DHW_TEMP,
        _PARAM_DHW_MODE: _ARISTON_PAR_DHW_MODE,
        _PARAM_DHW_COMFORT_TEMPERATURE: _ARISTON_PAR_DHW_COMFORT_TEMP,
        _PARAM_DHW_ECONOMY_TEMPERATURE: _ARISTON_PAR_DHW_ECONOMY_TEMP,
        _PARAM_DHW_STORAGE_TEMPERATURE: _ARISTON_PAR_DHW_STORAGE_TEMP,
        _PARAM_HEAT_PUMP: _ARISTON_PAR_HEAT_PUMP,
    }
    # Parameters in Android api within zone 1, mapping to parameter names
    _MAP_ARISTON_MULTIZONE_PARAMS = {
        _PARAM_CH_MODE: _ARIZTON_PAR_ZONE_MODE,
        _PARAM_CH_SET_TEMPERATURE: _ARISTON_PAR_ZONE_DESIRED_TEMP,
        _PARAM_CH_DETECTED_TEMPERATURE: _ARISTON_PAR_ZONE_MEAS_TEMP,
        _PARAM_CH_DEROGA_TEMPERATURE: _ARISTON_PAR_ZONE_DEROGA_TEMP,
        _PARAM_CH_COMFORT_TEMPERATURE: _ARISTON_PAR_ZONE_CONFORT_TEMP,
        _PARAM_CH_PILOT: _ARISTON_PAR_ZONE_PILOT,
        _PARAM_CH_ECONOMY_TEMPERATURE: _ARISTON_PAR_ZONE_ECONOMY_TEMP,
        _PARAM_HEATING_FLOW_TEMP: _ARISTON_PAR_HEATING_FLOW_TEMP,
        _PARAM_HEATING_FLOW_OFFSET: _ARISTON_PAR_HEATING_FLOW_OFFSET,
    }
    # Parameters in Web menu, mapping to parameter names
    _MAP_ARISTON_WEB_MENU_PARAMS = {
        _PARAM_INTERNET_TIME: _ARISTON_INTERNET_TIME,
        _PARAM_INTERNET_WEATHER: _ARISTON_INTERNET_WEATHER,
        _PARAM_THERMAL_CLEANSE_FUNCTION: _ARISTON_THERMAL_CLEANSE_FUNCTION,
        _PARAM_CH_AUTO_FUNCTION: _ARISTON_CH_AUTO_FUNCTION,
        _PARAM_DHW_COMFORT_FUNCTION: _ARISTON_DHW_COMFORT_FUNCTION,
        _PARAM_SIGNAL_STRENGTH: _ARISTON_SIGNAL_STRENGHT,
        _PARAM_THERMAL_CLEANSE_CYCLE: _ARISTON_THERMAL_CLEANSE_CYCLE,
        # _PARAM_DHW_COMFORT_TEMPERATURE: _ARISTON_DHW_TIME_PROG_COMFORT,
        # _PARAM_DHW_ECONOMY_TEMPERATURE: _ARISTON_DHW_TIME_PROG_ECONOMY,
        _PARAM_CH_FIXED_TEMP: _ARISTON_CH_FIXED_TEMP,
    }
    _LIST_ARISTON_API_PARAMS = [
        *_MAP_ARISTON_ZONE_0_PARAMS.keys(),
        *_MAP_ARISTON_MULTIZONE_PARAMS.keys(),
    ]
    _LIST_ARISTON_WEB_PARAMS = [
        *_MAP_ARISTON_WEB_MENU_PARAMS.keys(),
    ]
    # Sensors in error request
    _LIST_ERROR_PARAMS = [
        _PARAM_ERRORS_COUNT
    ]
    # Sensors in CH schedule program
    _LIST_CH_PROGRAM_PARAMS = [
        _PARAM_CH_PROGRAM
    ]
    # Sensors in DHW schedule program
    _LIST_DHW_PROGRAM_PARAMS = [
        _PARAM_DHW_PROGRAM
    ]
    # Heat pump produced/consumed energy data - today's values
    _LIST_HP_SLOT_TODAY = [
        _PARAM_HP_CH_PRODUCED_TODAY,
        _PARAM_HP_DHW_PRODUCED_TODAY,
        _PARAM_HP_CH_CONSUMED_TODAY,
        _PARAM_HP_DHW_CONSUMED_TODAY,
    ]
    _LIST_HP_ENERGY = [
        *_LIST_HP_SLOT_TODAY,
        _PARAM_HP_CH_PRODUCED_LIFETIME,
        _PARAM_HP_DHW_PRODUCED_LIFETIME,
        _PARAM_HP_CH_CONSUMED_LIFETIME,
        _PARAM_HP_DHW_CONSUMED_LIFETIME,
        _PARAM_HP_CH_COP,
        _PARAM_HP_DHW_COP,
        _PARAM_HP_TOTAL_PRODUCED_TODAY,
        _PARAM_HP_TOTAL_CONSUMED_TODAY,
        _PARAM_HP_TOTAL_COP,
    ]

    # reverse mapping of Android api to sensor names
    _MAP_ARISTON_API_TO_PARAM = {value: key for key, value in _MAP_ARISTON_ZONE_0_PARAMS.items()}
    for key, value in _MAP_ARISTON_MULTIZONE_PARAMS.items():
        _MAP_ARISTON_API_TO_PARAM[value] = key
    # reverse mapping of Web menu items to sensor names
    _MAP_ARISTON_WEB_TO_PARAM = {value: key for key, value in _MAP_ARISTON_WEB_MENU_PARAMS.items()}

    # List of all sensors
    _SENSOR_LIST = [
        *_LIST_ARISTON_API_PARAMS,
        *_LIST_ARISTON_WEB_PARAMS,
        *_LIST_ERROR_PARAMS,
        *_LIST_CH_PROGRAM_PARAMS,
        *_LIST_DHW_PROGRAM_PARAMS,
        *_LIST_HP_ENERGY,
        ]

    # List of sensors allowed to be changed
    _SENSOR_SET_LIST_TEMP = [
        _PARAM_MODE,
        _PARAM_CH_MODE,
        _PARAM_CH_SET_TEMPERATURE,
        _PARAM_CH_COMFORT_TEMPERATURE,
        _PARAM_CH_ECONOMY_TEMPERATURE,
        _PARAM_CH_AUTO_FUNCTION,
        _PARAM_CH_FIXED_TEMP,
        _PARAM_DHW_SET_TEMPERATURE,
        _PARAM_DHW_COMFORT_TEMPERATURE,
        _PARAM_DHW_ECONOMY_TEMPERATURE,
        _PARAM_DHW_COMFORT_FUNCTION,
        _PARAM_THERMAL_CLEANSE_CYCLE,
        _PARAM_THERMAL_CLEANSE_FUNCTION,
        _PARAM_INTERNET_TIME,
        _PARAM_INTERNET_WEATHER,
        _PARAM_DHW_MODE,
    ]

    @staticmethod
    def append_param(sensor, multizone_map, final_list):
        if sensor in multizone_map:
            for zone in range(1, 7):
                final_list.append(f'{sensor}_zone{zone}')
        else:
            final_list.append(sensor)

    _SENSOR_SET_LIST = []
    for sensor in _SENSOR_SET_LIST_TEMP:
        append_param(sensor, _MAP_ARISTON_MULTIZONE_PARAMS, _SENSOR_SET_LIST)

    # Requests
    _REQUEST_MAIN = "main"
    _REQUEST_CH_SCHEDULE = "ch_schedule"
    _REQUEST_DHW_SCHEDULE = "dhw_schedule"
    _REQUEST_ERRORS = "errors"
    _REQUEST_ADDITIONAL = "additional_params"
    _REQUEST_HP_ENERGY = "hp_energy"

    maim_sensors_list = []
    for sensor in _LIST_ARISTON_API_PARAMS:
        append_param(sensor, _MAP_ARISTON_MULTIZONE_PARAMS, maim_sensors_list)
    
    # Mapping of sensors to requests
    _MAP_REQUEST = {
        _REQUEST_MAIN: maim_sensors_list,
        _REQUEST_ADDITIONAL: _LIST_ARISTON_WEB_PARAMS,
        _REQUEST_CH_SCHEDULE: _LIST_CH_PROGRAM_PARAMS,
        _REQUEST_DHW_SCHEDULE: _LIST_DHW_PROGRAM_PARAMS,
        _REQUEST_ERRORS: _LIST_ERROR_PARAMS,
        _REQUEST_HP_ENERGY: _LIST_HP_ENERGY,
    }

    _MAP_SENSOR_TO_REQUEST = {}
    for request, sensor_list in _MAP_REQUEST.items():
        for sensor in sensor_list:
            _MAP_SENSOR_TO_REQUEST[sensor] = request

    # Priority lists of requests (first list is High prio and second is Low prio)
    _REQUESTS_SEQUENCE = [
        [
            _REQUEST_MAIN,
            _REQUEST_ADDITIONAL,
            _REQUEST_ERRORS
        ],
        [
            _REQUEST_CH_SCHEDULE,
            _REQUEST_DHW_SCHEDULE,
            _REQUEST_HP_ENERGY
        ]
    ]

    # Keys used in structures
    _VALUE = 'value'
    _SET_VALUE = "set_value"
    _UNITS = 'units'
    _MIN = 'min'
    _MAX = 'max'
    _STEP = 'step'
    _OPTIONS = 'options'
    _OPTIONS_TXT = 'options_text'
    _ATTRIBUTES = "attributes"
    _ATTEMPT = "attempt"

    # Values data for data mapping from received data to readable format
    _WEEKDAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]
    _ON = "ON"
    _OFF = "OFF"
    _OFF_ON_NUMERAL = [0, 1]
    _OFF_ON_TEXT = [_OFF, _ON]
    _UNIT_KWH = 'kWh'
    _UNIT_COP = 'COP'

    _LOGGER = logging.getLogger(__name__)


    def _get_request_for_parameter(self, sensor):
        return self._MAP_SENSOR_TO_REQUEST[sensor]

    def _zone_sensor_name(self, sensor, zone):
        if sensor in self._MAP_ARISTON_MULTIZONE_PARAMS:
            return f'{sensor}_zone{zone}'
        else:
            return sensor

    def _zone_sensor_split(self, sensor):
        match = re.search('_zone[1-9]$', sensor)
        if match:
            origial = re.sub('_zone[1-9]$', '', sensor)
            if origial in self._MAP_ARISTON_MULTIZONE_PARAMS:
                return origial, int(sensor[-1])
        return sensor, 0

    def _reset_sensor(self, sensor):
        self._ariston_sensors[sensor] = dict()
        self._ariston_sensors[sensor][self._VALUE] = None
        self._ariston_sensors[sensor][self._UNITS] = None
        self._ariston_sensors[sensor][self._MIN] = None
        self._ariston_sensors[sensor][self._MAX] = None
        self._ariston_sensors[sensor][self._STEP] = None
        self._ariston_sensors[sensor][self._OPTIONS] = None
        self._ariston_sensors[sensor][self._OPTIONS_TXT] = None
        self._ariston_sensors[sensor][self._ATTRIBUTES] = {}


    def __init__(self,
                 username: str,
                 password: str,
                 sensors: list = None,
                 logging_level: str = _LEVEL_NOTSET,
                 period_get_request: int = _GET_SENSORS_PERIOD_SECONDS,
                 period_set_request: int = _SET_SENSORS_PERIOD_SECONDS,
                 set_max_retries: int = _MAX_RETRIES,
                 gw: str = "",
                 max_zones: int = 6,
                 ) -> None:
        """
        Initialize API.
        """
        if sensors is None:
            sensors = list()

        if not isinstance(sensors, list):
            raise Exception("Invalid sensors type")

        if logging_level not in self._LOGGING_LEVELS:
            raise Exception("Invalid logging_level")

        if not isinstance(period_get_request, (int, float)) or period_get_request < self._GET_SENSORS_PERIOD_SECONDS:
            raise Exception(f"Period to get sensors must be a number higher than {self._GET_SENSORS_PERIOD_SECONDS}")

        if not isinstance(period_set_request, (int, float)) or period_set_request < self._SET_SENSORS_PERIOD_SECONDS:
            raise Exception(f"Period to set sensors must be a number higher than {self._SET_SENSORS_PERIOD_SECONDS}")

        if not isinstance(set_max_retries, int) or set_max_retries < 1:
            raise Exception(f"At least 1 retry to set data is expected")

        """
        Logging settings
        """
        self._logging_level = logging.getLevelName(logging_level)
        # Options only used to raise this module's logger. The statistics importer
        # logs on the package logger; keep both at the configured level.
        logging.getLogger("custom_components.ariston").setLevel(self._logging_level)
        self._LOGGER.setLevel(self._logging_level)
        # Do not attach a StreamHandler. Home Assistant already logs this logger,
        # and a stderr handler re-enters that capture and can deadlock the poll thread.

        if not isinstance(max_zones, int) or max_zones < 1 or max_zones > 6:
            raise Exception("max_zones must be between 1 and 6")

        self._max_zones = max_zones

        # Cache manifest version for the integration (loaded lazily)
        self._manifest_version = None
        self._manifest_path = os.path.join(os.path.dirname(__file__), "manifest.json")

        if sensors:
            for sensor in sensors:
                if sensor not in self._SENSOR_LIST:
                    self._LOGGER.warning(f"Unsupported sensor {sensor}")
                    sensors.remove(sensor)

        self._default_gw = gw
        self._user = username
        self._password = password
        self._get_period_time = period_get_request
        self._set_period_time = period_set_request
        self._max_set_retries = set_max_retries

        # clear read sensor values
        self._ariston_sensors = dict()
        self._subscribed_sensors_old_value = dict()
        self._subscribed_sensors_old_attributes = dict()
        for sensor in self._SENSOR_LIST:
            if sensor in self._MAP_ARISTON_MULTIZONE_PARAMS:
                for zone in range(1, self._max_zones + 1):
                    ch_sensor = self._zone_sensor_name(sensor, zone=zone)
                    self._reset_sensor(ch_sensor)
                    self._subscribed_sensors_old_value[ch_sensor] = None
            else:
                self._reset_sensor(sensor)
                self._subscribed_sensors_old_value[sensor] = None
        for sensor in self._LIST_HP_SLOT_TODAY:
            self._subscribed_sensors_old_attributes[sensor] = {}
        
        # clear configuration data
        self._set_param = {}
        self._features = {}
        self._main_data = {}
        self._additional_data = {}
        self._error_data = {}
        self._ch_schedule_data = {}
        self._dhw_schedule_data = {}
        self._hp_energy_data = {}
        self._zones = []

        self._last_dhw_storage_temp = None
        self._reset_set_requests()

        # initiate all other data
        self._errors = 0
        self._data_lock = threading.Lock()
        self._lock = threading.Lock()
        self._plant_id_lock = threading.Lock()
        self._api_client = AristonApiClient(self._LOGGER)
        self._login = False
        self._plant_id = ""
        self._started = False
        self._available = False
        self._ch_available = False
        self._dhw_available = False
        self._changing_data = False
        self._timer_periodic_read = threading.Timer(0, self._queue_get_data)
        self._timer_queue_delay = threading.Timer(0, self._control_availability_state, [self._REQUEST_MAIN])
        self._timer_set_delay = threading.Timer(0, self._preparing_setting_http_data)

        self._other_parameters = []
        for sensor in self._LIST_ARISTON_WEB_PARAMS:
            if sensor in sensors:
                self._other_parameters.append(self._MAP_ARISTON_WEB_MENU_PARAMS[sensor])
        
        # List of requests. First list is high priority requests and second list is low priority requests.
        # It affects frequency of the requests
        self._requests_lists = copy.deepcopy(self._REQUESTS_SEQUENCE)

        # If sensors are specified, prune requests that have no selected sensors
        self._LOGGER.debug(f"Configured sensors: {sensors}")
        for request, sensor_list in self._MAP_REQUEST.items():
            if request != self._REQUEST_MAIN:
                # Main requests cannot be removed
                has_any = any(item in sensors for item in sensor_list)
                if not has_any:
                    self._LOGGER.debug(
                        f"Removing request '{request}' — no matching sensors in {sensor_list}")
                    if request in self._requests_lists[0]:
                        self._requests_lists[0].remove(request)
                    if request in self._requests_lists[1]:
                        self._requests_lists[1].remove(request)

        # At least 1 main request is present
        self._last_request = self._requests_lists[0][-1]
        if self._requests_lists[1]:
            # there are requests in low prio
            self._last_request_low_prio = self._requests_lists[1][-1]
        else:
            # no requests in low prio
            self._last_request_low_prio = None

        self._LOGGER.debug(
            f"Requests configured. High-priority: {self._requests_lists[0]} | Low-priority: {self._requests_lists[1]}")
        self._subscribed = list()
        self._subscribed_args = list()
        self._subscribed_kwargs = list()
        self._subscribed_thread = None

        self._subscribed2 = list()
        self._subscribed2_args = list()
        self._subscribed2_kwargs = list()
        self._subscribed2_thread = None

        self._LOGGER.info("API initiated")


    def subscribe_sensors(self, func, *args, **kwargs):
        """
        Subscribe to change of sensors value in:
            - sensor_values

        Function will be called when sensors' values are being changed.
        Actual changed values are being returned as a dictionary in a first argument.
        """
        self._subscribed.append(func)
        self._subscribed_args.append(args)
        self._subscribed_kwargs.append(kwargs)


    def subscribe_statuses(self, func, *args, **kwargs):
        """
        Subscribe to change of API statuses such as:
            - available
            - ch_available
            - dhw_available
            - setting_data

        Function will be called when statuses are being changed.
        Changed property names shall be returned as a dictionary in a first argument.
        """
        self._subscribed2.append(func)
        self._subscribed2_args.append(args)
        self._subscribed2_kwargs.append(kwargs)


    def _subscribers_sensors_inform(self):
        """
        Inform subscribers about changed sensors
        first argument is a dictionary of changed sensors
        """

        changed_data = dict()

        for sensor in self._ariston_sensors:
            value_changed = (
                self._ariston_sensors[sensor][self._VALUE]
                != self._subscribed_sensors_old_value[sensor]
            )
            if value_changed:
                self._subscribed_sensors_old_value[sensor] = self._ariston_sensors[sensor][
                    self._VALUE
                ]

            attrs_changed = False
            if sensor in self._subscribed_sensors_old_attributes:
                current_attrs = self._ariston_sensors[sensor].get(self._ATTRIBUTES) or {}
                if current_attrs != self._subscribed_sensors_old_attributes[sensor]:
                    self._subscribed_sensors_old_attributes[sensor] = copy.deepcopy(current_attrs)
                    attrs_changed = True

            if value_changed or attrs_changed:
                changed_data[sensor] = copy.deepcopy(self._ariston_sensors[sensor])

        if changed_data:
            self._dispatch_sensor_subscribers(changed_data)

    def _dispatch_sensor_subscribers(self, changed_data: dict) -> None:
        for iteration in range(len(self._subscribed)):
            self._subscribed_thread = threading.Timer(
                self._TIME_SPLIT,
                self._subscribed[iteration],
                args=(changed_data, *self._subscribed_args[iteration]),
                kwargs=self._subscribed_kwargs[iteration],
            )
            self._subscribed_thread.start()

    def _subscribers_sensors_inform_hp_slots(self) -> None:
        """Notify subscribers after each hp_energy fetch.

        Slot attributes can change when Ariston finalizes a 2-hour bucket even if
        the rolled-up 'today' VALUE is unchanged, so a normal change notify can
        skip the statistics importer.
        """
        if not self._subscribed:
            return
        changed_data = {
            param: copy.deepcopy(self._ariston_sensors[param])
            for param in self._LIST_HP_SLOT_TODAY
            if param in self._ariston_sensors
        }
        if changed_data:
            self._dispatch_sensor_subscribers(changed_data)

    def _subscribers_statuses_inform(self):
        """Inform subscribers about changed API statuses"""
        old_available = self._available
        old_ch_available = self._ch_available
        old_dhw_available = self._dhw_available
        old_changing = self._changing_data

        changed_data = dict()

        self._available = self._errors <= self._MAX_ERRORS and self._login and self._plant_id != "" and self._main_data != {}

        if self._available and self._main_data != {} and \
            self._ariston_sensors[self._zone_sensor_name(self._PARAM_CH_SET_TEMPERATURE, 1)][self._VALUE] != None:
            self._ch_available = True
        else:
            self._ch_available = False

        if self._available and self._main_data != {} and \
            self._ariston_sensors[self._PARAM_DHW_SET_TEMPERATURE][self._VALUE] != None:
            self._dhw_available = True
        else:
            self._dhw_available = False

        if self._set_param != {}:
            self._changing_data = True
        else:
            self._changing_data = False

        if old_available != self._available:
            changed_data['available'] = self._available

        if old_ch_available != self._ch_available:
            changed_data['ch_available'] = self._ch_available

        if old_dhw_available != self._dhw_available:
            changed_data['dhw_available'] = self._dhw_available

        if old_changing != self._changing_data:
            changed_data['setting_data'] = self._changing_data

        if changed_data:
            for iteration in range(len(self._subscribed2)):
                self._subscribed2_thread = threading.Timer(
                    self._TIME_SPLIT, self._subscribed2[iteration], args=(changed_data, *self._subscribed2_args[iteration]), kwargs=self._subscribed2_kwargs[iteration])
                self._subscribed2_thread.start()


    def _json_validator(self, data, request_type):
        json_data = data.json()
        try:
            if isinstance(json_data, dict):
                if json_data == {}:
                    return False
                else:
                    return True
            if isinstance(json_data, list):
                if not json_data:
                    if request_type in (self._REQUEST_ERRORS):
                        return True
                    else:
                        return False
                else:
                    for item in json_data:
                        if not isinstance(item, dict):
                            return False
                    return True
            else:
                return False
        except KeyError:
            return False


    @classmethod
    def api_data(cls):
        """
        Get API data as a tuple:
          - API version
          - supported sensors by API (actual list of supported sensors by the model cannot be identified and must be chosen manually)
          - supported parameters to be changed by API (actual list of supported parameters by the model cannot be identified and must be chosen manually)
        """
        return cls._VERSION, cls._SENSOR_LIST, cls._SENSOR_SET_LIST


    @property
    def plant_id(self) -> str:
        """Return the unique plant_id."""
        return self._plant_id


    @property
    def available(self) -> bool:
        """Return if Aristons's API is responding."""
        return self._available


    @property
    def ch_available(self) -> bool:
        """Return if Aristons's API is responding and if there is data available for the CH."""
        return self._ch_available


    @property
    def dhw_available(self) -> bool:
        """Return if Aristons's API is responding and if there is data available for the DHW."""
        return self._dhw_available


    @property
    def version(self) -> str:
        """Return version of the installed integration (manifest version)."""
        try:
            if self._manifest_version is None:
                with open(self._manifest_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    self._manifest_version = data.get("version", self._VERSION)
            return self._manifest_version
        except Exception:
            # Fallback to internal API version if manifest is unavailable
            return self._VERSION


    @property
    def sensor_values(self) -> dict:
        """
        Return dictionary of sensors and their values.

        'value' key is used to fetch value of the specific sensor/parameter.
        Some sensors/parameters might return dictionaries.

        'units' key is used to fetch units of measurement for specific sensor/parameter.

        """
        return copy.deepcopy(self._ariston_sensors)


    @property
    def setting_data(self) -> bool:
        """Return if setting of data is in progress."""
        return self._changing_data


    @property
    def supported_sensors_get(self) -> set:
        """
        Return set of all supported sensors/parameters in API.
        Note that it is sensors supported by API, not the server, so some might never have valid values.
        """
        return copy.deepcopy(self._SENSOR_LIST)


    @property
    def supported_sensors_set(self) -> set:
        """
        Return set of all parameters that potentially can be set by API.
        Note that it is parameters supported by API, not the server, so some might be impossible to be set.
        use property 'supported_sensors_set_values' to find allowed values to be set.
        """
        return copy.deepcopy(self._SENSOR_SET_LIST)


    @property
    def supported_sensors_set_values(self) -> dict:
        """
        Return dictionary of sensors/parameters to be set and allowed values.
        Allowed values can be returned as:
            - dictionary with following keys:
                - 'min' is used to indicate minimum value in the range;
                - 'max' is used to indicate maximum value in the range;
                - 'step' is used to indicate step;
                - 'options' is list of options numeric;
                - 'options_text' is list of options literal;

        data from this property is used for 'set_http_data' method.
        """
        sensors_dictionary = copy.deepcopy(self._ariston_sensors)
        for parameter in self._ariston_sensors:
            if parameter in self._SENSOR_SET_LIST:
                del sensors_dictionary[parameter][self._VALUE]
                del sensors_dictionary[parameter][self._UNITS]
                del sensors_dictionary[parameter][self._ATTRIBUTES]
            else:
                del sensors_dictionary[parameter]
        return sensors_dictionary




    def _login_session(self):
        """Login to fetch Ariston Plant ID and confirm login"""
        if not self._login and self._started:
            # First login
            self._api_client.login(self._user, self._password)

            # Fetch plant IDs
            gateways = self._api_client.get_gateways()
            if self._default_gw:
                if self._default_gw not in gateways:
                    self._LOGGER.error(f'Specified gateway {self._default_gw} not found in {gateways}')
                    raise Exception(f'Specified gateway {self._default_gw} not found in {gateways}')
                else:
                    plant_id = self._default_gw
            else:
                if len(gateways) == 0:
                    self._LOGGER.error(f'At least one gateway is expected to be found')
                    raise Exception(f'At least one gateway is expected to be found')
                # Use first plant plant id
                plant_id = gateways[0]

            features = self._api_client.get_plant_features(plant_id)
            if plant_id:
                with self._plant_id_lock:
                    self._features = copy.deepcopy(features)
                    if self._features["zones"]:
                        zones = [item["num"] for item in self._features["zones"] if item["num"] <= self._max_zones]
                        if not zones:
                            zones = list(range(1, self._max_zones + 1))
                        self._zones = zones
                    if not self._zones:
                        self._zones = list(range(1, self._max_zones + 1))
                    self._plant_id = plant_id
                    self._gw_name = plant_id + '_'
                    self._login = True
                    self._LOGGER.info(f'Plant ID is {self._plant_id}')
        return


    def _get_visible_sensor_value(self, sensor):
        value = self._get_sensor_value(sensor)
        if sensor in self._set_param:
            if value == self._set_param[sensor][self._VALUE]:
                # Value is assumed to be set
                del self._set_param[sensor]
                self._subscribers_statuses_inform()
                self._reset_set_requests()
                self._LOGGER.debug(f'Sensor {sensor} value {value} matches expected set value')
            else:
                self._LOGGER.debug(f'Sensor {sensor} expected value {self._set_param[sensor][self._VALUE]} but actual value is {value}')
                value = self._set_param[sensor][self._VALUE]
        return value


    def _get_sensor_value(self, sensor):
        value = None
        request_type = self._get_request_for_parameter(sensor)
        if request_type == self._REQUEST_MAIN:
            original_sensor, zone = self._zone_sensor_split(sensor)
            for item in self._main_data["items"]:
                if original_sensor == self._MAP_ARISTON_API_TO_PARAM[item["id"]] and zone == item["zone"]:
                    value = item["value"]
                    if "options" in item:
                        use_index = item["options"].index(int(item["value"]))
                        if "optTexts" in item:
                            value = item["optTexts"][use_index]
                        elif item["options"] == self._OFF_ON_NUMERAL:
                            value = self._OFF_ON_TEXT[use_index]
                    break
        elif request_type == self._REQUEST_ADDITIONAL:
            for item in self._additional_data["data"]:
                if sensor == self._MAP_ARISTON_WEB_TO_PARAM[item["id"]]:
                    value = item["value"]
                    if "dropDownOptions" in item and item["dropDownOptions"]:
                        for option in item["dropDownOptions"]:
                            if option["value"] == item["value"]:
                                value = option["text"]
                                break
                    break
        return value


    def _schedule_attributes(self, scan_dictionary):
        attributes = {key: None for key in self._WEEKDAYS}
        for item in scan_dictionary:
            time_slices = []
            for slice in item["slices"]:
                if slice['temp'] == 0:
                    temp_name = "Economy"
                else:
                    temp_name = "Comfort"
                time_slices.append(f'From {slice["from"]//60:02}:{slice["from"]%60:02} {temp_name}')
            for day_num in item["days"]:
                attributes[self._WEEKDAYS[day_num]] = time_slices
        return attributes
    def _store_data(self, resp, request_type=""):
        """Store received dictionary"""
        if not self._json_validator(resp, request_type):
            self._LOGGER.warning(f"JSON did not pass validation for the request {request_type}")
            raise Exception(f"JSON did not pass validation for the request {request_type}")

        if request_type == self._REQUEST_MAIN:

            self._main_data = copy.deepcopy(resp.json())
            for item in self._main_data["items"]:
                try:
                    original_sensor = self._MAP_ARISTON_API_TO_PARAM[item["id"]]
                    zone = item["zone"]
                    sensor = self._zone_sensor_name(original_sensor, zone=zone)
                    # Skip zones beyond configured limit
                    if zone > self._max_zones:
                        continue
                    # Create sensor if it doesn't exist yet (dynamically detected zones)
                    if sensor not in self._ariston_sensors:
                        self._reset_sensor(sensor)
                        self._subscribed_sensors_old_value[sensor] = None
                    try:
                        self._ariston_sensors[sensor][self._VALUE] = self._get_visible_sensor_value(sensor)
                        if "min" in item:
                            self._ariston_sensors[sensor][self._MIN] = item["min"]
                        if "max" in item:
                            self._ariston_sensors[sensor][self._MAX] = item["max"]
                        if "step" in item:
                            self._ariston_sensors[sensor][self._STEP] = item["step"]
                        if "unit" in item and item["unit"]:
                            self._ariston_sensors[sensor][self._UNITS] = item["unit"]
                        if "options" in item:
                            self._ariston_sensors[sensor][self._OPTIONS] = copy.deepcopy(item["options"])
                            if "optTexts" in item:
                                self._ariston_sensors[sensor][self._OPTIONS_TXT] = copy.deepcopy(item["optTexts"])
                            elif item["options"] == self._OFF_ON_NUMERAL:
                                self._ariston_sensors[sensor][self._OPTIONS_TXT] = self._OFF_ON_TEXT
                    except Exception as ex:
                        self._LOGGER.warn(f"Issue reading {request_type} {sensor} {ex}")
                        self._reset_sensor(sensor)
                        continue
                except Exception as ex:
                    self._LOGGER.warn(f'Issue reading {request_type} {item["id"]}, {ex}')
                    continue


            # Fix min and Max for CH set temperature
            for zone in self._zones:
                self._ariston_sensors[self._zone_sensor_name(self._PARAM_CH_SET_TEMPERATURE, zone)][self._MIN] = \
                    self._ariston_sensors[self._zone_sensor_name(self._PARAM_CH_COMFORT_TEMPERATURE, zone)][self._MIN]
                self._ariston_sensors[self._zone_sensor_name(self._PARAM_CH_SET_TEMPERATURE, zone)][self._MAX] = \
                    self._ariston_sensors[self._zone_sensor_name(self._PARAM_CH_COMFORT_TEMPERATURE, zone)][self._MAX]
                self._ariston_sensors[self._zone_sensor_name(self._PARAM_CH_SET_TEMPERATURE, zone)][self._STEP] = \
                    self._ariston_sensors[self._zone_sensor_name(self._PARAM_CH_COMFORT_TEMPERATURE, zone)][self._STEP]

        elif request_type == self._REQUEST_ERRORS:

            self._error_data = copy.deepcopy(resp.json())
            sensor = self._PARAM_ERRORS_COUNT
            try:
                # TEST DATA BELOW FOR PARSING PURPOSES
                # self._error_data = [{"gw":"F0AD4E0590BD","timestamp":"2022-07-14T10:55:04","fault":45,"mult":0,"code":"501","pri":1053500,"errDex":"No flame detected","res":False,"blk":True}]
                self._ariston_sensors[sensor][self._VALUE] = len(self._error_data)
                attributes = {}
                for index, item in enumerate(self._error_data):
                    attributes[f'Error_{index+1}'] = f'{item["timestamp"]}, {item["errDex"]}'
                self._ariston_sensors[sensor][self._ATTRIBUTES] = attributes
            except Exception as ex:
                self._LOGGER.warn(f'Issue reading {request_type} {sensor}, {ex}')
                self._reset_sensor(sensor)

        elif request_type == self._REQUEST_CH_SCHEDULE:

            self._ch_schedule_data = copy.deepcopy(resp.json())
            sensor = self._PARAM_CH_PROGRAM
            try:
                self._ariston_sensors[sensor][self._VALUE] = "Available"
                self._ariston_sensors[sensor][self._ATTRIBUTES] = self._schedule_attributes(self._ch_schedule_data["ChZn1"]["plans"])
            except Exception as ex:
                self._LOGGER.warn(f'Issue reading {request_type} {sensor}, {ex}')
                self._reset_sensor(sensor)

        elif request_type == self._REQUEST_DHW_SCHEDULE:

            self._dhw_schedule_data = copy.deepcopy(resp.json())
            sensor = self._PARAM_DHW_PROGRAM
            try:
                self._ariston_sensors[sensor][self._VALUE] = "Available"
                self._ariston_sensors[sensor][self._ATTRIBUTES] = self._schedule_attributes(self._dhw_schedule_data["Dhw"]["plans"])
            except Exception as ex:
                self._LOGGER.warn(f'Issue reading {request_type} {sensor}, {ex}')
                self._reset_sensor(sensor)

        elif request_type == self._REQUEST_ADDITIONAL:
            
            self._additional_data = copy.deepcopy(resp.json())
            for item in self._additional_data["data"]:
                try:
                    sensor = self._MAP_ARISTON_WEB_TO_PARAM[item["id"]]
                    self._ariston_sensors[sensor]
                    try:
                        self._ariston_sensors[sensor][self._VALUE] = self._get_visible_sensor_value(sensor)
                        if "min" in item:
                            self._ariston_sensors[sensor][self._MIN] = item["min"]
                        if "max" in item:
                            self._ariston_sensors[sensor][self._MAX] = item["max"]
                        if "increment" in item:
                            self._ariston_sensors[sensor][self._STEP] = item["increment"]
                        if "unitLabel" in item and item["unitLabel"]:
                            self._ariston_sensors[sensor][self._UNITS] = item["unitLabel"]
                        if "dropDownOptions" in item and item["dropDownOptions"]:
                            self._ariston_sensors[sensor][self._OPTIONS] = [option["value"] for option in item["dropDownOptions"]]
                            self._ariston_sensors[sensor][self._OPTIONS_TXT] = [option["text"] for option in item["dropDownOptions"]]
                    except Exception as ex:
                        self._LOGGER.warn(f"Issue reading {request_type} {sensor} {ex}")
                        self._reset_sensor(sensor)
                        continue
                except Exception as ex:
                    self._LOGGER.warn(f'Issue reading {request_type} {item["id"]}, {ex}')
                    continue

        elif request_type == self._REQUEST_HP_ENERGY:

            self._hp_energy_data = copy.deepcopy(resp.json())
            this_day = datetime.date.today().day
            this_hour = datetime.datetime.now().hour

            try:
                # Extract ProducedEnergy data from asKwhRaw.histogramData
                histogram_data = self._hp_energy_data.get('data', {}).get(
                    'asKwhRaw', {}).get('histogramData', [])
                elapsed_slot_count = datetime.datetime.now().hour // 2

                # Find CurrentDay ProducedEnergy for Heating
                raw_previous_val = self._ariston_sensors[self._PARAM_HP_CH_PRODUCED_TODAY].get(self._VALUE)
                try:
                    previous_val = float(raw_previous_val) if raw_previous_val is not None else 0.0
                except (TypeError, ValueError):
                    previous_val = 0.0

                hp_ch_energy = 0
                hp_ch_attrs = {}
                found_data = False
                for item in histogram_data:
                    if (item.get('tab') == 'ProducedEnergy' and
                        item.get('period') == 'CurrentDay' and
                            item.get('series') == 'Heating'):
                        data_points = item.get('items', [])
                        if data_points:
                            for slot_idx, data_point in enumerate(data_points):
                                raw_point = data_point.get('y', 0)
                                try:
                                    point_val = float(raw_point)
                                except (TypeError, ValueError):
                                    continue
                                if point_val < 0:
                                    self._LOGGER.debug(
                                        "Ignoring negative ProducedEnergy Heating slot %s=%s",
                                        data_point.get('x', ''),
                                        raw_point,
                                    )
                                    continue
                                found_data = True
                                hp_ch_attrs[data_point.get('x', '')] = point_val
                                if slot_idx < elapsed_slot_count:
                                    hp_ch_energy += point_val
                        break

                is_midnight_window = datetime.datetime.now().hour == 0

                if found_data:
                    # Always update attributes so the stats import subscriber sees new slots.
                    # Only gate the VALUE update to avoid a suspicious total drop.
                    self._ariston_sensors[self._PARAM_HP_CH_PRODUCED_TODAY][self._ATTRIBUTES] = hp_ch_attrs
                    self._ariston_sensors[self._PARAM_HP_CH_PRODUCED_TODAY][self._UNITS] = self._UNIT_KWH
                    if round(hp_ch_energy, 3) >= round(previous_val, 3) or is_midnight_window:
                        self._ariston_sensors[self._PARAM_HP_CH_PRODUCED_TODAY][self._VALUE] = hp_ch_energy
                        self._LOGGER.debug(
                            f"HP ProducedEnergy Heating today: total={hp_ch_energy} kWh; slots={len(hp_ch_attrs)}")
                    else:
                        self._LOGGER.debug(f"Ignoring value drop: {hp_ch_energy} is less than {previous_val}")
            except Exception as ex:
                self._LOGGER.warning(
                    f'Issue handling heat pump produced energy for CH, {ex}')
                # NEVER call self._reset_sensor here; it forces the value to 0 and causes a spike

            try:
                # Find CurrentDay ProducedEnergy for DHW
                raw_previous_val = self._ariston_sensors[self._PARAM_HP_DHW_PRODUCED_TODAY].get(self._VALUE)
                try:
                    previous_val = float(raw_previous_val) if raw_previous_val is not None else 0.0
                except (TypeError, ValueError):
                    previous_val = 0.0

                hp_dhw_energy = 0
                hp_dhw_attrs = {}
                found_data = False
                for item in histogram_data:
                    if (item.get('tab') == 'ProducedEnergy' and
                        item.get('period') == 'CurrentDay' and
                            item.get('series') == 'Dhw'):
                        data_points = item.get('items', [])
                        if data_points:
                            for slot_idx, data_point in enumerate(data_points):
                                raw_point = data_point.get('y', 0)
                                try:
                                    point_val = float(raw_point)
                                except (TypeError, ValueError):
                                    continue
                                if point_val < 0:
                                    self._LOGGER.debug(
                                        "Ignoring negative ProducedEnergy DHW slot %s=%s",
                                        data_point.get('x', ''),
                                        raw_point,
                                    )
                                    continue
                                found_data = True
                                hp_dhw_attrs[data_point.get('x', '')] = point_val
                                if slot_idx < elapsed_slot_count:
                                    hp_dhw_energy += point_val
                        break

                is_midnight_window = datetime.datetime.now().hour == 0

                if found_data:
                    # Always update attributes so the stats import subscriber sees new slots.
                    # Only gate the VALUE update to avoid a suspicious total drop.
                    self._ariston_sensors[self._PARAM_HP_DHW_PRODUCED_TODAY][self._ATTRIBUTES] = hp_dhw_attrs
                    self._ariston_sensors[self._PARAM_HP_DHW_PRODUCED_TODAY][self._UNITS] = self._UNIT_KWH
                    if round(hp_dhw_energy, 3) >= round(previous_val, 3) or is_midnight_window:
                        self._ariston_sensors[self._PARAM_HP_DHW_PRODUCED_TODAY][self._VALUE] = hp_dhw_energy
                        self._LOGGER.debug(
                            f"HP ProducedEnergy DHW today: total={hp_dhw_energy} kWh; slots={len(hp_dhw_attrs)}")
                    else:
                        self._LOGGER.debug(f"Ignoring value drop: {hp_dhw_energy} is less than {previous_val}")
            except Exception as ex:
                self._LOGGER.warning(
                    f'Issue handling heat pump produced energy for DHW, {ex}')
                # NEVER call self._reset_sensor here; it forces the value to 0 and causes a spike

            try:
                # 1. Store the previous value to compare
                raw_previous_val = self._ariston_sensors[self._PARAM_HP_CH_CONSUMED_TODAY].get(self._VALUE)
                try:
                    previous_val = float(raw_previous_val) if raw_previous_val is not None else 0.0
                except (TypeError, ValueError):
                    previous_val = 0.0
    
                hp_ch_cons = 0
                hp_ch_cons_attrs = {}
                found_data = False

                for item in histogram_data:
                    if (item.get('tab') == 'ConsumedElectricity' and
                        item.get('period') == 'CurrentDay' and
                            item.get('series') == 'Heating'):
            
                        data_points = item.get('items', [])
                        if data_points:
                            for slot_idx, data_point in enumerate(data_points):
                                raw_point = data_point.get('y', 0)
                                try:
                                    point_val = float(raw_point)
                                except (TypeError, ValueError):
                                    continue
                                if point_val < 0:
                                    self._LOGGER.debug(
                                        "Ignoring negative ConsumedElectricity Heating slot %s=%s",
                                        data_point.get('x', ''),
                                        raw_point,
                                    )
                                    continue
                                found_data = True
                                hp_ch_cons_attrs[data_point.get('x', '')] = point_val
                                if slot_idx < elapsed_slot_count:
                                    hp_ch_cons += point_val
                        break

                # 2. Logic Guard: Only update if we found data AND it's not a suspicious drop
                # Exception: Allow a drop if it's the first hour of the day (genuine reset)
                is_midnight_window = datetime.datetime.now().hour == 0

                if found_data:
                    # Always update attributes so the stats import subscriber sees new slots.
                    # Only gate the VALUE update to avoid a suspicious total drop.
                    self._ariston_sensors[self._PARAM_HP_CH_CONSUMED_TODAY][self._ATTRIBUTES] = hp_ch_cons_attrs
                    self._ariston_sensors[self._PARAM_HP_CH_CONSUMED_TODAY][self._UNITS] = self._UNIT_KWH
                    if round(hp_ch_cons, 3) >= round(previous_val, 3) or is_midnight_window:
                        self._ariston_sensors[self._PARAM_HP_CH_CONSUMED_TODAY][self._VALUE] = hp_ch_cons
                    else:
                        self._LOGGER.debug(f"Ignoring value drop: {hp_ch_cons} is less than {previous_val}")
    
            except Exception as ex:
                self._LOGGER.warning(f'Issue handling heat pump consumed electricity, {ex}')
                # NEVER call self._reset_sensor here; it forces the value to 0 and causes a spike

            try:
                # Find CurrentDay ConsumedElectricity for DHW
                # 1. Store the previous value to compare
                raw_previous_val = self._ariston_sensors[self._PARAM_HP_DHW_CONSUMED_TODAY].get(self._VALUE)
                try:
                    previous_val = float(raw_previous_val) if raw_previous_val is not None else 0.0
                except (TypeError, ValueError):
                    previous_val = 0.0
                hp_dhw_cons = 0
                hp_dhw_cons_attrs = {}
                found_data = False

                for item in histogram_data:
                    if (item.get('tab') == 'ConsumedElectricity' and
                        item.get('period') == 'CurrentDay' and
                            item.get('series') == 'Dhw'):
                        data_points = item.get('items', [])
                        if data_points:
                            for slot_idx, data_point in enumerate(data_points):
                                raw_point = data_point.get('y', 0)
                                try:
                                    point_val = float(raw_point)
                                except (TypeError, ValueError):
                                    continue
                                if point_val < 0:
                                    self._LOGGER.debug(
                                        "Ignoring negative ConsumedElectricity DHW slot %s=%s",
                                        data_point.get('x', ''),
                                        raw_point,
                                    )
                                    continue
                                found_data = True
                                hp_dhw_cons_attrs[data_point.get('x', '')] = point_val
                                if slot_idx < elapsed_slot_count:
                                    hp_dhw_cons += point_val
                        break

                # 2. Logic Guard: Only update if we found data AND it's not a suspicious drop
                # Exception: Allow a drop if it's the first hour of the day (genuine reset)
                is_midnight_window = datetime.datetime.now().hour == 0

                if found_data:
                    # Always update attributes so the stats import subscriber sees new slots.
                    # Only gate the VALUE update to avoid a suspicious total drop.
                    self._ariston_sensors[self._PARAM_HP_DHW_CONSUMED_TODAY][self._ATTRIBUTES] = hp_dhw_cons_attrs
                    self._ariston_sensors[self._PARAM_HP_DHW_CONSUMED_TODAY][self._UNITS] = self._UNIT_KWH
                    if round(hp_dhw_cons, 3) >= round(previous_val, 3) or is_midnight_window:
                        self._ariston_sensors[self._PARAM_HP_DHW_CONSUMED_TODAY][self._VALUE] = hp_dhw_cons
                    else:
                        self._LOGGER.debug(f"Ignoring value drop: {hp_dhw_cons} is less than {previous_val}")
            except Exception as ex:
                self._LOGGER.warning(f'Issue handling heat pump consumed electricity for DHW, {ex}')

            # The 22:00-00:00 bin is filled in about an hour after it ends, so it
            # is only on PreviousDay. Same response as CurrentDay; no extra request.
            try:
                histogram_data = self._hp_energy_data.get("data", {}).get(
                    "asKwhRaw", {}).get("histogramData", [])
                if not getattr(self, "_logged_hp_histogram_periods", False):
                    periods = sorted({
                        str(item.get("period"))
                        for item in histogram_data
                        if isinstance(item, dict) and item.get("period")
                    })
                    self._LOGGER.info(
                        "HP energy histogram periods: %s",
                        ", ".join(periods) or "(none)",
                    )
                    self._logged_hp_histogram_periods = True
                # Log the raw bins once per local day (and after a restart) so
                # slot placement can be checked against what Ariston sends.
                log_day = datetime.date.today().isoformat()
                if getattr(self, "_logged_hp_histogram_day", None) != log_day:
                    self._logged_hp_histogram_day = log_day
                    for item in histogram_data:
                        if (
                            not isinstance(item, dict)
                            or item.get("tab") != "ConsumedElectricity"
                            or item.get("period") not in ("CurrentDay", "PreviousDay")
                        ):
                            continue
                        self._LOGGER.info(
                            "HP energy raw bins %s %s %s: %s",
                            item.get("tab"),
                            item.get("series"),
                            item.get("period"),
                            [
                                (point.get("x"), point.get("y"))
                                for point in (item.get("items") or [])
                                if isinstance(point, dict)
                            ],
                        )
                for tab, series, param in (
                    ("ProducedEnergy", "Heating", self._PARAM_HP_CH_PRODUCED_TODAY),
                    ("ProducedEnergy", "Dhw", self._PARAM_HP_DHW_PRODUCED_TODAY),
                    ("ConsumedElectricity", "Heating", self._PARAM_HP_CH_CONSUMED_TODAY),
                    ("ConsumedElectricity", "Dhw", self._PARAM_HP_DHW_CONSUMED_TODAY),
                ):
                    previous_slots = _histogram_period_slots(
                        histogram_data, tab, series, "PreviousDay"
                    )
                    if previous_slots is None or param not in self._ariston_sensors:
                        continue
                    self._ariston_sensors[param]["previous_day_slots"] = previous_slots
                    # CurrentDay by position too. Position 0 is not today's
                    # 00:00-02:00 bin, so it cannot be placed from the filled-bin
                    # dict that the today sensors expose as attributes.
                    current_slots = _histogram_period_slots(
                        histogram_data, tab, series, "CurrentDay"
                    )
                    if current_slots is not None:
                        self._ariston_sensors[param]["current_day_slots"] = current_slots
            except Exception as ex:
                self._LOGGER.warning(
                    "Issue reading previous-day heat pump energy slots, %s", ex
                )

            # Compute COP sensors (Coefficient of Performance = Produced / Consumed)
            try:
                ch_produced = self._ariston_sensors[self._PARAM_HP_CH_PRODUCED_TODAY][self._VALUE]
                ch_consumed = self._ariston_sensors[self._PARAM_HP_CH_CONSUMED_TODAY][self._VALUE]
                self._ariston_sensors[self._PARAM_HP_CH_COP][self._UNITS] = self._UNIT_COP
                if ch_consumed and ch_consumed > 0 and ch_produced is not None:
                    ch_cop = round(ch_produced / ch_consumed, 2)
                    self._ariston_sensors[self._PARAM_HP_CH_COP][self._VALUE] = ch_cop
                    self._LOGGER.debug(f"HP CH COP: {ch_cop}")
                else:
                    self._ariston_sensors[self._PARAM_HP_CH_COP][self._VALUE] = None
            except Exception as ex:
                self._LOGGER.warn(f'Issue computing HP CH COP, {ex}')
                self._ariston_sensors[self._PARAM_HP_CH_COP][self._UNITS] = self._UNIT_COP
                self._ariston_sensors[self._PARAM_HP_CH_COP][self._VALUE] = None

            try:
                dhw_produced = self._ariston_sensors[self._PARAM_HP_DHW_PRODUCED_TODAY][self._VALUE]
                dhw_consumed = self._ariston_sensors[self._PARAM_HP_DHW_CONSUMED_TODAY][self._VALUE]
                self._ariston_sensors[self._PARAM_HP_DHW_COP][self._UNITS] = self._UNIT_COP
                if dhw_consumed and dhw_consumed > 0 and dhw_produced is not None:
                    dhw_cop = round(dhw_produced / dhw_consumed, 2)
                    self._ariston_sensors[self._PARAM_HP_DHW_COP][self._VALUE] = dhw_cop
                    self._LOGGER.debug(f"HP DHW COP: {dhw_cop}")
                else:
                    self._ariston_sensors[self._PARAM_HP_DHW_COP][self._VALUE] = None
            except Exception as ex:
                self._LOGGER.warn(f'Issue computing HP DHW COP, {ex}')
                self._ariston_sensors[self._PARAM_HP_DHW_COP][self._UNITS] = self._UNIT_COP
                self._ariston_sensors[self._PARAM_HP_DHW_COP][self._VALUE] = None

            # Compute total produced and consumed
            try:
                ch_produced = self._ariston_sensors[self._PARAM_HP_CH_PRODUCED_TODAY][self._VALUE]
                dhw_produced = self._ariston_sensors[self._PARAM_HP_DHW_PRODUCED_TODAY][self._VALUE]
                if ch_produced is not None and dhw_produced is not None:
                    total_produced = ch_produced + dhw_produced
                    self._ariston_sensors[self._PARAM_HP_TOTAL_PRODUCED_TODAY][self._VALUE] = total_produced
                    self._ariston_sensors[self._PARAM_HP_TOTAL_PRODUCED_TODAY][self._UNITS] = self._UNIT_KWH
                    self._LOGGER.debug(
                        f"HP Total Produced: {total_produced} kWh")
                else:
                    self._reset_sensor(self._PARAM_HP_TOTAL_PRODUCED_TODAY)
            except Exception as ex:
                self._LOGGER.warn(f'Issue computing HP total produced, {ex}')
                self._reset_sensor(self._PARAM_HP_TOTAL_PRODUCED_TODAY)

            try:
                ch_consumed = self._ariston_sensors[self._PARAM_HP_CH_CONSUMED_TODAY][self._VALUE]
                dhw_consumed = self._ariston_sensors[self._PARAM_HP_DHW_CONSUMED_TODAY][self._VALUE]
                if ch_consumed is not None and dhw_consumed is not None:
                    total_consumed = ch_consumed + dhw_consumed
                    self._ariston_sensors[self._PARAM_HP_TOTAL_CONSUMED_TODAY][self._VALUE] = total_consumed
                    self._ariston_sensors[self._PARAM_HP_TOTAL_CONSUMED_TODAY][self._UNITS] = self._UNIT_KWH
                    self._LOGGER.debug(
                        f"HP Total Consumed: {total_consumed} kWh")
                else:
                    self._reset_sensor(self._PARAM_HP_TOTAL_CONSUMED_TODAY)
            except Exception as ex:
                self._LOGGER.warn(f'Issue computing HP total consumed, {ex}')
                self._reset_sensor(self._PARAM_HP_TOTAL_CONSUMED_TODAY)

            # Compute overall COP
            try:
                total_produced = self._ariston_sensors[self._PARAM_HP_TOTAL_PRODUCED_TODAY][self._VALUE]
                total_consumed = self._ariston_sensors[self._PARAM_HP_TOTAL_CONSUMED_TODAY][self._VALUE]
                self._ariston_sensors[self._PARAM_HP_TOTAL_COP][self._UNITS] = self._UNIT_COP
                if total_consumed and total_consumed > 0 and total_produced is not None:
                    total_cop = round(total_produced / total_consumed, 2)
                    self._ariston_sensors[self._PARAM_HP_TOTAL_COP][self._VALUE] = total_cop
                    self._LOGGER.debug(f"HP Total COP: {total_cop}")
                else:
                    self._ariston_sensors[self._PARAM_HP_TOTAL_COP][self._VALUE] = None
            except Exception as ex:
                self._LOGGER.warn(f'Issue computing HP total COP, {ex}')
                self._ariston_sensors[self._PARAM_HP_TOTAL_COP][self._UNITS] = self._UNIT_COP
                self._ariston_sensors[self._PARAM_HP_TOTAL_COP][self._VALUE] = None

            # Lifetime entities are statistics-only anchors for importer-owned
            # backfilled long-term data; keep their runtime state stable.
            for lifetime_param in (
                self._PARAM_HP_CH_PRODUCED_LIFETIME,
                self._PARAM_HP_DHW_PRODUCED_LIFETIME,
                self._PARAM_HP_CH_CONSUMED_LIFETIME,
                self._PARAM_HP_DHW_CONSUMED_LIFETIME,
            ):
                if self._ariston_sensors[lifetime_param][self._VALUE] is None:
                    self._ariston_sensors[lifetime_param][self._VALUE] = 0
                self._ariston_sensors[lifetime_param][self._UNITS] = self._UNIT_KWH

    def _fetch_http_response(self, request_type):
        """HTTP fetch. Must not hold ``_data_lock`` — the poll scheduler uses that lock."""
        if request_type == self._REQUEST_MAIN:
            request_data = {
                "useCache": False,
                "items": [],
                "features": self._features
                }
            for param in self._MAP_ARISTON_ZONE_0_PARAMS.values():
                request_data['items'].append({"id": param, "zn":0})
            if self._zones:
                for zone in self._zones:
                    for param in self._MAP_ARISTON_MULTIZONE_PARAMS.values():
                        request_data['items'].append({"id": param, "zn":zone})
            return self._api_client.get_main_data(self._plant_id, request_data)

        if request_type == self._REQUEST_ERRORS:
            return self._api_client.get_errors(self._plant_id)

        if request_type == self._REQUEST_CH_SCHEDULE:
            return self._api_client.get_ch_schedule(self._plant_id)

        if request_type == self._REQUEST_DHW_SCHEDULE:
            return self._api_client.get_dhw_schedule(self._plant_id)

        if request_type == self._REQUEST_ADDITIONAL:
            return self._api_client.get_additional_data(
                self._plant_id, self._other_parameters)

        if request_type == self._REQUEST_HP_ENERGY:
            self._LOGGER.debug(
                "Fetching heat pump energy data for plant '%s' (features: %s)",
                self._plant_id,
                len(self._features),
            )
            resp = self._api_client.get_heat_pump_energy_data(
                self._plant_id, self._features)
            self._LOGGER.debug(
                "Fetched heat pump energy response status: %s",
                getattr(resp, "status_code", "unknown"),
            )
            return resp

        raise Exception(f"Unsupported request {request_type}")

    def _get_http_data(self, request_type=""):
        """Common fetching of http data"""
        self._login_session()
        if self._login and self._plant_id != "":
            # Network I/O stays outside _data_lock. Holding that lock across a
            # request (or a subscriber that waits on Home Assistant) blocks the
            # scheduler, and the scheduler used to cancel the next poll first.
            resp = self._fetch_http_response(request_type)
            with self._data_lock:
                self._store_data(resp, request_type)
            if request_type == self._REQUEST_HP_ENERGY:
                self._subscribers_sensors_inform_hp_slots()
            else:
                self._subscribers_sensors_inform()
        else:
            self._LOGGER.warning(f"Not properly logged in to read {request_type}")
            raise Exception(f"Not properly logged in to read {request_type}")
        self._LOGGER.info(f'Data read for {request_type}')
        return True


    def _arm_next_poll(self, retry_in):
        """Schedule the following poll cycle. Safe to call more than once."""
        if not self._started:
            return
        previous = self._timer_periodic_read
        self._timer_periodic_read = threading.Timer(retry_in, self._queue_get_data)
        self._timer_periodic_read.start()
        if previous is not None and previous is not self._timer_periodic_read:
            previous.cancel()

    def _queue_get_data(self):
        """Queue all request items.

        The next cycle is armed in ``finally`` so a lock wait, a log stall, or an
        exception cannot stop polling for good.
        """
        retry_in = self._get_period_time
        try:
            if not self._data_lock.acquire(timeout=5):
                self._LOGGER.error(
                    "Ariston poll lock still held after 5s; skipping this request and retrying"
                )
                return
            try:
                if self._errors >= self._MAX_ERRORS:
                    # give a little rest to the system if too many errors
                    retry_in = self._get_period_time * self._WAIT_PERIOD_MULTIPLYER
                if not self.available or self._errors > 0:
                    # Initial or error situation, use main request
                    if (
                        self.available
                        and self._last_request == self._REQUEST_ADDITIONAL
                        and self._last_request in self._requests_lists[0]
                    ):
                        # Potential error with parameters where they are removed 1 by 1 request
                        request_to_send = self._last_request
                    else:
                        request_to_send = self._requests_lists[0][0]
                elif self._set_requests[self._REQUEST_MAIN]:
                    # Changing parameters
                    request_to_send = self._REQUEST_MAIN
                elif self._set_requests[self._REQUEST_ADDITIONAL]:
                    # Changing parameters
                    request_to_send = self._REQUEST_ADDITIONAL
                elif self._last_request in self._requests_lists[0]:
                    # High prio more frequent (e.g. current temperatures, flame, errors)
                    last_index = self._requests_lists[0].index(self._last_request)
                    if len(self._requests_lists[0]) <= last_index + 1:
                        # Last request was the last item
                        if self._requests_lists[1]:
                            if self._last_request_low_prio in self._requests_lists[1]:
                                last_index_low_prio = self._requests_lists[1].index(
                                    self._last_request_low_prio
                                )
                            else:
                                # A previous cycle stored a high-priority request here.
                                last_index_low_prio = len(self._requests_lists[1]) - 1
                            if len(self._requests_lists[1]) <= last_index_low_prio + 1:
                                request_to_send = self._requests_lists[1][0]
                            else:
                                request_to_send = self._requests_lists[1][last_index_low_prio + 1]
                            self._last_request_low_prio = request_to_send
                        else:
                            request_to_send = self._requests_lists[0][0]
                    else:
                        request_to_send = self._requests_lists[0][last_index + 1]
                elif self._requests_lists[1] and self._last_request in self._requests_lists[1]:
                    # Continue low-priority rotation (schedules, hp_energy).
                    last_index_low_prio = self._requests_lists[1].index(self._last_request)
                    if len(self._requests_lists[1]) <= last_index_low_prio + 1:
                        request_to_send = self._requests_lists[0][0]
                    else:
                        request_to_send = self._requests_lists[1][last_index_low_prio + 1]
                        self._last_request_low_prio = request_to_send
                else:
                    request_to_send = self._requests_lists[0][0]
                self._last_request = request_to_send

                if self._started:
                    self._timer_queue_delay = threading.Timer(
                        self._TIME_SPLIT, self._control_availability_state, [request_to_send]
                    )
                    self._timer_queue_delay.start()
                    self._LOGGER.info(
                        "Shall send next request in %s seconds, current request is %s",
                        retry_in,
                        request_to_send,
                    )
            finally:
                self._data_lock.release()
        except Exception as ex:
            self._LOGGER.exception("Ariston poll schedule failed: %s", ex)
        finally:
            self._arm_next_poll(retry_in)

    def _error_detected(self):
        """Error detected"""
        with self._lock:
            was_online = self.available
            self._errors += 1
            self._subscribers_statuses_inform()
            self._LOGGER.warning(f"Connection errors: {self._errors}")
            offline = not self.available
        if offline and was_online:
            self._clear_data()
            self._LOGGER.error("Ariston is offline: Too many errors")


    def _no_error_detected(self):
        """No errors detected"""
        with self._lock:
            was_offline = not self.available
            self._errors = 0
            self._subscribers_statuses_inform()
        if was_offline:
            self._LOGGER.info("No more errors")


    def _control_availability_state(self, request_type=""):
        """Control component availability"""
        try:
            result_ok = self._get_http_data(request_type)
            self._LOGGER.info(f"ariston action ok for {request_type}")
        except Exception as ex:
            self._error_detected()
            self._LOGGER.warning(f"ariston action nok for {request_type}: {ex}")
            return
        if result_ok:
            self._no_error_detected()
        return


    def _preparing_setting_http_data(self):
        """Preparing and setting http data"""
        self._login_session()
        with self._data_lock:
            if self._available and self._set_param:

                set_additional_params = []
                parameters = [key for key in self._set_param.keys()]

                for parameter in parameters:

                    try:

                        original_parameter, zone = self._zone_sensor_split(parameter)
                        set_value = self._set_param[parameter][self._SET_VALUE]
                        self._LOGGER.info(f'Setting {parameter} new value {self._set_param[parameter][self._VALUE]} [{set_value}]')
                        
                        if original_parameter == self._PARAM_MODE:

                            old_value = self._string_option_to_number(parameter, self._get_sensor_value(parameter))
                            self._api_client.set_plant_mode(
                                self._plant_id, set_value, old_value)
                            break

                        elif original_parameter == self._PARAM_CH_MODE:

                            old_value = self._string_option_to_number(parameter, self._get_sensor_value(parameter))
                            self._api_client.set_zone_mode(
                                self._plant_id, zone, set_value, old_value)
                            break

                        elif original_parameter == self._PARAM_DHW_MODE:

                            old_value = self._string_option_to_number(parameter, self._get_sensor_value(parameter))
                            self._api_client.set_dhw_mode(
                                self._plant_id, set_value, old_value)
                            break

                        elif original_parameter == self._PARAM_CH_SET_TEMPERATURE:
                            
                            comfort_old = self._get_sensor_value(self._zone_sensor_name(self._PARAM_CH_COMFORT_TEMPERATURE, zone))
                            comfort_new = self._ariston_sensors[self._zone_sensor_name(self._PARAM_CH_COMFORT_TEMPERATURE, zone)][self._VALUE]
                            economy_old= self._get_sensor_value(self._zone_sensor_name(self._PARAM_CH_ECONOMY_TEMPERATURE, zone)) 
                            economy_new = self._ariston_sensors[self._zone_sensor_name(self._PARAM_CH_ECONOMY_TEMPERATURE, zone)][self._VALUE]
                            set_temp = self._get_sensor_value(self._zone_sensor_name(self._PARAM_CH_SET_TEMPERATURE, zone))
                            if set_temp == economy_old and self._get_sensor_value(self._PARAM_CH_MODE) == "Time program":
                                economy_new = set_value
                            else:
                                comfort_new = set_value
                            self._api_client.set_zone_temperatures(
                                self._plant_id,
                                zone,
                                new_payload={"comf": comfort_new,
                                             "econ": economy_new},
                                old_payload={"comf": comfort_old,
                                             "econ": economy_old},
                            )
                            break

                        elif original_parameter == self._PARAM_CH_COMFORT_TEMPERATURE:
                            
                            comfort_old = self._get_sensor_value(self._zone_sensor_name(self._PARAM_CH_COMFORT_TEMPERATURE, zone))
                            economy_old= self._get_sensor_value(self._zone_sensor_name(self._PARAM_CH_ECONOMY_TEMPERATURE, zone)) 
                            economy_new = self._ariston_sensors[self._zone_sensor_name(self._PARAM_CH_ECONOMY_TEMPERATURE, zone)][self._VALUE]
                            self._api_client.set_zone_temperatures(
                                self._plant_id,
                                zone,
                                new_payload={"comf": set_value,
                                             "econ": economy_new},
                                old_payload={"comf": comfort_old,
                                             "econ": economy_old},
                            )
                            break

                        elif original_parameter == self._PARAM_CH_ECONOMY_TEMPERATURE:
                            
                            comfort_old = self._get_sensor_value(self._zone_sensor_name(self._PARAM_CH_COMFORT_TEMPERATURE, zone))
                            comfort_new = self._ariston_sensors[self._zone_sensor_name(self._PARAM_CH_COMFORT_TEMPERATURE, zone)][self._VALUE]
                            economy_old= self._get_sensor_value(self._zone_sensor_name(self._PARAM_CH_ECONOMY_TEMPERATURE, zone)) 
                            self._api_client.set_zone_temperatures(
                                self._plant_id,
                                zone,
                                new_payload={"comf": comfort_new,
                                             "econ": set_value},
                                old_payload={"comf": comfort_old,
                                             "econ": economy_old},
                            )
                            break

                        elif original_parameter == self._PARAM_DHW_SET_TEMPERATURE:

                            old_value = self._get_sensor_value(parameter) 
                            self._api_client.set_dhw_temp(
                                self._plant_id, set_value, old_value)
                            break

                        elif original_parameter == self._PARAM_DHW_COMFORT_TEMPERATURE:

                            comfort_old = self._get_sensor_value(self._PARAM_DHW_COMFORT_TEMPERATURE) 
                            economy_old= self._get_sensor_value(self._PARAM_DHW_ECONOMY_TEMPERATURE) 
                            economy_new = self._ariston_sensors[self._PARAM_DHW_ECONOMY_TEMPERATURE][self._VALUE]
                            self._api_client.set_dhw_timeprog_temps(
                                self._plant_id,
                                new_payload={"comf": set_value,
                                             "econ": economy_new},
                                old_payload={"comf": comfort_old,
                                             "econ": economy_old},
                            )
                            break

                        elif original_parameter == self._PARAM_DHW_ECONOMY_TEMPERATURE:

                            comfort_old = self._get_sensor_value(self._PARAM_DHW_COMFORT_TEMPERATURE)
                            comfort_new = self._ariston_sensors[self._PARAM_DHW_COMFORT_TEMPERATURE][self._VALUE]
                            economy_old= self._get_sensor_value(self._PARAM_DHW_ECONOMY_TEMPERATURE) 
                            self._api_client.set_dhw_timeprog_temps(
                                self._plant_id,
                                new_payload={"comf": comfort_new,
                                             "econ": set_value},
                                old_payload={"comf": comfort_old,
                                             "econ": economy_old},
                            )
                            break

                        elif original_parameter in self._LIST_ARISTON_WEB_PARAMS:

                            # Many parameters in one request
                            
                            set_additional_params.append(
                                {
                                    "id": self._MAP_ARISTON_WEB_MENU_PARAMS[parameter],
                                    "value": set_value,
                                    "prevValue": self._string_option_to_number(parameter, self._get_sensor_value(parameter))
                                }
                            )

                        else:
                            self._LOGGER.error(f"Unsupported parameter to set {parameter}")
                            raise Exception(f"Unsupported parameter to set {parameter}")

                    except Exception as ex:
                        self._LOGGER.warning(f"Problem setting {parameter}: {ex}")
                        del self._set_param[parameter]
                        continue

                    self._set_param[parameter][self._ATTEMPT] += 1
                    if self._set_param[parameter][self._ATTEMPT] > self._max_set_retries:
                        del self._set_param[parameter]

                else:
                    try:
                        if set_additional_params:
                            self._api_client.submit_additional_params(
                                self._plant_id, set_additional_params)
                    except Exception as ex:
                        self._LOGGER.warning(f"Problem setting multiple parameters: {ex}")

                self._subscribers_sensors_inform()
                self._subscribers_statuses_inform()
                self._reset_set_requests()

                if self._set_param:
                    self._timer_set_delay.cancel()
                    if self._started:
                        self._LOGGER.info(f"Attempting to set parameter values in {self._set_period_time} seconds")
                        self._timer_set_delay = threading.Timer(self._set_period_time, self._preparing_setting_http_data)
                        self._timer_set_delay.start()
                

    def _reset_set_requests(self):
        self._set_requests = {request: False for request in self._MAP_REQUEST}
        for parameter in self._set_param:
            self._set_requests[self._get_request_for_parameter(parameter)] = True


    def _is_digit_string(self, text):
        try:
            value = float(text)
            return value
        except ValueError:
            return None


    def _string_option_to_number(self, sensor, value):
        if self._ariston_sensors[sensor][self._OPTIONS_TXT]:
            index = self._ariston_sensors[sensor][self._OPTIONS_TXT].index(value)
            return self._ariston_sensors[sensor][self._OPTIONS][index]
        return self._ariston_sensors[sensor][self._VALUE]


    def set_http_data(self, **parameter_list: Union[str, int, float, bool]) -> None:
        """
        Set data over http, where **parameter_list excepts parameters and wanted values.

        Supported parameters and their values are specified in supported_sensors_set_values method

        Supported values must be viewed in the property 'supported_sensors_set_values',
        which are generated dynamically based on reported values.

        Example:
            set_http_data(mode='OFF',internet_time="ON")
        """

        if self._main_data != {}:
            with self._data_lock:
                # First check values and pre-process the value
                bad_values = {}
                for parameter, value in parameter_list.items():
                    if parameter not in self._SENSOR_SET_LIST:
                        bad_values[parameter] = value
                        continue
                    if self._ariston_sensors[parameter][self._OPTIONS_TXT] != None:
                        if value in self._ariston_sensors[parameter][self._OPTIONS_TXT]:
                            set_value = self._string_option_to_number(parameter, value)
                            if value != self._ariston_sensors[parameter][self._VALUE]:
                                self._set_param[parameter] = {self._VALUE: value, self._SET_VALUE: set_value, self._ATTEMPT: 0}
                                self._ariston_sensors[parameter][self._VALUE] = value
                        else:
                            bad_values[parameter] = value
                    if self._is_digit_string(value) != None:
                        value = self._is_digit_string(value)
                        if self._ariston_sensors[parameter][self._MIN] != None and \
                            self._ariston_sensors[parameter][self._MAX] != None and \
                            self._ariston_sensors[parameter][self._STEP] != None and \
                            value >= self._ariston_sensors[parameter][self._MIN] and \
                            value <= self._ariston_sensors[parameter][self._MAX]:
                            if self._ariston_sensors[parameter][self._STEP] == 0.5:
                                value = round(value * 2.0) / 2.0
                            else:
                                value = round(value)
                            if value != self._ariston_sensors[parameter][self._VALUE]:
                                self._set_param[parameter] = {self._VALUE: value, self._SET_VALUE: value, self._ATTEMPT: 0}
                                self._ariston_sensors[parameter][self._VALUE] = value
                        else:
                            bad_values[parameter] = value

                self._timer_set_delay.cancel()
                if self._started:
                    self._timer_set_delay = threading.Timer(self._TIME_SPLIT, self._preparing_setting_http_data)
                    self._timer_set_delay.start()

                if bad_values:
                    self._LOGGER.error(f"Unsupported parameters to be set: {bad_values}")
                    raise Exception(f"Unsupported parameters to be set: {bad_values}")

        else:
            self._LOGGER.warning("Connection data error, problem to set data")
            raise Exception("Connection data error, problem to set data")

    def _clear_data(self):
        with self._plant_id_lock:
            self._login = False
        self._features = {}
        self._main_data = {}
        self._additional_data = {}
        self._error_data = {}
        self._ch_schedule_data = {}
        self._dhw_schedule_data = {}
        self._set_param = {}
        self._last_dhw_storage_temp = None
        self._zones = []
        for sensor in self._ariston_sensors:
            self._reset_sensor(sensor)
        self._reset_set_requests()
        self._subscribers_sensors_inform()
        self._subscribers_statuses_inform()

    def start(self) -> None:
        """Start communication with the server."""
        self._started = True
        self._LOGGER.info("Connection started (integration %s)", self.version)
        self._timer_periodic_read = threading.Timer(self._TIME_SPLIT, self._queue_get_data)
        self._timer_periodic_read.start()


    def stop(self) -> None:
        """Stop communication with the server."""
        self._started = False
        self._timer_periodic_read.cancel()
        self._timer_queue_delay.cancel()

        if self._login and self.available:
            self._api_client.logout()
        self._api_client.close()
        self._clear_data()
        self._subscribers_statuses_inform()
        self._LOGGER.info("Connection stopped")
