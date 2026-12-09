"""Advertise HP energy statistics to Developer tools → Statistics."""
from homeassistant.core import HomeAssistant

from .const import DATA_ARISTON, DEVICES, DOMAIN, HP_ENERGY_LIFETIME_PARAMS
from .sensor import hp_energy_external_statistic_id, sensors_default

try:
    from homeassistant.components.recorder.models import StatisticMeanType

    _MEAN_NONE = StatisticMeanType.NONE
except Exception:  # noqa: BLE001
    _MEAN_NONE = 0


def list_statistic_ids(
    hass: HomeAssistant,
    statistic_ids: set[str] | None = None,
    statistic_type: str | None = None,
) -> dict:
    """Return hourly HP energy statistic metadata for the statistics table.

    The recorder only asks integrations for ids that are not already in the
    database. Listing them here keeps the rows visible even when that lookup
    misses an external id.
    """
    if statistic_type == "mean":
        return {}

    devices = hass.data.get(DATA_ARISTON, {}).get(DEVICES, {})
    result = {}
    for device_name in devices:
        for param in HP_ENERGY_LIFETIME_PARAMS:
            statistic_id = hp_energy_external_statistic_id(device_name, param)
            if statistic_ids is not None and statistic_id not in statistic_ids:
                continue
            result[statistic_id] = {
                "has_mean": False,
                "mean_type": _MEAN_NONE,
                "has_sum": True,
                "name": f"{device_name} hourly {sensors_default[param][0]}",
                "source": DOMAIN,
                "statistic_id": statistic_id,
                "unit_class": "energy",
                "unit_of_measurement": "kWh",
            }
    return result
