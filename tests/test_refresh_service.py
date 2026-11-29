from custom_components.grenton_objects import entities_to_refresh

ENTITIES = {
    "climate.termostat_salon_grenton": "salon",
    "climate.termostat_garaz_grenton": "garaz",
    "switch.zawor_ogrzewania_salon": "zawor",
    "sensor.climate_like_name": "sensor",
}


def test_bare_domain_selects_every_entity_of_that_domain():
    assert sorted(entities_to_refresh(ENTITIES, "climate")) == ["garaz", "salon"]


def test_comma_separated_entity_ids():
    assert entities_to_refresh(ENTITIES, "climate.termostat_salon_grenton, switch.zawor_ogrzewania_salon") == ["salon", "zawor"]


def test_unknown_entity_is_skipped():
    assert entities_to_refresh(ENTITIES, "climate.nie_ma_takiego, climate.termostat_garaz_grenton") == ["garaz"]


def test_domain_match_needs_the_dot():
    assert entities_to_refresh(ENTITIES, "clim") == []
