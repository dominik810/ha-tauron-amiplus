"""Config flow to configure TAURON component."""

import re
from datetime import date, datetime

import voluptuous as vol
from aiohttp import ClientError
from homeassistant import config_entries
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.selector import selector

from .client import Portal, PortalError
from .login import account_for, LoginDeferred, LoginRateLimited
from .billing import BUCKETS, ENABLED, RATES, RATIO, START, opening_credits
from .model import WARSAW
from .const import (
    CONF_METER_ID,
    CONF_METER_NAME,
    CONF_SHOW_12_MONTHS,
    CONF_SHOW_BALANCED,
    CONF_SHOW_BALANCED_YEAR,
    CONF_SHOW_CONFIGURABLE,
    CONF_SHOW_CONFIGURABLE_DATE,
    CONF_SHOW_GENERATION,
    CONF_STORE_STATISTICS,
    CONF_TARIFF,
    DOMAIN,
)


class TauronAmiplusFlowHandler(config_entries.ConfigFlow, domain=DOMAIN):
    """TAURON config flow."""

    VERSION = 3

    def __init__(self):
        """Initialize TAURON configuration flow."""
        self._username = None
        self._password = None
        self._setup_jar = None
        self._meters = []
        self._tariff = None
        self._meter_id = None

    async def async_step_import(self, import_config):
        return self.async_abort(reason="single_instance_allowed")

    async def async_step_user(self, user_input=None):
        """Handle a flow initialized by the user."""
        if user_input is not None:
            return await self.async_step_init(user_input=None)
        return self.async_show_form(step_id="confirm")

    async def async_step_confirm(self, user_input=None):
        """Handle a flow start."""
        errors = {}
        if user_input is not None:
            return await self.async_step_init(user_input=None)
        return self.async_show_form(step_id="confirm", errors=errors)

    async def async_step_init(self, user_input=None):
        """Handle a flow start."""
        errors = {}
        description_placeholders = {"error_info": ""}
        if user_input is not None:
            if len(errors) == 0:
                try:
                    self._meters = []
                    portal = Portal(
                        self.hass, user_input[CONF_USERNAME], user_input[CONF_PASSWORD]
                    )
                    try:
                        meters = await portal.meters()
                        self._setup_jar = portal.session.cookie_jar
                    finally:
                        await portal.close()
                    if self.source == config_entries.SOURCE_REAUTH:
                        entry = self._get_reauth_entry()
                        if entry.data[CONF_METER_ID] not in meters:
                            return self.async_abort(reason="wrong_account")
                        portal.account.handoff(
                            entry.data[CONF_METER_ID], self._setup_jar
                        )
                        return self.async_update_reload_and_abort(
                            entry,
                            data_updates={
                                CONF_USERNAME: user_input[CONF_USERNAME],
                                CONF_PASSWORD: user_input[CONF_PASSWORD],
                            },
                        )
                    self._username = user_input[CONF_USERNAME]
                    self._password = user_input[CONF_PASSWORD]
                    self._meters = list(meters.values())
                    return await self.async_step_select_meter()
                except ConfigEntryAuthFailed:
                    errors = {CONF_PASSWORD: "invalid_auth"}
                except (LoginDeferred, LoginRateLimited) as err:
                    errors = {"base": "server_no_connection"}
                    minutes = (err.retry_after + 59) // 60
                    description_placeholders = {
                        "error_info": f"{err}. Odczekaj {minutes} min."
                    }
                except (PortalError, ClientError, TimeoutError) as err:
                    errors = {"base": "server_no_connection"}
                    description_placeholders = {
                        "error_info": (
                            str(err)
                            if isinstance(err, PortalError)
                            else type(err).__name__
                        )
                    }

            return self.async_show_form(
                step_id="init",
                data_schema=self.get_schema_init(user_input),
                errors=errors,
                description_placeholders=description_placeholders,
            )

        return self.async_show_form(
            step_id="init",
            data_schema=self.get_schema_init(),
            errors=errors,
            description_placeholders=description_placeholders,
        )

    async def async_step_select_meter(self, user_input=None):
        """Handle a flow start."""
        errors = {}
        description_placeholders = {"error_info": ""}
        if user_input is not None:
            if not re.fullmatch(r"[a-zA-Z0-9_]+", user_input[CONF_METER_ID]):
                errors[CONF_METER_ID] = "invalid_meter_id"

            if len(errors) == 0:
                self._meter_id = user_input[CONF_METER_ID]
                if not any(m["meter_id"] == self._meter_id for m in self._meters):
                    errors[CONF_METER_ID] = "invalid_meter_id"
                else:
                    self._async_abort_entries_match({CONF_METER_ID: self._meter_id})
                    await self.async_set_unique_id(self._meter_id)
                    self._abort_if_unique_id_configured()
                    self._tariff = "unknown"
                    return await self.async_step_config_options()

            return self.async_show_form(
                step_id="select_meter",
                data_schema=self.get_schema_select_meter(user_input),
                errors=errors,
                description_placeholders=description_placeholders,
            )

        return self.async_show_form(
            step_id="select_meter",
            data_schema=self.get_schema_select_meter(),
            errors=errors,
            description_placeholders=description_placeholders,
        )

    async def async_step_config_options(self, user_input=None):
        """Handle a flow start."""
        errors = {}
        description_placeholders = {"error_info": ""}
        selected_meter_name = list(
            filter(lambda m: m["meter_id"] == self._meter_id, self._meters)
        )
        if user_input is not None:
            if user_input.get(
                CONF_SHOW_CONFIGURABLE, False
            ) is True and not user_input.get(CONF_SHOW_CONFIGURABLE_DATE):
                errors[CONF_SHOW_CONFIGURABLE_DATE] = "missing_configurable_start_date"

            if len(errors) == 0 and len(selected_meter_name) == 1:
                data = {
                    CONF_USERNAME: self._username,
                    CONF_PASSWORD: self._password,
                    CONF_METER_ID: self._meter_id,
                    CONF_TARIFF: self._tariff,
                    CONF_METER_NAME: user_input.get(
                        CONF_METER_NAME,
                        selected_meter_name[0]["meter_name"].split(" ")[0],
                    ),
                }
                options = {
                    CONF_SHOW_GENERATION: user_input.get(CONF_SHOW_GENERATION, False),
                    CONF_SHOW_12_MONTHS: user_input.get(CONF_SHOW_12_MONTHS, False),
                    CONF_SHOW_BALANCED: user_input.get(CONF_SHOW_BALANCED, False),
                    CONF_SHOW_BALANCED_YEAR: user_input.get(
                        CONF_SHOW_BALANCED_YEAR, False
                    ),
                    CONF_SHOW_CONFIGURABLE: user_input.get(
                        CONF_SHOW_CONFIGURABLE, False
                    ),
                    CONF_SHOW_CONFIGURABLE_DATE: user_input.get(
                        CONF_SHOW_CONFIGURABLE_DATE, None
                    ),
                    CONF_STORE_STATISTICS: user_input.get(CONF_STORE_STATISTICS, True),
                }

                account_for(self.hass, self._username).handoff(
                    self._meter_id, self._setup_jar
                )
                return self.async_create_entry(
                    title=f"eLicznik {user_input[CONF_METER_NAME]}",
                    data=data,
                    options=options,
                )

            return self.async_show_form(
                step_id="config_options",
                data_schema=self.get_schema_config_options(user_input),
                errors=errors,
                description_placeholders=description_placeholders,
                last_step=True,
            )

        return self.async_show_form(
            step_id="config_options",
            last_step=True,
            data_schema=self.get_schema_config_options(),
            errors=errors,
            description_placeholders=description_placeholders,
        )

    @staticmethod
    def get_schema_init(user_input=None):
        if user_input is None:
            user_input = {}
        data_schema = vol.Schema(
            {
                vol.Required(
                    CONF_USERNAME, default=user_input.get(CONF_USERNAME, vol.UNDEFINED)
                ): str,
                vol.Required(CONF_PASSWORD): selector({"text": {"type": "password"}}),
            }
        )
        return data_schema

    def get_schema_select_meter(self, user_input=None):
        if user_input is None:
            user_input = {}
        meter_options = [
            {"label": f"({m['meter_type']}) {m['meter_name']}", "value": m["meter_id"]}
            for m in self._meters
        ]
        data_schema = vol.Schema(
            {
                vol.Required(
                    CONF_METER_ID, default=user_input.get(CONF_METER_ID, vol.UNDEFINED)
                ): selector({"select": {"options": meter_options}}),
            }
        )
        return data_schema

    def get_schema_config_options(self, user_input=None):
        if user_input is None:
            user_input = {}
        selected_meter_name = next(
            filter(lambda m: m["meter_id"] == self._meter_id, self._meters)
        )["meter_name"].split(" ")[0]
        data_schema = vol.Schema(
            {
                vol.Required(
                    CONF_METER_NAME,
                    default=user_input.get(CONF_METER_NAME, selected_meter_name),
                ): str,
                vol.Required(
                    CONF_SHOW_GENERATION,
                    default=user_input.get(CONF_SHOW_GENERATION, False),
                ): bool,
                vol.Required(
                    CONF_SHOW_12_MONTHS,
                    default=user_input.get(CONF_SHOW_12_MONTHS, False),
                ): bool,
                vol.Required(
                    CONF_SHOW_BALANCED,
                    default=user_input.get(CONF_SHOW_BALANCED, False),
                ): bool,
                vol.Required(
                    CONF_SHOW_BALANCED_YEAR,
                    default=user_input.get(CONF_SHOW_BALANCED_YEAR, False),
                ): bool,
                vol.Required(
                    CONF_SHOW_CONFIGURABLE,
                    default=user_input.get(CONF_SHOW_CONFIGURABLE, False),
                ): bool,
                vol.Optional(
                    CONF_SHOW_CONFIGURABLE_DATE,
                    default=user_input.get(CONF_SHOW_CONFIGURABLE_DATE, vol.UNDEFINED),
                ): selector({"date": {}}),
                vol.Required(
                    CONF_STORE_STATISTICS,
                    default=user_input.get(CONF_STORE_STATISTICS, True),
                ): bool,
            }
        )
        return data_schema

    async def async_step_reauth(self, entry_data):
        """Perform reauth upon an authentication error or missing cloud credentials."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input=None):
        """Dialog that informs the user that reauth is required."""
        if user_input is not None:
            return await self.async_step_init()
        return self.async_show_form(step_id="reauth_confirm")

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return TauronAmiplusOptionsFlowHandler()


class TauronAmiplusOptionsFlowHandler(config_entries.OptionsFlow):
    """Tauron Amiplus config flow options handler."""

    async def async_step_init(self, user_input=None):  # pylint: disable=unused-argument
        """Manage the options."""
        self._form_options = dict(self.config_entry.options)
        return await self.async_step_user()

    async def async_step_user(self, user_input=None):
        """Handle a flow initialized by the user."""
        errors = {}
        if user_input is not None:
            self._form_options.pop(CONF_SHOW_CONFIGURABLE_DATE, None)
            self._form_options.update(user_input)
            if not self._form_options.get(CONF_SHOW_CONFIGURABLE_DATE):
                self._form_options.pop(CONF_SHOW_CONFIGURABLE_DATE, None)
            if user_input.get(
                CONF_SHOW_CONFIGURABLE, False
            ) is True and not user_input.get(CONF_SHOW_CONFIGURABLE_DATE):
                errors[CONF_SHOW_CONFIGURABLE_DATE] = "missing_configurable_start_date"
            if len(errors) == 0:
                if self._form_options.get(ENABLED):
                    return await self.async_step_billing()
                return await self._update_options()

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        ENABLED, default=self.get_option(ENABLED, False)
                    ): bool,
                    vol.Required(
                        CONF_SHOW_GENERATION,
                        default=self.get_option(CONF_SHOW_GENERATION, False),
                    ): bool,
                    vol.Required(
                        CONF_SHOW_12_MONTHS,
                        default=self.get_option(CONF_SHOW_12_MONTHS, False),
                    ): bool,
                    vol.Required(
                        CONF_SHOW_BALANCED,
                        default=self.get_option(CONF_SHOW_BALANCED, False),
                    ): bool,
                    vol.Required(
                        CONF_SHOW_BALANCED_YEAR,
                        default=self.get_option(CONF_SHOW_BALANCED_YEAR, False),
                    ): bool,
                    vol.Required(
                        CONF_SHOW_CONFIGURABLE,
                        default=self.get_option(CONF_SHOW_CONFIGURABLE, False),
                    ): bool,
                    vol.Optional(
                        CONF_SHOW_CONFIGURABLE_DATE,
                        description={
                            "suggested_value": self.get_option(
                                CONF_SHOW_CONFIGURABLE_DATE, None
                            )
                        },
                    ): selector({"date": {}}),
                    vol.Required(
                        CONF_STORE_STATISTICS,
                        default=self.get_option(CONF_STORE_STATISTICS, True),
                    ): bool,
                }
            ),
            errors=errors,
        )

    async def async_step_billing(self, user_input=None):
        today = datetime.now(WARSAW).date()
        values = dict(self._form_options)
        errors = {}
        if user_input is not None:
            values.update(user_input)
            values[BUCKETS] = user_input.get(BUCKETS, "").strip()
            try:
                start = date.fromisoformat(values[START])
                if start.day != 1 or start > today:
                    raise ValueError
            except ValueError:
                errors[START] = "invalid_billing_start"
            if not errors:
                try:
                    opening_credits(values[BUCKETS], start)
                except (ValueError, OverflowError):
                    errors[BUCKETS] = "invalid_opening_credits"
            if not errors:
                self._form_options = values
                return await self._update_options()

        fields = {
            vol.Required(
                START, default=values.get(START, today.replace(day=1).isoformat())
            ): selector({"date": {}}),
            vol.Optional(
                BUCKETS, description={"suggested_value": values.get(BUCKETS, "")}
            ): selector({"text": {"multiline": True}}),
            vol.Required(RATIO, default=values.get(RATIO, "0.8")): selector(
                {"select": {"options": ["0.8", "0.7"]}}
            ),
        }
        for key, default in RATES.items():
            step = "any" if key.endswith("_price") else 0.01
            fields[vol.Required(key, default=float(values.get(key, default)))] = (
                selector(
                    {
                        "number": {
                            "mode": "box",
                            "min": 0,
                            "max": 100 if key == "vat_percent" else 9999,
                            "step": step,
                        }
                    }
                )
            )
        return self.async_show_form(
            step_id="billing",
            data_schema=vol.Schema(fields),
            errors=errors,
            last_step=True,
        )

    def get_option(self, key, default):
        return (
            self._form_options.get(key, default)
            if self._form_options.get(key, default) is not None
            else default
        )

    async def _update_options(self):
        """Update config entry options."""
        return self.async_create_entry(
            title=self.config_entry.data.get(CONF_USERNAME), data=self._form_options
        )
