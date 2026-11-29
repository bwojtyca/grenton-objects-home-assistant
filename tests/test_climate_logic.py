import pytest
from custom_components.grenton_objects.climate import GrentonClimate, parse_status
from homeassistant.components.climate import HVACAction, HVACMode
from tests.helpers import MockApiClient, MockHass


def create_obj(grenton_id="CLU220000000->THE0000", response_data=None, captured_command=None):
    if response_data is None:
        response_data = {"status": "ok"}
    api_client = MockApiClient(response_data=response_data, captured_command=captured_command)
    obj = GrentonClimate(
        api_endpoint="http://fake-api",
        grenton_id=grenton_id,
        object_name="Test obj",
        auto_update=False,
        update_interval=5,
        api_client=api_client
    )
    obj._initialized = True
    obj.hass = MockHass()
    obj.async_write_ha_state = lambda: None

    return obj

@pytest.mark.asyncio
async def test_async_set_temperature():
    captured_command = {}
    obj = create_obj(response_data={"status": "ok"}, captured_command=captured_command)
    await obj.async_set_temperature(temperature=20)

    assert captured_command["value"] == {
        "command": "CLU220000000:execute(0, 'THE0000:set(8, 0)')", "command_2": "CLU220000000:execute(0, 'THE0000:set(3, 20)')"
    }
    assert obj._target_temperature == 20
    assert obj._last_command_time == 123.456
    assert obj.unique_id == "grenton_THE0000"

@pytest.mark.asyncio
async def test_async_set_hvac_mode_heat():
    captured_command = {}
    obj = create_obj(response_data={"status": "ok"}, captured_command=captured_command)
    await obj.async_set_hvac_mode(HVACMode.HEAT)

    assert captured_command["value"] == {
        "command": "CLU220000000:execute(0, 'THE0000:execute(0, 0)')", "command_2": "CLU220000000:execute(0, 'THE0000:set(7, 0)')"
    }
    assert obj._last_command_time == 123.456
    assert obj.unique_id == "grenton_THE0000"
    assert obj._hvac_mode == HVACMode.HEAT

@pytest.mark.asyncio
async def test_async_set_hvac_mode_cool():
    captured_command = {}
    obj = create_obj(response_data={"status": "ok"}, captured_command=captured_command)
    await obj.async_set_hvac_mode(HVACMode.COOL)

    assert captured_command["value"] == {
        "command": "CLU220000000:execute(0, 'THE0000:execute(0, 0)')", "command_2": "CLU220000000:execute(0, 'THE0000:set(7, 1)')"
    }
    assert obj._last_command_time == 123.456
    assert obj.unique_id == "grenton_THE0000"
    assert obj._hvac_mode == HVACMode.COOL

EXPECTED_QUERY = {
    "status": "return CLU220000000:execute(0, '"
    'tostring(THE0000:get(6)).."|"..tostring(THE0000:get(7)).."|"..tostring(THE0000:get(3)).."|"..'
    'tostring(THE0000:get(12)).."|"..tostring(THE0000:get(14)).."|"..tostring(THE0000:get(13)).."|"..'
    'tostring(THE0000:get(8)).."|"..tostring(THE0000:get(5)).."|"..tostring(THE0000:get(4))'
    "')"
}


def status(state=1, direction=0, point=22.0, target=22.0, current=21.5, out=0.0, mode=0, hysteresis=0.5, holiday=17.0):
    return {"status": "|".join(str(v) for v in (state, direction, point, target, current, out, mode, hysteresis, holiday))}


@pytest.mark.asyncio
async def test_async_update_reads_all_features_in_one_query():
    captured_command = {}
    obj = create_obj(response_data=status(state=1, direction=1, point=22, target=22, current=19), captured_command=captured_command)
    await obj.async_update()

    assert captured_command["value"] == EXPECTED_QUERY
    assert obj._last_command_time is None
    assert obj.unique_id == "grenton_THE0000"
    assert obj._hvac_mode == HVACMode.COOL
    assert obj.target_temperature == 22
    assert obj.current_temperature == 19


@pytest.mark.asyncio
async def test_target_is_point_value_and_heat_up_shows_as_attribute():
    obj = create_obj(response_data=status(point=22.0, target=22.5, mode=3))
    await obj.async_update()

    assert obj.target_temperature == 22.0
    attributes = obj.extra_state_attributes
    assert attributes["effective_target_temperature"] == 22.5
    assert attributes["grenton_mode"] == "heat_up"
    assert attributes["hysteresis"] == 0.5
    assert attributes["holiday_mode_temperature"] == 17.0


@pytest.mark.asyncio
async def test_hvac_action_follows_control_output():
    obj = create_obj(response_data=status(out=1.0))
    await obj.async_update()
    assert obj.hvac_action == HVACAction.HEATING

    obj = create_obj(response_data=status(out=0.0))
    await obj.async_update()
    assert obj.hvac_action == HVACAction.IDLE

    obj = create_obj(response_data=status(direction=1, out=1.0))
    await obj.async_update()
    assert obj.hvac_action == HVACAction.COOLING

    obj = create_obj(response_data=status(state=0, out=1.0))
    await obj.async_update()
    assert obj.hvac_mode == HVACMode.OFF
    assert obj.hvac_action == HVACAction.OFF


@pytest.mark.asyncio
async def test_nil_feature_becomes_none():
    obj = create_obj(response_data={"status": "1|0|22.0|22.0|nil|0.0|0|0.5|17.0"})
    await obj.async_update()
    assert obj.current_temperature is None
    assert obj.target_temperature == 22.0


@pytest.mark.asyncio
async def test_malformed_status_is_a_failed_poll_and_keeps_last_values():
    obj = create_obj(response_data=status(point=21.0))
    await obj.async_update()
    assert obj.target_temperature == 21.0

    obj._api_client = MockApiClient(response_data={"status": None})
    await obj.async_update()
    assert obj.target_temperature == 21.0
    assert obj._consecutive_failures == 1

    obj._api_client = MockApiClient(response_data={"status": "1|0|22"})
    await obj.async_update()
    assert obj.target_temperature == 21.0
    assert obj._consecutive_failures == 2


def test_parse_status_rejects_wrong_field_count():
    with pytest.raises(ValueError):
        parse_status("1|2|3")
