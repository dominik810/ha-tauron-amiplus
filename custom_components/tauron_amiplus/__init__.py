"""Local replacement for Tauron AMIplus config entries."""

from homeassistant.core import callback
from homeassistant.helpers.start import async_at_started

from .const import CONF_METER_ID, CONF_METER_NAME, PLATFORMS
from .coordinator import Coordinator


async def async_setup_entry(hass, entry):
    coordinator = Coordinator(hass, entry)
    entry.runtime_data = coordinator
    try:
        await coordinator.restore()
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    except BaseException:
        await coordinator.close()
        raise
    entry.async_on_unload(entry.add_update_listener(_reload))

    @callback
    def start(_hass):
        coordinator.first_task = entry.async_create_background_task(
            hass, coordinator.async_refresh(), "tauron-initial-refresh"
        )

    entry.async_on_unload(async_at_started(hass, start))
    return True


async def _reload(hass, entry):
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass, entry):
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    await entry.runtime_data.close()
    return True


async def async_migrate_entry(hass, entry):
    from .const import CONF_SHOW_GENERATION, CONF_STORE_STATISTICS

    if entry.version > 3:
        return False
    data, options = dict(entry.data), dict(entry.options)
    if entry.version == 1:
        options.setdefault(CONF_SHOW_GENERATION, data.pop(CONF_SHOW_GENERATION, False))
    data[CONF_METER_NAME] = data.get(CONF_METER_NAME) or data[CONF_METER_ID]
    options.setdefault(CONF_STORE_STATISTICS, True)
    hass.config_entries.async_update_entry(entry, data=data, options=options, version=3)
    return True


async def async_remove_entry(hass, entry):
    from homeassistant.helpers.storage import Store

    from .const import DOMAIN

    await Store(hass, 1, f"{DOMAIN}.progress.{entry.entry_id}").async_remove()
