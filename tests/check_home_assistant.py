"""Exercise the config flow and light commands against Home Assistant with simulated BLE."""

import asyncio
from pathlib import Path
from shutil import copytree
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from bleak.exc import BleakError
from homeassistant import bootstrap, loader
from homeassistant.config_entries import ConfigEntries
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

DOMAIN = "bluetooth_lightcontroller"
MAC = "A1:B2:C3:D4:E5:F6"


async def check(config: Path) -> None:
    sys.path.insert(0, str(config))
    from custom_components.bluetooth_lightcontroller import mesh, telink

    key = telink.credentials("JYmeshGP", "123")
    nonce = bytes.fromhex("0011223344556677")
    assert telink.login_request(key, nonce).hex() == "0c0011223344556677a113ebbff6cd4ab4"
    assert telink.session_key(key, nonce, bytes.fromhex("0d8899aabbccddeeff2351e5cd0a0944f8")).hex() == (
        "3c40e1cdbc7ddbc73d583c7eca9e29fc"
    )
    mac_bytes = bytes.fromhex(MAC.replace(":", ""))
    assert telink.command(bytes(range(16)), mac_bytes, 0x030201, 7, telink.POWER, 1).hex() == (
        "010203f270ae6a7404d270e078dc918bb396df94"
    )
    status_fixture = bytes.fromhex("aabbcc070041577484501d359fb5c8ad10442002")
    assert telink.status_report(bytes(range(16)), mac_bytes, status_fixture) == {7: (1, 50)}
    assert telink.status_report(bytes(range(16)), mac_bytes, status_fixture[:-1] + b"\x03") == {}

    pairing = SimpleNamespace(properties=["write"])
    command = SimpleNamespace(properties=["write-without-response"])
    status = SimpleNamespace(properties=["notify", "write"])
    characteristics = {telink.PAIR_UUID: pairing, telink.COMMAND_UUID: command, telink.STATUS_UUID: status}
    service = SimpleNamespace(get_characteristic=characteristics.get)
    lamp = SimpleNamespace(
        address=MAC, device=SimpleNamespace(address=MAC), manufacturer_data={telink.MANUFACTURER_ID: bytes(9) + b"\x0b\x00"},
        name="0000", rssi=-42, advertisement=SimpleNamespace(local_name="0000"),
    )
    stronger = SimpleNamespace(
        address="A1:B2:C3:D4:E5:F9", device=SimpleNamespace(address="A1:B2:C3:D4:E5:F9"),
        manufacturer_data={telink.MANUFACTURER_ID: bytes(9) + b"\x09\x00"},
        name="0000", rssi=-30, advertisement=SimpleNamespace(local_name="0000"),
    )
    stale = SimpleNamespace(
        address="A1:B2:C3:D4:E5:F0", device=SimpleNamespace(address="A1:B2:C3:D4:E5:F0"),
        manufacturer_data={telink.MANUFACTURER_ID: bytes(9) + b"\x0a\x00"},
        name="0000", rssi=-20, advertisement=SimpleNamespace(local_name="0000"),
    )
    routes = {}
    written = []
    fail_write = False
    open_links = 0
    connections = 0
    disconnected = asyncio.Event()

    class FakeClient:
        def __init__(self) -> None:
            self.services = SimpleNamespace(get_service=lambda uuid: service if uuid == telink.SERVICE_UUID else None)
            self.is_connected = True

        async def disconnect(self):
            nonlocal open_links
            self.is_connected = False
            open_links -= 1
            disconnected.set()

        async def read_gatt_char(self, characteristic):
            assert characteristic is pairing
            return self.answer

        async def start_notify(self, characteristic, listener):
            assert characteristic is status
            self.listener = listener

        async def write_gatt_char(self, characteristic, payload, response):
            if characteristic is pairing:
                assert response
                key = telink.credentials("0000", "123")
                challenge = payload[1:9]
                assert payload == telink.login_request(key, challenge)
                remote = bytes(range(8))
                self.answer = b"\x0d" + remote + telink._aes(remote.ljust(16, b"\0"), key)[:8]
                self.session = telink.session_key(key, challenge, self.answer)
            elif characteristic is command:
                assert not response
                if fail_write:
                    raise BleakError("simulated write error")
                sequence = int.from_bytes(payload[:3], "little")
                if hasattr(self, "sequence"):
                    assert sequence == self.sequence + 1
                self.sequence = sequence
                arguments = next(expected)
                assert payload == telink.command(self.session, mac_bytes, sequence, *arguments)
                written.append(arguments)
            elif characteristic is status:
                assert response and payload == b"\x01"
                header = bytes.fromhex("aabbcc0b00")
                report_nonce = mac_bytes[::-1][:3] + header
                for values in (bytes([9, 1, 25, 0, 10, 0, 0, 0]), bytes([11, 1, 50, 0, 0, 0, 0, 0])):
                    report = b"\xdc\x11\x02" + values + b"\0\0"
                    wire = (header + telink._tag(self.session, report_nonce, report)
                            + telink._crypt_payload(self.session, report_nonce, report))
                    self.listener(status, bytearray(wire))
            else:
                raise AssertionError("Unexpected GATT characteristic")

    async def connect(_client, device, _name, **kwargs):
        nonlocal open_links, connections
        assert open_links == 0 and device.address == MAC
        open_links += 1
        connections += 1
        return FakeClient()

    def register_callback(_hass, listener, _matcher, _mode):
        for advertisement in (lamp, stronger, stale):
            listener(advertisement, None)
        return lambda: None

    async def scan(_hass, duration):
        assert duration == 4
        routes[MAC] = [SimpleNamespace(ble_device=lamp.device, advertisement=SimpleNamespace(rssi=-75))]
        routes[stronger.address] = [SimpleNamespace(ble_device=stronger.device, advertisement=SimpleNamespace(rssi=-40))]

    expected = iter([
        (11, telink.POWER, 1), (11, 0xF6, 0), (11, telink.DIM, 50),
        (11, telink.POWER, 0), (65535, telink.SET_TIMER, 0x82), (11, telink.CANCEL_TIMER, 0),
        (11, telink.POWER, 1),
    ])
    hass = HomeAssistant(str(config))
    hass.config.skip_pip = True
    loader.async_setup(hass)
    hass.config_entries = ConfigEntries(hass, {})
    assert await bootstrap.async_load_base_functionality(hass)
    hass.config.components.add("bluetooth")
    hass.config.components.add("bluetooth_adapters")
    try:
        with (
            patch.object(mesh.bluetooth, "async_register_callback", register_callback),
            patch.object(mesh.bluetooth, "async_track_unavailable", return_value=lambda: None),
            patch.object(mesh.bluetooth, "async_discovered_service_info", return_value=[
                SimpleNamespace(advertisement=SimpleNamespace(local_name=None), name=MAC, manufacturer_data={}, rssi=-42),
            ]),
            patch.object(mesh.bluetooth, "async_scanner_devices_by_address",
                         side_effect=lambda _hass, address, connectable: routes.get(address, [])) as resolve,
            patch.object(mesh.bluetooth, "async_request_active_scan", side_effect=scan) as request_scan,
            patch.object(mesh, "establish_connection", connect),
        ):
            form = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
            rejected = await hass.config_entries.flow.async_configure(form["flow_id"], {"mesh_name": "0000", "nodes": "999"})
            assert rejected["errors"] == {"nodes": "invalid_nodes"}
            result = await hass.config_entries.flow.async_configure(form["flow_id"], {"mesh_name": "0000", "nodes": "9, 10, 0x0B"})
            assert result["type"] == "create_entry", result
            await hass.async_block_till_done()
            assert sorted(hass.states.async_entity_ids("light")) == ["light.lichtstreng_10", "light.lichtstreng_11", "light.lichtstreng_9"]

            entity = "light.lichtstreng_11"
            await hass.services.async_call("light", "turn_on", {"entity_id": entity, "brightness": 128, "effect": "Twinkelen"}, blocking=True)
            request_scan.assert_awaited_once_with(hass, duration=4)
            assert open_links == connections == 1
            routes.pop(stronger.address)
            assert hass.states.get(entity).state == "on"
            assert hass.states.get(entity).attributes["brightness"] == 128
            fail_write = True
            try:
                await hass.services.async_call("light", "turn_off", {"entity_id": entity}, blocking=True)
            except HomeAssistantError:
                assert hass.states.get(entity).state == "on"
            else:
                raise AssertionError("The GATT write failure was swallowed")
            fail_write = False
            await hass.services.async_call("light", "turn_off", {"entity_id": entity}, blocking=True)
            assert hass.states.get(entity).state == "off"
            await hass.services.async_call(DOMAIN, "timer_instellen", {"adres": 65535, "uren": 2, "herhalen": True}, blocking=True)
            await hass.services.async_call(DOMAIN, "timer_annuleren", {"adres": 11}, blocking=True)
            assert open_links == 1 and connections == 2
            report = await hass.services.async_call(DOMAIN, "status_opvragen", {}, blocking=True, return_response=True)
            assert report["strengen"]["000B"] == {"status": 1, "helderheid": 50}
            assert len(written) == 6 and open_links == 0
            resolve.assert_any_call(hass, stale.address, connectable=True)
            disconnected.clear()
            with patch.object(mesh, "_SESSION_IDLE_TIMEOUT", 0.02):
                await hass.services.async_call("light", "turn_on", {"entity_id": entity}, blocking=True)
                await asyncio.wait_for(disconnected.wait(), timeout=1)
            assert len(written) == 7 and open_links == 0

            reconfigure = await hass.config_entries.flow.async_init(
                DOMAIN, context={"source": "reconfigure", "entry_id": result["result"].entry_id},
            )
            result = await hass.config_entries.flow.async_configure(reconfigure["flow_id"], {"mesh_name": "0000", "nodes": "9, 10, 11, 12"})
            assert result["reason"] == "reconfigure_successful", result
            await hass.async_block_till_done()
            assert "light.lichtstreng_12" in hass.states.async_entity_ids("light")
    finally:
        await hass.async_stop(force=True)


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        root = Path(directory)
        source = Path(__file__).resolve().parents[1] / "custom_components"
        copytree(source, root / "custom_components")
        asyncio.run(check(root))
    print("Bluetooth Lightcontroller: protocol, setup, light commands, timer, status and reconfigure passed.")
