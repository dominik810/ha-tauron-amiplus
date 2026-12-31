"""A cookie jar per config entry. Only the selected meter may provide data."""

import json
import re
import time
from math import ceil
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

from aiohttp import ClientOSError, ClientSSLError, ClientTimeout
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_create_clientsession

from .const import (
    CONST_URL_ENERGY,
    CONST_URL_ENERGY_BUSINESS,
    CONST_URL_LOGIN,
    CONST_URL_READINGS,
    CONST_URL_SELECT_METER,
    CONST_URL_SERVICE,
)
from .login import (
    LoginDeferred,
    LoginRateLimited,
    PortalError,
    account_for,
    retry_seconds,
)


PROBE_URL = CONST_URL_SERVICE + "/redirect_pwl"


class ServiceDown(PortalError):
    """Stop the cycle before using another login when the service is offline."""

    def __init__(self, maintenance, wait=0):
        self.maintenance = maintenance
        self.retry_after = max(3 * 3600, wait)
        super().__init__("Prace serwisowe eLicznika" if maintenance else "HTTP 503")


def maintenance_page(body):
    if not body or body.lstrip().startswith(("{", "[")):
        return False
    text = " ".join(" ".join(PortalPage(body).messages).casefold().split())
    return (
        "prace serwisowe" in text
        or "usługa elicznik jest tymczasowo niedostępna" in text
    )


class SessionExpired(PortalError):
    """Login is required before using this account."""


class ReportUnavailable(PortalError):
    """The selected meter is valid but an individual report failed."""


LOGIN_LIMIT_MARKERS = (
    "maksymalną liczbę logowań",
    "maksymalna liczba logowań",
    "zbyt wiele prób logowania",
    "too many login",
    "przekroczenie liczby logowań",
    "przedłużenie czasu odblokowania",
    "wydłużenie czasu odblokowania",
)
# A session that expires within this time after a full login is not renewed.
RENEW_AFTER_LOGIN = 600


def login_limited(body):
    if "<" in body or "&" in body:
        body = " ".join(PortalPage(body).messages)
    text = " ".join(body.casefold().split())
    return any(marker in text for marker in LOGIN_LIMIT_MARKERS)


class PortalPage(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.action = None
        self.meters = {}
        self.option = None
        self.selected_meter = None
        self.messages = []
        self.ignore_text = False
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.ignore_text = True
        attrs = dict(attrs)
        if tag == "form" and attrs.get("id") == "kc-form-login":
            self.action = attrs.get("action")
        if tag == "option":
            self.option = None
            try:
                kind = json.loads(attrs.get("data-data") or "{}")["type"]
            except (ValueError, KeyError, TypeError):
                return
            if meter := attrs.get("value"):
                self.meters[meter] = {
                    "meter_type": kind,
                    "meter_name": "",
                    "meter_id": meter,
                }
                self.option = self.meters[meter]
                if "selected" in attrs:
                    self.selected_meter = meter

    def handle_data(self, data):
        if not self.ignore_text:
            self.messages.append(data)
        if self.option is not None:
            self.option["meter_name"] += data

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.ignore_text = False
        if tag == "option" and self.option is not None:
            self.option["meter_name"] = " ".join(self.option["meter_name"].split())
            self.option = None


class Portal:
    def __init__(self, hass, username, password, meter=None):
        self.account = account_for(hass, username)
        jar = self.account.setup_sessions.pop(meter, None)
        self.session = async_create_clientsession(
            hass, auto_cleanup=False, timeout=ClientTimeout(total=15), cookie_jar=jar
        )
        self.username = username
        self.password = password
        self.chart_url = CONST_URL_ENERGY
        self.tariff = None
        self.confirmed = False
        self.meter = None
        self.can_renew = False
        self.select_retry = False
        self.request_stage = None
        self.last_login = None

    async def close(self):
        self.session.detach()

    async def request(self, method, url, **kwargs):
        if url == PROBE_URL:
            self.request_stage = "service_check"
        elif url == CONST_URL_SELECT_METER:
            self.request_stage = "select_meter"
        elif method == "POST" and "username" in kwargs.get("data", {}):
            self.request_stage = "submit_login"
        elif url == CONST_URL_SERVICE:
            self.request_stage = "meter_list"
        elif url == CONST_URL_LOGIN:
            self.request_stage = "login_page"
        elif url in (CONST_URL_READINGS, self.chart_url):
            self.request_stage = "report"
        else:
            self.request_stage = "login_redirect"
        try:
            return await self.account.request(self._request_once, method, url, **kwargs)
        except ClientSSLError:
            raise
        except (TimeoutError, ClientOSError):
            if not self.select_retry or self.request_stage not in (
                "meter_list",
                "select_meter",
            ):
                raise
            # Only one repeat within the coordinator's existing 60 s selection budget.
            self.select_retry = False
            return await self.account.request(self._request_once, method, url, **kwargs)

    async def _request_once(self, method, url, **kwargs):
        async with self.session.request(method, url, **kwargs) as response:
            wait = retry_seconds(response.headers.get("Retry-After"))
            if response.status == 429:
                raise LoginRateLimited("HTTP 429", wait)
            body = await response.text(errors="replace")
            if login_limited(body):
                raise LoginRateLimited("Portal ograniczył liczbę logowań", wait)
            if response.status == 503 or (
                not body.lstrip().startswith(("{", "["))
                and any(
                    word in body.casefold() for word in ("serwisowe", "niedostępna")
                )
            ):
                maintenance = maintenance_page(body)
                if (
                    maintenance
                    or response.status == 503
                    and (url not in (CONST_URL_READINGS, self.chart_url) or wait)
                ):
                    raise ServiceDown(maintenance, wait)
            if url == PROBE_URL and response.status in (401, 403, 404, 405):
                # If the public landing route changes, check the service root instead.
                return body, str(response.url), None, response.status
            if response.status == 401:
                raise SessionExpired("Sesja eLicznika wygasła")
            if response.status >= 400:
                raise PortalError(f"HTTP {response.status}")
            return (
                body,
                str(response.url),
                response.headers.get("Location"),
                response.status,
            )

    async def check_service(self):
        # Do not follow a redirect to SSO. A public GET never consumes the login budget.
        async with self.account.lock:
            await self.account.load()
            now = time.time()
            self.account.check(now)
            wait = self.account.login_deadline(self.account.recent(now)) - now
            if wait > 0:
                raise LoginDeferred("Wstrzymano logowanie eLicznika", ceil(wait))
        result = await self.request("GET", PROBE_URL, allow_redirects=False)
        if result[3] in (401, 403, 404, 405):
            await self.request("GET", CONST_URL_SERVICE, allow_redirects=False)

    async def meters(self):
        if len(self.session.cookie_jar):
            try:
                html, _, _, _ = await self.request("GET", CONST_URL_SERVICE)
                if meters := PortalPage(html).meters:
                    return meters
            except SessionExpired:
                pass
            self.session.cookie_jar.clear()
        await self.check_service()
        await self.account.reserve()
        self.last_login = time.monotonic()
        html, final, _, _ = await self.request(
            "GET", CONST_URL_LOGIN, params={"service": CONST_URL_SERVICE}
        )
        page = PortalPage(html)
        if page.action:
            action = urljoin(final, page.action)
            parts = urlsplit(action)
            domain = parts.hostname or ""
            if parts.scheme != "https" or not any(
                domain == host or domain.endswith("." + host)
                for host in ("tauron.pl", "tauron-dystrybucja.pl")
            ):
                raise PortalError("Nieznany adres formularza logowania")
            html, final, redirect, status = await self.request(
                "POST",
                action,
                data={
                    "username": self.username,
                    "password": self.password,
                    "credentialId": "",
                },
                allow_redirects=False,
            )
            if redirect:
                if status not in (301, 302, 303):
                    raise PortalError("Nieoczekiwane przekierowanie logowania")
                html, _, _, _ = await self.request("GET", urljoin(final, redirect))
            page = PortalPage(html)
            if page.action:
                message = " ".join(" ".join(page.messages).casefold().split())
                if any(
                    fragment in message
                    for fragment in (
                        "invalid username or password",
                        "invalid username or email",
                        "nieprawidłowa nazwa użytkownika lub hasło",
                        "nieprawidłowy login lub hasło",
                        "błędny login lub hasło",
                        "niepoprawny login lub hasło",
                    )
                ):
                    raise ConfigEntryAuthFailed("Sprawdź dane logowania do eLicznika")
                raise PortalError("Portal ponownie wyświetlił formularz logowania")
        if not page.meters:
            raise PortalError("Portal nie zwrócił listy liczników")
        return page.meters

    async def select(self, meter):
        self.meter = meter
        self.can_renew = True
        self.select_retry = True
        self.request_stage = None
        try:
            await self._select(meter)
        except SessionExpired:
            await self._renew()
        finally:
            self.select_retry = False

    async def _renew(self):
        if not self.can_renew or (
            self.last_login is not None
            and time.monotonic() - self.last_login < RENEW_AFTER_LOGIN
        ):
            # A second login right after the first one would not help and
            # counts towards TAURON's login limit.
            raise SessionExpired("Nie udało się odnowić sesji eLicznika")
        self.can_renew = False
        self.session.cookie_jar.clear()
        await self._select(self.meter)

    async def _select(self, meter):
        self.confirmed = False
        meters = await self.meters()
        if meter not in meters:
            raise PortalError("Brak skonfigurowanego licznika na koncie")
        html, _, _, _ = await self.request(
            "POST", CONST_URL_SELECT_METER, data={"site[client]": meter}
        )
        page = PortalPage(html)
        if page.action:
            raise SessionExpired("Sesja eLicznika wygasła")
        if (
            len(meters) > 1 or page.selected_meter is not None
        ) and page.selected_meter != meter:
            raise PortalError("Portal wskazał inny licznik")
        match = re.search(r"""(?<!_)Tariff\s*:\s*['"]([^'"]+)""", html)
        self.tariff = match[1] if match else None
        self.confirmed = True
        self.chart_url = (
            CONST_URL_ENERGY_BUSINESS
            if meters[meter]["meter_type"] == "WO"
            else CONST_URL_ENERGY
        )

    async def data(self, url, payload):
        if not self.confirmed:
            raise PortalError("Brak potwierdzenia wybranego licznika")
        try:
            return await self._data(url, payload)
        except SessionExpired:
            await self._renew()
            return await self._data(url, payload)

    async def _data(self, url, payload):
        try:
            body, final, _, _ = await self.request("POST", url, data=payload)
        except SessionExpired:
            raise
        except (LoginRateLimited, LoginDeferred, ServiceDown):
            raise
        except PortalError as err:
            raise ReportUnavailable(str(err)) from None
        if urlsplit(final).hostname == urlsplit(CONST_URL_LOGIN).hostname or (
            body.lstrip().startswith("<") and PortalPage(body).action
        ):
            raise SessionExpired("Sesja eLicznika wygasła")
        try:
            result = json.loads(body)
        except ValueError:
            raise ReportUnavailable("Niepoprawna odpowiedź eLicznika") from None
        if not isinstance(result, dict) or result.get("success") is not True:
            raise ReportUnavailable("Portal odrzucił zapytanie o dane")
        return result.get("data")

    async def readings(self, start, end, direction):
        return await self.data(
            CONST_URL_READINGS,
            {
                "from": start.strftime("%d.%m.%Y"),
                "to": end.strftime("%d.%m.%Y"),
                "type": "energia-pobrana"
                if direction == "consumption"
                else "energia-oddana",
            },
        )

    async def profile(self, kind, start, end, direction):
        draw = direction == "consumption"
        data = await self.data(
            self.chart_url,
            {
                "from": start.strftime("%d.%m.%Y"),
                "to": end.strftime("%d.%m.%Y"),
                "profile": kind,
                "type": "consum" if draw else "oze",
                "energy": 1 if draw else 2,
            },
        )
        if data is not None and not isinstance(data, dict):
            raise ReportUnavailable("Niepoprawny format profilu energii")
        return data or {}
