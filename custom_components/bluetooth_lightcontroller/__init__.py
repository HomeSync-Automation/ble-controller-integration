"""Home Assistant support for Bluetooth Lightcontroller."""

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv

from . import telink
from .const import DOMAIN
from .mesh import LightMesh

type MeshEntry = ConfigEntry[LightMesh]
_PLATFORMS = (Platform.LIGHT,)
_ENTRY = "config_entry_id"
_ADDRESS = {vol.Optional(_ENTRY): cv.string, vol.Required("adres"): vol.All(vol.Coerce(int), vol.Range(min=1, max=65535))}


def _configured_mesh(hass: HomeAssistant, call: ServiceCall) -> LightMesh:
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    if entry_id := call.data.get(_ENTRY):
        for entry in entries:
            if entry.entry_id == entry_id:
                return entry.runtime_data
        raise HomeAssistantError("Deze lichtcontroller is niet geladen.")
    if len(entries) != 1:
        raise HomeAssistantError("Kies de lichtcontroller waarop je deze actie wilt uitvoeren.")
    return entries[0].runtime_data


async def async_setup(hass: HomeAssistant, _config: dict) -> bool:
    """Register mesh-wide actions once."""

    async def set_timer(call: ServiceCall) -> None:
        mesh = _configured_mesh(hass, call)
        hours = call.data["uren"] | (0x80 if call.data["herhalen"] else 0)
        await mesh.send(call.data["adres"], ((telink.SET_TIMER, hours),))

    async def cancel_timer(call: ServiceCall) -> None:
        mesh = _configured_mesh(hass, call)
        await mesh.send(call.data["adres"], ((telink.CANCEL_TIMER, 0),))

    async def read_status(call: ServiceCall) -> ServiceResponse:
        mesh = _configured_mesh(hass, call)
        return {"strengen": await mesh.read_status()}

    hass.services.async_register(DOMAIN, "timer_instellen", set_timer, schema=vol.Schema({
        **_ADDRESS,
        vol.Required("uren"): vol.All(vol.Coerce(int), vol.Range(min=1, max=24)),
        vol.Optional("herhalen", default=False): cv.boolean,
    }))
    hass.services.async_register(DOMAIN, "timer_annuleren", cancel_timer, schema=vol.Schema(_ADDRESS))
    hass.services.async_register(
        DOMAIN, "status_opvragen", read_status,
        schema=vol.Schema({vol.Optional(_ENTRY): cv.string}), supports_response=SupportsResponse.ONLY,
    )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: MeshEntry) -> bool:
    """Set up the mesh and its configured light entities."""
    mesh = LightMesh(hass, entry)
    entry.runtime_data = mesh
    mesh.start()
    await hass.config_entries.async_forward_entry_setups(entry, _PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: MeshEntry) -> bool:
    """Unload the light platform and release the Bluetooth listeners."""
    if not await hass.config_entries.async_unload_platforms(entry, _PLATFORMS):
        return False
    await entry.runtime_data.close()
    return True
