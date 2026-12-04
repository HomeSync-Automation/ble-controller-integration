"""Dimmable Telink mesh lights with hardware effects."""

from typing import Any

from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_EFFECT,
    ColorMode,
    LightEntity,
    LightEntityFeature,
)
from homeassistant.const import STATE_OFF, STATE_ON
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from . import MeshEntry, telink
from .const import DOMAIN, EFFECTS
from .mesh import LightMesh


async def async_setup_entry(
    _hass: HomeAssistant, entry: MeshEntry, async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create one light entity per configured mesh address."""
    async_add_entities(MeshLight(entry.runtime_data, entry.entry_id, address) for address in entry.runtime_data.nodes)


class MeshLight(LightEntity, RestoreEntity):
    """Show the last requested state while exposing the mesh's availability."""

    _attr_assumed_state = True
    _attr_should_poll = False
    _attr_has_entity_name = True
    _attr_name = None
    _attr_color_mode = ColorMode.BRIGHTNESS
    _attr_supported_color_modes = {ColorMode.BRIGHTNESS}
    _attr_effect_list = list(EFFECTS)
    _attr_supported_features = LightEntityFeature.EFFECT

    def __init__(self, mesh: LightMesh, entry_id: str, address: int) -> None:
        self._mesh = mesh
        self._address = address
        self._attr_unique_id = f"{entry_id}-{address:04x}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._attr_unique_id)}, name=f"Lichtstreng {address}", model="Telink SmartLight BLE",
        )

    @property
    def available(self) -> bool:
        return self._mesh.available

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        previous = await self.async_get_last_state()
        if previous is not None and previous.state in (STATE_ON, STATE_OFF):
            self._attr_is_on = previous.state == STATE_ON
            self._attr_brightness = previous.attributes.get(ATTR_BRIGHTNESS)
            self._attr_effect = previous.attributes.get(ATTR_EFFECT)
        self.async_on_remove(async_dispatcher_connect(
            self.hass, self._mesh.availability_signal, self.async_write_ha_state,
        ))

    async def async_turn_on(self, **kwargs: Any) -> None:
        brightness = kwargs.get(ATTR_BRIGHTNESS)
        effect = kwargs.get(ATTR_EFFECT)
        commands = [(telink.POWER, 1)]
        if effect in EFFECTS:
            commands.append((EFFECTS[effect], 0))
        if brightness is not None:
            commands.append((telink.DIM, max(1, round(100 * brightness / 255))))
        await self._mesh.send(self._address, commands)
        self._attr_is_on = True
        if brightness is not None:
            self._attr_brightness = brightness
        if effect in EFFECTS:
            self._attr_effect = effect
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._mesh.send(self._address, ((telink.POWER, 0),))
        self._attr_is_on = False
        self.async_write_ha_state()
