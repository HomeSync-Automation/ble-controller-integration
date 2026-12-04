"""Configure the light mesh from Home Assistant."""

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.helpers.selector import TextSelector, TextSelectorConfig, TextSelectorType

from .const import CONF_MESH_NAME, CONF_NODES, CONF_PASSWORD, DEFAULT_NODES, DOMAIN
from .telink import credentials


def parse_nodes(value: str) -> list[int]:
    """Accept comma-separated decimal or 0x-prefixed node addresses."""
    parts = (part.strip() for part in value.split(","))
    nodes = list(dict.fromkeys(int(part, 16 if part.lower().startswith("0x") else 10) for part in parts))
    if not nodes or any(not 1 <= node <= 255 for node in nodes):
        raise ValueError("Node addresses must be between 1 and 255")
    return nodes


class BluetoothLightcontrollerConfigFlow(ConfigFlow, domain=DOMAIN):
    """Register a configured Telink light mesh."""

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return await self._async_configure("user", user_input)

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return await self._async_configure("reconfigure", user_input)

    async def _async_configure(self, step: str, user_input: dict[str, Any] | None) -> ConfigFlowResult:
        entry = self._get_reconfigure_entry() if step == "reconfigure" else None
        errors: dict[str, str] = {}
        if user_input is not None:
            mesh = user_input[CONF_MESH_NAME]
            password = user_input.get(CONF_PASSWORD) or (entry.data[CONF_PASSWORD] if entry else "123")
            try:
                credentials(mesh, password)
            except ValueError:
                errors["base"] = "invalid_credentials"
            try:
                nodes = parse_nodes(user_input[CONF_NODES])
            except ValueError:
                errors[CONF_NODES] = "invalid_nodes"

            if not errors:
                data = {CONF_MESH_NAME: mesh, CONF_PASSWORD: password, CONF_NODES: nodes}
                await self.async_set_unique_id(mesh)
                if entry is not None:
                    self._abort_if_unique_id_mismatch()
                    return self.async_update_reload_and_abort(entry, data_updates=data, reload_even_if_entry_is_unchanged=False)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(title=f"Mesh {mesh}", data=data)

        mesh = entry.data[CONF_MESH_NAME] if entry else "0000"
        nodes = entry.data[CONF_NODES] if entry else DEFAULT_NODES
        schema = vol.Schema({
            vol.Required(CONF_MESH_NAME, default=mesh): str,
            vol.Optional(CONF_PASSWORD): TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD)),
            vol.Required(CONF_NODES, default=", ".join(map(str, nodes))): str,
        })
        if user_input is not None:
            schema = self.add_suggested_values_to_schema(schema, {
                CONF_MESH_NAME: user_input[CONF_MESH_NAME], CONF_NODES: user_input[CONF_NODES],
            })
        return self.async_show_form(step_id=step, data_schema=schema, errors=errors)
