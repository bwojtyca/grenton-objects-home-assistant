"""
==================================================
Author: Jan Nalepka
Script version: 3.3
Date: 20.10.2025
Repository: https://github.com/jnalepka/grenton-objects-home-assistant
==================================================
"""

import aiohttp
from .const import (
    CONF_API_ENDPOINT,
    CONF_GRENTON_ID,
    CONF_OBJECT_NAME,
    CONF_UPDATE_INTERVAL, 
    DEFAULT_UPDATE_INTERVAL,
    DOMAIN
)
from .api import get_api_client, GrentonApiError
from .mixins import GrentonPollingMixin, is_within_debounce
import logging
from homeassistant.components.climate import (
    ClimateEntity,
    HVACAction,
    HVACMode,
    ClimateEntityFeature
)
from homeassistant.const import UnitOfTemperature
from homeassistant.exceptions import HomeAssistantError

_LOGGER = logging.getLogger(__name__)

# Thermostat features read in one round trip, in this order. Gluing the get()
# calls into one Lua expression costs the gate a single CLU round trip instead
# of one per feature (measured: 9 features in ~60 ms).
_STATE = 6
_CONTROL_DIRECTION = 7
_POINT_VALUE = 3            # the setpoint the user sets; what HA shows and writes
_TARGET_TEMP = 12           # effective target, includes HeatUp / holiday / schedule
_CURRENT_TEMP = 14
_CONTROL_OUT_VALUE = 13     # value on the control output, i.e. the valve
_MODE = 8
_HYSTERESIS = 5
_HOLIDAY_MODE_VALUE = 4
POLLED_FEATURES = (
    _STATE, _CONTROL_DIRECTION, _POINT_VALUE, _TARGET_TEMP, _CURRENT_TEMP,
    _CONTROL_OUT_VALUE, _MODE, _HYSTERESIS, _HOLIDAY_MODE_VALUE,
)
FEATURE_SEPARATOR = "|"

# Grenton thermostat Mode feature.
GRENTON_MODE_NAMES = {0: "manual", 1: "holiday", 2: "schedule", 3: "heat_up"}


def build_status_expression(object_name: str) -> str:
    """Lua expression that returns every polled feature joined by the separator."""
    joiner = f'.."{FEATURE_SEPARATOR}"..'
    return joiner.join(f"tostring({object_name}:get({index}))" for index in POLLED_FEATURES)


def parse_status(raw) -> dict[int, float | None]:
    """Split the joined status into {feature index: number or None}.

    Raises ValueError when the answer does not have one field per feature, so a
    malformed reply counts as a failed poll instead of blanking the entity.
    """
    if not isinstance(raw, str):
        raise ValueError(f"unexpected thermostat status: {raw!r}")
    fields = raw.split(FEATURE_SEPARATOR)
    if len(fields) != len(POLLED_FEATURES):
        raise ValueError(f"expected {len(POLLED_FEATURES)} fields, got {raw!r}")
    values: dict[int, float | None] = {}
    for index, field in zip(POLLED_FEATURES, fields):
        try:
            values[index] = float(field)
        except ValueError:
            values[index] = None
    return values

async def async_setup_entry(hass, config_entry, async_add_entities):
    api_endpoint = config_entry.options.get(CONF_API_ENDPOINT, config_entry.data.get(CONF_API_ENDPOINT))
    grenton_id = config_entry.data.get(CONF_GRENTON_ID)
    object_name = config_entry.data.get(CONF_OBJECT_NAME)
    auto_update = True
    update_interval = config_entry.options.get(CONF_UPDATE_INTERVAL, config_entry.data.get(CONF_UPDATE_INTERVAL, DEFAULT_UPDATE_INTERVAL))

    api_client = get_api_client(hass, api_endpoint)
    entity = GrentonClimate(api_endpoint, grenton_id, object_name, auto_update, update_interval, api_client)
    async_add_entities([entity], True)

    if DOMAIN not in hass.data:
        hass.data[DOMAIN] = {"entities": {}}

    hass.data[DOMAIN]["entities"][entity.entity_id] = entity

class GrentonClimate(GrentonPollingMixin, ClimateEntity):
    _enable_turn_on_off_backwards_compatibility = False
    
    def __init__(self, api_endpoint, grenton_id, object_name, auto_update, update_interval, api_client):
        self._api_endpoint = api_endpoint
        self._grenton_id = grenton_id
        self._name = object_name
        self._current_temperature = None
        self._target_temperature = None
        self._effective_target_temperature = None
        self._control_output = None
        self._grenton_mode = None
        self._hysteresis = None
        self._holiday_mode_temperature = None
        self._hvac_mode = HVACMode.OFF
        self._hvac_modes = [HVACMode.OFF, HVACMode.HEAT, HVACMode.COOL]
        self._unique_id = f"grenton_{grenton_id.split('->')[1]}"
        self._temperature_unit = UnitOfTemperature.CELSIUS
        self._supported_features = (
            ClimateEntityFeature.TARGET_TEMPERATURE
            | ClimateEntityFeature.TURN_ON
            | ClimateEntityFeature.TURN_OFF
        )
        self._last_command_time = None
        self._auto_update = auto_update
        self._update_interval = update_interval
        self._unsub_interval = None
        self._initialized = False
        self._api_client = api_client

    async def async_force_therm_state(self, state: int, direction: int):
        self._hvac_mode = HVACMode.OFF if state == 0 else (HVACMode.COOL if direction == 1 else HVACMode.HEAT)
        self.async_write_ha_state()

    async def async_force_therm_target_temp(self, temp: float):
        self._target_temperature = temp
        self.async_write_ha_state()

    async def async_force_therm_current_temp(self, temp: float):
        self._current_temperature = temp
        self.async_write_ha_state()

    @property
    def name(self):
        return self._name

    @property
    def temperature_unit(self):
        return self._temperature_unit

    @property
    def current_temperature(self):
        return self._current_temperature

    @property
    def target_temperature(self):
        return self._target_temperature

    @property
    def hvac_mode(self):
        return self._hvac_mode

    @property
    def hvac_modes(self):
        return self._hvac_modes

    @property
    def target_temperature_step(self):
        return 0.5

    @property
    def hvac_action(self):
        """What the thermostat is doing right now, from its control output."""
        if self._hvac_mode == HVACMode.OFF:
            return HVACAction.OFF
        if self._control_output is None:
            return None
        if self._control_output <= 0:
            return HVACAction.IDLE
        return HVACAction.COOLING if self._hvac_mode == HVACMode.COOL else HVACAction.HEATING

    @property
    def extra_state_attributes(self):
        return {
            "effective_target_temperature": self._effective_target_temperature,
            "grenton_mode": self._grenton_mode,
            "hysteresis": self._hysteresis,
            "holiday_mode_temperature": self._holiday_mode_temperature,
            "control_output": self._control_output,
        }

    @property
    def unique_id(self):
        return self._unique_id
    
    @property
    def supported_features(self):
        return self._supported_features
    
    @property
    def should_poll(self):
        return False


    async def async_set_temperature(self, **kwargs):
        try:
            grenton_id_part_0, grenton_id_part_1 = self._grenton_id.split('->')
            temperature = kwargs.get("temperature", 20)
            self._target_temperature = temperature
            command = {"command": f"{grenton_id_part_0}:execute(0, '{grenton_id_part_1}:set(8, 0)')"}
            command.update({"command_2": f"{grenton_id_part_0}:execute(0, '{grenton_id_part_1}:set(3, {temperature})')"})
            self._last_command_time = self.hass.loop.time() if self.hass is not None else None
            self.async_write_ha_state()
            
            await self._api_client.send_command(command)
        except (aiohttp.ClientError, GrentonApiError) as ex:
            raise HomeAssistantError(f"Failed to set the climate temperature: {ex}") from ex

    async def async_turn_on(self):
        await self.async_set_hvac_mode(HVACMode.HEAT)

    async def async_turn_off(self):
        await self.async_set_hvac_mode(HVACMode.OFF)

    async def async_set_hvac_mode(self, hvac_mode):
        try:
            grenton_id_part_0, grenton_id_part_1 = self._grenton_id.split('->')
            self._hvac_mode = hvac_mode
            command = {"command": f"{grenton_id_part_0}:execute(0, '{grenton_id_part_1}:execute(1, 0)')"}
            if hvac_mode == HVACMode.HEAT:
                command = {"command": f"{grenton_id_part_0}:execute(0, '{grenton_id_part_1}:execute(0, 0)')"}
                command.update({"command_2": f"{grenton_id_part_0}:execute(0, '{grenton_id_part_1}:set(7, 0)')"})
            elif hvac_mode == HVACMode.COOL:
                command = {"command": f"{grenton_id_part_0}:execute(0, '{grenton_id_part_1}:execute(0, 0)')"}
                command.update({"command_2": f"{grenton_id_part_0}:execute(0, '{grenton_id_part_1}:set(7, 1)')"})
            self._last_command_time = self.hass.loop.time() if self.hass is not None else None
            self.async_write_ha_state()
            
            await self._api_client.send_command(command)
        except (aiohttp.ClientError, GrentonApiError) as ex:
            raise HomeAssistantError(f"Failed to set the climate hvac_mode: {ex}") from ex
        

    async def async_update(self):
        if not self._initialized:
            return
        
        if is_within_debounce(self._last_command_time, self.hass):
            return
        
        try:
            clu_name, object_name = self._grenton_id.split('->')
            query = {"status": f"return {clu_name}:execute(0, '{build_status_expression(object_name)}')"}
            data = await self._api_client.get_status(query)
            values = parse_status(data.get("status"))
            self._handle_update_success()

            if is_within_debounce(self._last_command_time, self.hass):
                return

            self._apply_status(values)
            self.async_write_ha_state()
        except (aiohttp.ClientError, GrentonApiError, ValueError) as ex:
            self._handle_update_failure(ex)

    def _apply_status(self, values: dict[int, float | None]) -> None:
        state = values[_STATE]
        cooling = values[_CONTROL_DIRECTION] == 1
        self._hvac_mode = HVACMode.OFF if state == 0 else (HVACMode.COOL if cooling else HVACMode.HEAT)
        self._target_temperature = values[_POINT_VALUE]
        self._effective_target_temperature = values[_TARGET_TEMP]
        self._current_temperature = values[_CURRENT_TEMP]
        self._control_output = values[_CONTROL_OUT_VALUE]
        mode = values[_MODE]
        self._grenton_mode = GRENTON_MODE_NAMES.get(int(mode)) if mode is not None else None
        self._hysteresis = values[_HYSTERESIS]
        self._holiday_mode_temperature = values[_HOLIDAY_MODE_VALUE]
