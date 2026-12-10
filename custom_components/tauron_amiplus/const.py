"""Constants for tauron."""

from datetime import timedelta

from homeassistant.components.sensor import SensorStateClass
from homeassistant.const import Platform

PLATFORMS = [Platform.SENSOR]
DOMAIN = "tauron_amiplus"
STATISTICS_DOMAIN = "tauron_importer"
DEFAULT_NAME = "Tauron AMIplus"
CONF_METER_ID = "energy_meter_id"
CONF_METER_NAME = "energy_meter_name"
CONF_TARIFF = "tariff"
CONF_SHOW_GENERATION = "show_generation_sensors"
CONF_SHOW_BALANCED = "show_balanced_sensors"
CONF_SHOW_BALANCED_YEAR = "show_balanced_year_sensors"
CONF_SHOW_12_MONTHS = "show_12_months_sensors"
CONF_SHOW_CONFIGURABLE = "show_configurable_sensors"
CONF_SHOW_CONFIGURABLE_DATE = "show_configurable_sensors_date"
CONF_STORE_STATISTICS = "store_statistics"
CONST_URL_LOGIN = "https://logowanie.tauron-dystrybucja.pl/login"
CONST_URL_SERVICE = "https://elicznik.tauron-dystrybucja.pl"
CONST_URL_SELECT_METER = f"{CONST_URL_SERVICE}/ustaw_punkt"
CONST_URL_ENERGY = f"{CONST_URL_SERVICE}/energia/api"
CONST_URL_READINGS = f"{CONST_URL_SERVICE}/odczyty/api"
CONST_URL_ENERGY_BUSINESS = f"{CONST_URL_SERVICE}/energia/wo/api"
CONST_CONSUMPTION = "consumption"
CONST_GENERATION = "generation"
CONST_BALANCED = "balanced"
CONST_READING = "reading"
CONST_DAILY = "daily"
CONST_MONTHLY = "monthly"
CONST_YEARLY = "yearly"
CONST_LAST_12_MONTHS = "last_12_months"
CONST_CONFIGURABLE = "configurable"
TYPE_BALANCED_DAILY = f"{CONST_BALANCED}_{CONST_DAILY}"
TYPE_BALANCED_MONTHLY = f"{CONST_BALANCED}_{CONST_MONTHLY}"
TYPE_BALANCED_YEARLY = f"{CONST_BALANCED}_{CONST_YEARLY}"
TYPE_BALANCED_LAST_12_MONTHS = f"{CONST_BALANCED}_{CONST_LAST_12_MONTHS}"
TYPE_BALANCED_CONFIGURABLE = f"{CONST_BALANCED}_{CONST_CONFIGURABLE}"
TYPE_CONSUMPTION_READING = f"{CONST_CONSUMPTION}_{CONST_READING}"
TYPE_CONSUMPTION_DAILY = f"{CONST_CONSUMPTION}_{CONST_DAILY}"
TYPE_CONSUMPTION_MONTHLY = f"{CONST_CONSUMPTION}_{CONST_MONTHLY}"
TYPE_CONSUMPTION_YEARLY = f"{CONST_CONSUMPTION}_{CONST_YEARLY}"
TYPE_CONSUMPTION_LAST_12_MONTHS = f"{CONST_CONSUMPTION}_{CONST_LAST_12_MONTHS}"
TYPE_CONSUMPTION_CONFIGURABLE = f"{CONST_CONSUMPTION}_{CONST_CONFIGURABLE}"
TYPE_GENERATION_READING = f"{CONST_GENERATION}_{CONST_READING}"
TYPE_GENERATION_DAILY = f"{CONST_GENERATION}_{CONST_DAILY}"
TYPE_GENERATION_MONTHLY = f"{CONST_GENERATION}_{CONST_MONTHLY}"
TYPE_GENERATION_YEARLY = f"{CONST_GENERATION}_{CONST_YEARLY}"
TYPE_GENERATION_LAST_12_MONTHS = f"{CONST_GENERATION}_{CONST_LAST_12_MONTHS}"
TYPE_GENERATION_CONFIGURABLE = f"{CONST_GENERATION}_{CONST_CONFIGURABLE}"

# TAURON publishes hourly profiles about once a day. Every refresh after the
# portal session expired is a full login, and the portal blocks accounts that
# log in too often. Six hours gives four regular logins a day.
DEFAULT_UPDATE_INTERVAL = timedelta(hours=6)
# Login budget shared by refreshes, restarts and reloads (persisted).
MAX_LOGINS_PER_DAY = 8
MIN_LOGIN_GAP = timedelta(minutes=15)
# Waits after TAURON reported the login limit: 6 h, 12 h, then 24 h.
LOGIN_LIMIT_DELAYS = (timedelta(hours=6), timedelta(hours=12), timedelta(hours=24))
SENSOR_TYPES = {
    TYPE_CONSUMPTION_READING: SensorStateClass.TOTAL_INCREASING,
    TYPE_CONSUMPTION_DAILY: SensorStateClass.TOTAL,
    TYPE_CONSUMPTION_MONTHLY: SensorStateClass.TOTAL,
    TYPE_CONSUMPTION_YEARLY: SensorStateClass.TOTAL,
    TYPE_CONSUMPTION_LAST_12_MONTHS: SensorStateClass.TOTAL,
    TYPE_GENERATION_READING: SensorStateClass.TOTAL,
    TYPE_GENERATION_DAILY: SensorStateClass.TOTAL,
    TYPE_GENERATION_MONTHLY: SensorStateClass.TOTAL,
    TYPE_GENERATION_YEARLY: SensorStateClass.TOTAL,
    TYPE_GENERATION_LAST_12_MONTHS: SensorStateClass.TOTAL,
    TYPE_BALANCED_DAILY: SensorStateClass.TOTAL,
    TYPE_BALANCED_MONTHLY: SensorStateClass.TOTAL,
    TYPE_BALANCED_YEARLY: SensorStateClass.TOTAL,
    TYPE_BALANCED_LAST_12_MONTHS: SensorStateClass.TOTAL,
    TYPE_CONSUMPTION_CONFIGURABLE: SensorStateClass.TOTAL,
    TYPE_GENERATION_CONFIGURABLE: SensorStateClass.TOTAL,
    TYPE_BALANCED_CONFIGURABLE: SensorStateClass.TOTAL,
}
