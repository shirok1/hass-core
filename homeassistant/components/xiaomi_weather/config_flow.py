"""Configure Xiaomi Weather from a map, zone, city name or city ID."""

from typing import Any, Literal, override

import probatio
from xiaomi_weather import Location, XiaomiWeatherClient, XiaomiWeatherError

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import (
    CONF_LATITUDE,
    CONF_LOCATION,
    CONF_LONGITUDE,
    CONF_NAME,
    CONF_ZONE,
)
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    EntitySelector,
    EntitySelectorConfig,
    LocationSelector,
    LocationSelectorConfig,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
)

from .const import CONF_CITY_ID, CONF_CITY_NAME, DOMAIN
from .coordinator import validate_current_temperature


class XiaomiWeatherConfigFlow(ConfigFlow, domain=DOMAIN):
    """Resolve a location and validate weather before saving."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize the location inputs and matches."""
        self._coordinates: dict[str, float] = {}
        self._locations: dict[str, Location] = {}
        self._location: Location
        self._input: dict[str, Any] = {}

    @override
    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose how to find the weather location."""
        self._coordinates = {}
        self._input = {}
        return self.async_show_menu(
            step_id="user", menu_options=["coordinates", "zone", "search", "city_id"]
        )

    async def async_step_coordinates(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Select coordinates on a map."""
        return await self._async_location_step(
            "coordinates",
            probatio.Schema(
                {
                    probatio.Required(CONF_LOCATION): LocationSelector(
                        LocationSelectorConfig(radius=False)
                    ),
                }
            ),
            user_input,
        )

    async def async_step_zone(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Copy a zone's current coordinates."""
        return await self._async_location_step(
            "zone",
            probatio.Schema(
                {
                    probatio.Required(CONF_ZONE, default="zone.home"): EntitySelector(
                        EntitySelectorConfig(domain="zone")
                    ),
                }
            ),
            user_input,
        )

    async def async_step_search(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Search by city name."""
        return await self._async_location_step(
            "search",
            probatio.Schema({probatio.Required(CONF_CITY_NAME): TextSelector()}),
            user_input,
        )

    async def async_step_city_id(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Look up an exact weather city ID."""
        return await self._async_location_step(
            "city_id",
            probatio.Schema({probatio.Required(CONF_CITY_ID): TextSelector()}),
            user_input,
        )

    async def _async_location_step(
        self,
        step_id: Literal["coordinates", "zone", "search", "city_id"],
        schema: probatio.Schema,
        user_input: dict[str, Any] | None,
    ) -> ConfigFlowResult:
        """Resolve each source into shared city selection and confirmation."""
        errors: dict[str, str] = {}
        if user_input is not None:
            self._input = user_input
            self._coordinates = {}
            client = XiaomiWeatherClient(async_get_clientsession(self.hass))
            if step_id == "coordinates":
                self._coordinates = user_input[CONF_LOCATION]
            elif step_id == "zone":
                state = self.hass.states.get(user_input[CONF_ZONE])
                try:
                    self._coordinates = {
                        CONF_LATITUDE: cv.latitude(
                            state.attributes.get(CONF_LATITUDE) if state else None
                        ),
                        CONF_LONGITUDE: cv.longitude(
                            state.attributes.get(CONF_LONGITUDE) if state else None
                        ),
                    }
                except probatio.Invalid:
                    errors[CONF_ZONE] = "invalid_zone"
            if not errors:
                try:
                    if step_id == "search":
                        locations = await client.search(user_input[CONF_CITY_NAME])
                    elif step_id == "city_id":
                        locations = await client.get_city(
                            user_input[CONF_CITY_ID].strip().removeprefix("weathercn:")
                        )
                    else:
                        locations = await client.locate(
                            self._coordinates[CONF_LATITUDE],
                            self._coordinates[CONF_LONGITUDE],
                        )
                except ValueError:
                    errors["base"] = (
                        "invalid_search" if step_id == "search" else "invalid_city_id"
                    )
                except XiaomiWeatherError:
                    errors["base"] = "lookup_failed"
                else:
                    self._locations = {
                        location.city_id: location for location in locations
                    }
                    if not locations:
                        errors["base"] = "city_not_found"
                    elif len(locations) > 1:
                        return await self.async_step_city()
                    else:
                        self._location = locations[0]
                        return await self.async_step_confirm()
        suggested = self._input
        if step_id == "coordinates" and not suggested:
            suggested = {
                CONF_LOCATION: {
                    CONF_LATITUDE: self.hass.config.latitude,
                    CONF_LONGITUDE: self.hass.config.longitude,
                }
            }
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(schema, suggested),
            errors=errors,
        )

    async def async_step_city(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose a city when the lookup returns multiple locations."""
        if user_input is not None:
            self._location = self._locations[user_input[CONF_CITY_ID]]
            return await self.async_step_confirm()
        options: list[SelectOptionDict] = [
            {
                "value": location.city_id,
                "label": (
                    f"{location.name} · {location.affiliation} ({location.city_id})"
                ),
            }
            for location in self._locations.values()
        ]
        return self.async_show_form(
            step_id="city",
            data_schema=probatio.Schema(
                {
                    probatio.Required(CONF_CITY_ID): SelectSelector(
                        SelectSelectorConfig(
                            options=options,
                            mode=SelectSelectorMode.DROPDOWN,
                        )
                    ),
                }
            ),
        )

    async def async_step_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Review the resolved location before validating weather and saving."""
        if not self._coordinates:
            try:
                self._coordinates = {
                    CONF_LATITUDE: cv.latitude(self._location.latitude),
                    CONF_LONGITUDE: cv.longitude(self._location.longitude),
                }
            except probatio.Invalid:
                return self.async_abort(reason="invalid_location")
        await self.async_set_unique_id(self._location.city_id)
        self._abort_if_unique_id_configured()
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                data = await XiaomiWeatherClient(
                    async_get_clientsession(self.hass)
                ).get_weather(
                    self._location.city_id,
                    self._coordinates[CONF_LATITUDE],
                    self._coordinates[CONF_LONGITUDE],
                )
                validate_current_temperature(data)
            except XiaomiWeatherError:
                errors["base"] = "cannot_connect"
            else:
                return self.async_create_entry(
                    title=self._location.name,
                    data={
                        CONF_NAME: self._location.name,
                        CONF_CITY_ID: self._location.city_id,
                        **self._coordinates,
                    },
                )
        return self.async_show_form(
            step_id="confirm",
            data_schema=probatio.Schema({}),
            description_placeholders={
                "city_name": self._location.name,
                "city_id": self._location.city_id,
                "latitude": str(self._coordinates[CONF_LATITUDE]),
                "longitude": str(self._coordinates[CONF_LONGITUDE]),
            },
            errors=errors,
        )
