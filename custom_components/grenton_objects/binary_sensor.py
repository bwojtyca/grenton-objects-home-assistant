"""
==================================================
Author: Jan Nalepka
Script version: 3.1
Date: 01.10.2025
Repository: https://github.com/jnalepka/grenton-objects-home-assistant
==================================================
"""

import aiohttp
from .const import (
    CONF_API_ENDPOINT,
    CONF_GRENTON_ID,
    CONF_OBJECT_NAME,
    CONF_GRENTON_TYPE,
    CONF_GRENTON_TYPE_DIN,
    CONF_DEVICE_CLASS,
    CONF_AUTO_UPDATE,
    CONF_UPDATE_INTERVAL,
    DEFAULT_UPDATE_INTERVAL,
    DOMAIN,
    SATEL_UNKNOWN_VALUE,
)
from .api import get_api_client, GrentonApiError
from .mixins import GrentonPollingMixin
import logging
from homeassistant.components.binary_sensor import (
    BinarySensorEntity
)
from homeassistant.const import (STATE_ON, STATE_OFF)

_LOGGER = logging.getLogger(__name__)

async def async_setup_entry(hass, config_entry, async_add_entities):
    api_endpoint = config_entry.options.get(CONF_API_ENDPOINT, config_entry.data.get(CONF_API_ENDPOINT))
    grenton_id = config_entry.data.get(CONF_GRENTON_ID)
    object_name = config_entry.data.get(CONF_OBJECT_NAME)
    grenton_type = config_entry.options.get(CONF_GRENTON_TYPE, config_entry.data.get(CONF_GRENTON_TYPE, CONF_GRENTON_TYPE_DIN))
    device_class = config_entry.options.get(CONF_DEVICE_CLASS, config_entry.data.get(CONF_DEVICE_CLASS))
    auto_update = config_entry.options.get(CONF_AUTO_UPDATE, config_entry.data.get(CONF_AUTO_UPDATE, True))
    update_interval = config_entry.options.get(CONF_UPDATE_INTERVAL, config_entry.data.get(CONF_UPDATE_INTERVAL, DEFAULT_UPDATE_INTERVAL))

    api_client = get_api_client(hass, api_endpoint)
    entity = GrentonBinarySensor(api_endpoint, grenton_id, object_name, grenton_type, device_class, auto_update, update_interval, api_client)
    async_add_entities([entity], True)
    
    if DOMAIN not in hass.data:
        hass.data[DOMAIN] = {"entities": {}}

    hass.data[DOMAIN]["entities"][entity.entity_id] = entity

class GrentonBinarySensor(GrentonPollingMixin, BinarySensorEntity):
    def __init__(self, api_endpoint, grenton_id, object_name, grenton_type, device_class, auto_update, update_interval, api_client):
        self._api_endpoint = api_endpoint
        self._grenton_id = grenton_id
        self._object_name = object_name
        self._grenton_type = grenton_type
        self._device_class = device_class or None
        self._unique_id = f"grenton_{grenton_id.split('->')[1]}"
        self._state = None
        self._auto_update = auto_update
        self._update_interval = update_interval
        self._unsub_interval = None
        self._initialized = False
        self._api_client = api_client

    async def async_force_state(self, state: int):
        if state == SATEL_UNKNOWN_VALUE:
            self._state = None
        else:
            self._state = STATE_ON if state == 1 else STATE_OFF
        self.async_write_ha_state()

    @property
    def name(self):
        return self._object_name

    @property
    def unique_id(self):
        return self._unique_id

    @property
    def is_on(self):
        if self._state is None:
            return None
        return self._state == STATE_ON

    @property
    def device_class(self):
        return self._device_class

    @property
    def should_poll(self):
        return False

    async def async_update(self):
        if not self._initialized:
            return

        try:
            grenton_id_part_0, grenton_id_part_1 = self._grenton_id.split('->')
            command = {"status": f"return {grenton_id_part_0}:execute(0, '{grenton_id_part_1}:get(0)')"}
            data = await self._api_client.get_status(command)
            self._handle_update_success()
            status = data.get("status")
            if status == SATEL_UNKNOWN_VALUE:
                # Satel objects report -1 when the state is not yet known; keep it unknown
                self._state = None
            elif status == 0:
                self._state = STATE_OFF
            else:
                self._state = STATE_ON
            self.async_write_ha_state()
        except (aiohttp.ClientError, GrentonApiError) as ex:
            self._handle_update_failure(ex)