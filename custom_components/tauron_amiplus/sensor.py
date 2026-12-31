"""Preserve legacy registry identities and Recorder metadata."""

from datetime import datetime

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.const import EntityCategory, UnitOfEnergy
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .billing import DATE_KEY, ENABLED, ENERGY_KEYS, MONEY_KEYS

from .const import (
    CONF_METER_ID,
    CONF_METER_NAME,
    CONF_SHOW_12_MONTHS,
    CONF_SHOW_BALANCED,
    CONF_SHOW_BALANCED_YEAR,
    CONF_SHOW_CONFIGURABLE,
    CONF_SHOW_CONFIGURABLE_DATE,
    CONF_SHOW_GENERATION,
    CONST_URL_SERVICE,
    DEFAULT_NAME,
    DOMAIN,
    SENSOR_TYPES,
)

STATUS = "service_status"
SUCCESS = "last_success_at"
EXTRA = {
    STATUS: SensorDeviceClass.ENUM,
    SUCCESS: SensorDeviceClass.TIMESTAMP,
    "tariff": None,
    "profile_date": SensorDeviceClass.DATE,
    "reported_hours": None,
}


def enabled_legacy(key, options):
    group, period = key.split("_", 1)
    if group == "generation" and not options.get(CONF_SHOW_GENERATION):
        return False
    if group == "balanced" and not options.get(
        CONF_SHOW_BALANCED_YEAR if period == "yearly" else CONF_SHOW_BALANCED
    ):
        return False
    if period == "last_12_months":
        return bool(options.get(CONF_SHOW_12_MONTHS))
    if period == "configurable":
        return bool(
            options.get(CONF_SHOW_CONFIGURABLE)
            and options.get(CONF_SHOW_CONFIGURABLE_DATE)
        )
    return True


async def async_setup_entry(hass, entry, async_add_entities):
    keys = [k for k in SENSOR_TYPES if enabled_legacy(k, entry.options)]
    keys.extend(EXTRA)
    if entry.options.get(ENABLED):
        keys.extend((*ENERGY_KEYS, *MONEY_KEYS, DATE_KEY))
    async_add_entities(TauronSensor(entry, k) for k in keys)


class TauronSensor(CoordinatorEntity, SensorEntity):
    _attr_has_entity_name = True

    def __init__(self, entry, key):
        super().__init__(entry.runtime_data)
        self.key = key
        self._attr_translation_key = key
        meter = entry.data[CONF_METER_ID]
        name = f"{DEFAULT_NAME} {entry.data.get(CONF_METER_NAME) or meter}"
        self._attr_unique_id = f"tauron-{meter}-{key.lower()}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, meter)},
            name=name,
            manufacturer="TAURON",
            model=meter,
            configuration_url=CONST_URL_SERVICE,
        )
        if key in EXTRA:
            self._attr_device_class = EXTRA[key]
            if key == STATUS:
                self._attr_options = [
                    "checking",
                    "online",
                    "partial",
                    "maintenance",
                    "unavailable_service",
                    "login_deferred",
                    "rate_limited",
                    "connection_error",
                    "auth_error",
                ]
            self._attr_entity_category = EntityCategory.DIAGNOSTIC
        elif key == DATE_KEY:
            self._attr_device_class = SensorDeviceClass.DATE
        elif key in MONEY_KEYS:
            self._attr_device_class = SensorDeviceClass.MONETARY
            self._attr_native_unit_of_measurement = "PLN"
            self._attr_suggested_display_precision = 2
        elif key in ENERGY_KEYS:
            self._attr_device_class = SensorDeviceClass.ENERGY
            self._attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
            self._attr_suggested_display_precision = 2
        else:
            self._attr_state_class = SENSOR_TYPES[key]
            self._attr_device_class = SensorDeviceClass.ENERGY
            self._attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
            self._attr_icon = "mdi:counter"

    @property
    def available(self):
        if self.key in (STATUS, SUCCESS):
            return True
        return (
            super().available or self.coordinator.using_cache
        ) and self.key in self.coordinator.data

    @property
    def native_value(self):
        if self.key == STATUS:
            return self.coordinator.service_status
        if self.key == SUCCESS:
            stamp = self.coordinator.last_success_at
            return datetime.fromisoformat(stamp) if stamp else None
        item = self.coordinator.data.get(self.key)
        return item.value if item else None

    @property
    def extra_state_attributes(self):
        if self.key == STATUS:
            return {
                "using_cache": self.coordinator.using_cache,
                "retry_at": self.coordinator.retry_at,
            }
        if self.key == SUCCESS:
            return {}
        item = self.coordinator.data.get(self.key)
        info = (
            {
                "cached": True,
                "stale": True,
                "last_success_at": self.coordinator.last_success_at,
            }
            if self.coordinator.using_cache
            else {}
        )
        if item is None or self.key in EXTRA:
            return info
        tariff = self.coordinator.data.get("tariff")
        return item.attrs | info | ({"tariff": tariff.value} if tariff else {})
