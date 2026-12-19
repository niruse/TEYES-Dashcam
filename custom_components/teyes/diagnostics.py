"""Diagnostics for the Teyes integration."""
from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import DOMAIN
from .coordinator import TeyesCoordinator
from .diagnostics_cars import cars_section

REDACT_ENTRY = {"password", "token", "uid", "device_id", "device_ids", "email"}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    coordinator: TeyesCoordinator = hass.data[DOMAIN][entry.entry_id]
    return {
        "entry": {
            "data": async_redact_data(dict(entry.data), REDACT_ENTRY),
            "options": dict(entry.options),
        },
        "car_count": len(coordinator.cars),
        "selected_count": len(coordinator.selected),
        "cars": cars_section(coordinator, async_redact_data),
    }
