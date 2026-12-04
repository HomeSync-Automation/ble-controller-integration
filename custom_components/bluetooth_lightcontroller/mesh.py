"""Connect to the configured light mesh through Home Assistant Bluetooth."""

import asyncio
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
import logging
from secrets import randbelow, token_bytes

from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.backends.device import BLEDevice
from bleak.exc import BleakError
from bleak_retry_connector import BleakClientWithServiceCache, establish_connection

from homeassistant.components import bluetooth
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.dispatcher import async_dispatcher_send

from . import telink
from .const import CONF_MESH_NAME, CONF_NODES, CONF_PASSWORD, DOMAIN

_LOGGER = logging.getLogger(__name__)
_GATT_TIMEOUT = 8
_CONNECT_TIMEOUT = 15
_SESSION_IDLE_TIMEOUT = 8


@dataclass(slots=True)
class _Session:
    client: BleakClientWithServiceCache
    key: bytes
    mac: bytes
    command: BleakGATTCharacteristic
    status: BleakGATTCharacteristic | None
    node: int
    sequence: int


class LightMesh:
    """Reuse a single mesh login across commands sent in quick succession."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self._hass = hass
        self._entry = entry
        self.name: str = entry.data[CONF_MESH_NAME]
        self.nodes = tuple(entry.data[CONF_NODES])
        self.availability_signal = f"{DOMAIN}_{entry.entry_id}_availability"
        self._credentials = telink.credentials(self.name, entry.data[CONF_PASSWORD])
        self._lock = asyncio.Lock()
        self._available: dict[str, int] = {}
        self._tracked: set[str] = set()
        self._session: _Session | None = None
        self._idle_timer: asyncio.TimerHandle | None = None
        self._idle_token: object | None = None
        self._closed = False

    @property
    def available(self) -> bool:
        return bool(self._available)

    @callback
    def start(self) -> None:
        self._entry.async_on_unload(bluetooth.async_register_callback(
            self._hass, self._advertisement,
            {"manufacturer_id": telink.MANUFACTURER_ID, "connectable": True},
            bluetooth.BluetoothScanningMode.ACTIVE,
        ))

    @callback
    def _advertisement(self, info: bluetooth.BluetoothServiceInfoBleak, _change: bluetooth.BluetoothChange) -> None:
        name = info.advertisement.local_name or info.name
        node = telink.advertised_node(info.manufacturer_data)
        if node is None or node not in self.nodes or name.rstrip("\x00") != self.name:
            return
        was_available = self.available
        self._available[info.address] = node
        if info.address not in self._tracked:
            self._tracked.add(info.address)
            self._entry.async_on_unload(bluetooth.async_track_unavailable(
                self._hass, self._unavailable, info.address, connectable=True,
            ))
        if not was_available:
            async_dispatcher_send(self._hass, self.availability_signal)

    @callback
    def _unavailable(self, info: bluetooth.BluetoothServiceInfoBleak) -> None:
        was_available = self.available
        self._available.pop(info.address, None)
        if was_available and not self.available:
            async_dispatcher_send(self._hass, self.availability_signal)

    def _candidates(self, target: int | None) -> list[tuple[int, BLEDevice]]:
        # HA's shared history can outlive every scanner's route to an address.
        ranked: list[tuple[bool, int, int, BLEDevice]] = []
        for address, node in self._available.items():
            routes = bluetooth.async_scanner_devices_by_address(self._hass, address, connectable=True)
            best = max(routes, key=lambda route: route.advertisement.rssi, default=None)
            if best is not None:
                ranked.append((node != target, -best.advertisement.rssi, node, best.ble_device))
        ranked.sort(key=lambda route: route[:3])
        return [(node, device) for _, _, node, device in ranked]

    async def _disconnect(self, client: BleakClientWithServiceCache | None) -> None:
        if client is not None and client.is_connected:
            with suppress(BleakError, TimeoutError, OSError):
                async with asyncio.timeout(_GATT_TIMEOUT):
                    await client.disconnect()

    def _cancel_idle_timer(self) -> None:
        self._idle_token = None
        if self._idle_timer is not None:
            self._idle_timer.cancel()
            self._idle_timer = None

    async def _drop_session(self) -> None:
        self._cancel_idle_timer()
        session, self._session = self._session, None
        if session is not None:
            await self._disconnect(session.client)

    async def _expire_session(self, token: object) -> None:
        async with self._lock:
            if self._idle_token is token:
                await self._drop_session()

    def _arm_idle_timer(self) -> None:
        token = self._idle_token = object()

        @callback
        def expire() -> None:
            self._hass.async_create_task(self._expire_session(token))

        self._idle_timer = self._hass.loop.call_later(_SESSION_IDLE_TIMEOUT, expire)

    async def close(self) -> None:
        self._closed = True
        async with self._lock:
            await self._drop_session()

    async def _open_session(self, target: int | None, devices: list[tuple[int, BLEDevice]]) -> _Session:
        if not devices:
            await bluetooth.async_request_active_scan(self._hass, duration=4)
            devices = self._candidates(target)
        if not devices:
            raise HomeAssistantError("De Bluetooth-proxy ziet op dit moment geen bereikbare lichtstreng. Controleer het bereik.")

        last_error: Exception | None = None
        authentication_error = False
        for node, device in devices[:3]:
            client = None
            session = None
            try:
                async with asyncio.timeout(_CONNECT_TIMEOUT):
                    client = await establish_connection(
                        BleakClientWithServiceCache, device, device.address, max_attempts=2,
                    )
                session = await self._login(client, device.address, node)
                return session
            except (BleakError, TimeoutError, OSError, ValueError) as err:
                last_error = err
                authentication_error |= isinstance(err, ValueError)
                _LOGGER.debug("Bluetooth-login voor doel %s via streng %s (%s) mislukt: %r",
                              target, node, device.address, err)
            finally:
                if session is None:
                    await self._disconnect(client)

        if authentication_error:
            raise HomeAssistantError("Mesh-login geweigerd. Controleer de meshnaam en het wachtwoord.") from last_error
        raise HomeAssistantError("Verbinden met de lichtstrengen is mislukt.") from last_error

    @asynccontextmanager
    async def _connection(self, target: int | None = None, *, keep_open: bool = True) -> AsyncIterator[_Session]:
        async with self._lock:
            if self._closed:
                raise HomeAssistantError("Deze lichtcontroller is niet geladen.")
            self._cancel_idle_timer()
            devices = self._candidates(target)
            session = self._session
            direct_route = bool(devices and devices[0][0] == target)
            if (session is None or not session.client.is_connected or session.sequence >= 0xFFFF00
                    or (direct_route and session.node != target)):
                await self._drop_session()
                session = self._session = await self._open_session(target, devices)

            completed = False
            try:
                yield session
                completed = True
            finally:
                if completed and keep_open and session.client.is_connected:
                    self._arm_idle_timer()
                else:
                    await self._drop_session()

    async def _login(self, client: BleakClientWithServiceCache, address: str, node: int) -> _Session:
        service = client.services.get_service(telink.SERVICE_UUID)
        if service is None:
            raise BleakError("De Telink GATT-service ontbreekt.")
        pairing = service.get_characteristic(telink.PAIR_UUID)
        command = service.get_characteristic(telink.COMMAND_UUID)
        if pairing is None or command is None:
            raise BleakError("De GATT-kenmerken voor bediening ontbreken.")

        challenge = token_bytes(8)
        async with asyncio.timeout(_GATT_TIMEOUT):
            await client.write_gatt_char(pairing, telink.login_request(self._credentials, challenge), response=True)
            answer = bytes(await client.read_gatt_char(pairing))
        key = telink.session_key(self._credentials, challenge, answer)
        mac = bytes.fromhex(address.replace(":", ""))
        return _Session(client, key, mac, command, service.get_characteristic(telink.STATUS_UUID),
                        node, randbelow(0xFFFF00 - 1) + 1)

    async def send(self, address: int, commands: Sequence[tuple[int, int]]) -> None:
        """Write commands in order without replaying a partially sent batch."""
        async with self._connection(address) as session:
            try:
                for index, (opcode, parameter) in enumerate(commands):
                    if index:
                        await asyncio.sleep(0.09)
                    frame = telink.command(session.key, session.mac, session.sequence, address, opcode, parameter)
                    session.sequence += 1
                    async with asyncio.timeout(_GATT_TIMEOUT):
                        await session.client.write_gatt_char(
                            session.command, frame, response="write" in session.command.properties,
                        )
            except (BleakError, TimeoutError, OSError) as err:
                raise HomeAssistantError("De Bluetooth-opdracht kon niet volledig worden verzonden.") from err

    async def read_status(self) -> dict[str, dict[str, int]]:
        """Read raw authenticated status bytes without changing the assumed light state."""
        async with self._connection(keep_open=False) as session:
            if session.status is None:
                raise HomeAssistantError("De verbonden lichtstreng biedt geen GATT-status aan.")
            reports: dict[int, tuple[int, int]] = {}
            received = asyncio.Event()

            def on_status(_sender: BleakGATTCharacteristic, payload: bytearray) -> None:
                reports.update(telink.status_report(session.key, session.mac, bytes(payload)))
                if reports.keys() >= set(self.nodes):
                    received.set()

            try:
                async with asyncio.timeout(_GATT_TIMEOUT):
                    await session.client.start_notify(session.status, on_status)
                    await session.client.write_gatt_char(session.status, b"\x01", response=True)
            except (BleakError, TimeoutError, OSError) as err:
                raise HomeAssistantError("De Bluetooth-status kon niet worden opgevraagd.") from err

            with suppress(TimeoutError):
                await asyncio.wait_for(received.wait(), 2.2)
            if not reports:
                raise HomeAssistantError("Er is geen geldig statusbericht ontvangen.")
            return {
                f"{node:04X}": {"status": status, "helderheid": brightness}
                for node, (status, brightness) in sorted(reports.items())
            }
