"""Camera platform for the Teyes integration.

The head unit streams each of its cameras through the Teyes cloud. Asking for
the stream tells the car to start (an MQTT command), then `lives/getLives`
hands back play URLs — HLS and HTTP-FLV among them, both of which Home
Assistant can play directly, so no WebRTC bridge is needed. The car has to be
online for the URLs to carry actual video.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from typing import Any

import aiohttp

from homeassistant.components.camera import Camera, CameraEntityFeature
from homeassistant.components.stream import Stream
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import carinfo
from .binary_sensor import _ignition
from .const import CAMERA_DIRECTIONS, DOMAIN
from .coordinator import TeyesCommandError, TeyesCoordinator
from .entity import TeyesEntity

_LOGGER = logging.getLogger(__name__)

# Re-fetch the play URLs once they are this old; the URL's own auth_key lasts
# a while, but a fresh one is cheap and avoids a mid-view expiry.
_URL_TTL = 120
# How long a watched stream may be down (the car's link dropped) before it is ended.
DROP_TOLERANCE = 600
# Write the last frame to disk at most this often (it is shown while the car is offline
# and survives restarts).
_SAVE_EVERY = 60
# The unit reaches the cloud only for a few minutes at the start and end of a drive,
# so nobody is looking then and no last picture was ever kept (2026-11-09: the cards sat
# unavailable while parked). When the car is parked and online, the front camera takes
# one picture by itself -- at most this often, as each costs ~2-5 MB of the car's SIM.
PARKED_STILL_EVERY = 3 * 3600
# The other cameras get one too, so their cards are not empty while the car is off
# (2026-11-28: only the front camera showed, "it detects one camera"), but less often:
# each picture costs the same SIM data.
PARKED_STILL_EVERY_OTHER = 12 * 3600
# After an attempt that got no picture, try again on a later online window after this.
PARKED_STILL_RETRY = 20 * 60
PARKED_STILL_DIRECTION = "top"
# The unit streams one camera at a time, so the automatic pictures of one car are
# taken one after another.
_PARKED_LOCKS: dict[str, asyncio.Lock] = {}
_PLACEHOLDER: bytes | None = None


def _placeholder() -> bytes:
    """A plain picture for a camera that has never sent one (blocking: Pillow)."""
    global _PLACEHOLDER  # noqa: PLW0603 - drawn once
    if _PLACEHOLDER is None:
        from io import BytesIO

        from PIL import Image, ImageDraw

        image = Image.new("RGB", (640, 360), (28, 32, 38))
        draw = ImageDraw.Draw(image)
        draw.rectangle((0, 0, 639, 359), outline=(70, 78, 90), width=2)
        for row, line in enumerate(("No picture yet", "It appears after the car has been online")):
            width = draw.textlength(line)
            draw.text(((640 - width) / 2, 160 + row * 22), line, fill=(200, 205, 212))
        buffer = BytesIO()
        image.save(buffer, "JPEG", quality=80)
        _PLACEHOLDER = buffer.getvalue()
    return _PLACEHOLDER


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Set up a camera per fitted lens on each selected car."""
    coordinator: TeyesCoordinator = hass.data[DOMAIN][entry.entry_id]
    entities: list[TeyesCamera] = []
    for device_id in coordinator.selected:
        fitted = carinfo.cameras(coordinator.car(device_id))
        # Fall back to every direction if the car does not list its lenses.
        directions = [d for d in CAMERA_DIRECTIONS if d in fitted] or list(
            CAMERA_DIRECTIONS
        )
        entities += [TeyesCamera(coordinator, device_id, d) for d in directions]
    async_add_entities(entities)


class TeyesCamera(TeyesEntity, Camera):
    """One of the head unit's cameras, streamed from the cloud."""

    _attr_supported_features = CameraEntityFeature.STREAM

    def __init__(
        self, coordinator: TeyesCoordinator, device_id: str, direction: str
    ) -> None:
        TeyesEntity.__init__(self, coordinator, device_id, f"camera_{direction}")
        Camera.__init__(self)
        self._direction = direction
        self._attr_translation_key = f"camera_{direction}"
        self._urls: dict[str, Any] = {}
        self._urls_at = 0.0
        self._last_image: bytes | None = None
        self._down_since: float | None = None
        self._saved_at = 0.0
        self._parked_try_at = 0.0  # wall clock of the last automatic attempt
        self._parked_task: asyncio.Task | None = None
        self._picture_at: float | None = None  # wall clock of the kept picture

    @property
    def _image_path(self) -> str:
        return self.hass.config.path(
            ".storage", f"{DOMAIN}.{self._device_id}.{self._direction}.jpg"
        )

    async def async_added_to_hass(self) -> None:
        """Bring back the last frame from before a restart."""
        await super().async_added_to_hass()

        def _load() -> tuple[bytes | None, float | None]:
            try:
                with open(self._image_path, "rb") as file:
                    return file.read(), os.path.getmtime(self._image_path)
            except OSError:
                return None, None

        self._last_image, self._picture_at = await self.hass.async_add_executor_job(_load)

    @property
    def available(self) -> bool:
        """Every fitted camera is always there: live while the car is online, its
        last frame offline, and a plain "no picture yet" card until it has sent one.

        It used to read unavailable with no frame, which left one camera of four on
        the dashboard and looked as if the others had not been found.
        """
        return super().available

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        attrs: dict[str, Any] = {
            "live": self.coordinator.is_online(self._device_id),
            "has_picture": self._last_image is not None,
        }
        if self._picture_at:
            attrs["picture_taken_at"] = time.strftime(
                "%Y-%m-%dT%H:%M:%S%z", time.localtime(self._picture_at)
            )
        return attrs

    def _keep_image(self, image: bytes) -> None:
        """Remember a frame, and write it to disk now and then."""
        self._last_image = image
        self._picture_at = time.time()
        if time.monotonic() - self._saved_at < _SAVE_EVERY:
            return
        self._saved_at = time.monotonic()

        def _save() -> None:
            tmp = self._image_path + ".tmp"
            with open(tmp, "wb") as file:
                file.write(image)
            os.replace(tmp, self._image_path)

        self.hass.async_add_executor_job(_save)

    @callback
    def _handle_coordinator_update(self) -> None:
        super()._handle_coordinator_update()
        if self._wants_parked_still():
            self._parked_try_at = time.time()
            self._parked_task = self.hass.async_create_background_task(
                self._async_parked_still(), f"teyes parked still {self._device_id}"
            )

    def _wants_parked_still(self) -> bool:
        """Parked, online, nobody using a camera, and the kept picture is old."""
        if self._parked_task is not None and not self._parked_task.done():
            return False
        now = time.time()
        every = (PARKED_STILL_EVERY if self._direction == PARKED_STILL_DIRECTION
                 else PARKED_STILL_EVERY_OTHER)
        if self._picture_at and now - self._picture_at < every:
            return False
        if now - self._parked_try_at < PARKED_STILL_RETRY:
            return False
        if not self.coordinator.is_online(self._device_id):
            return False
        if _ignition(self.coordinator, self._device_id) is not False:
            return False
        return self.coordinator.live_camera.get(self._device_id) is None and not self._watched()

    async def _async_parked_still(self) -> None:
        """Take one picture, then stop the car's upload at once.

        One camera of a car at a time (the lock), and the conditions are looked at
        again once it is this camera's turn: the car may have gone, or someone may
        have opened a camera meanwhile.
        """
        lock = _PARKED_LOCKS.setdefault(self._device_id, asyncio.Lock())
        async with lock:
            if (
                not self.coordinator.is_online(self._device_id)
                or _ignition(self.coordinator, self._device_id) is not False
                or self.coordinator.live_camera.get(self._device_id) is not None
                or self._watched()
            ):
                self._parked_try_at = 0.0  # not an attempt: free to try on the next update
                return
            await self._async_take_parked_still()

    async def _async_take_parked_still(self) -> None:
        started = False
        try:
            source = self._source(await self._async_go_live(take_over=False))
            if not source:
                return
            started = True
            await self._async_wait_for_video(source, timeout=30)
            from homeassistant.components.ffmpeg import async_get_image

            image = await async_get_image(self.hass, source)
            if image:
                self._saved_at = 0.0
                self._keep_image(image)
                self.async_write_ha_state()
        except Exception as err:  # noqa: BLE001 - best effort; retried on a later window
            _LOGGER.debug("Parked still for %s failed: %s", self._device_id, err)
        finally:
            if started and not self._watched():
                await self.coordinator.async_release_live(self._device_id, self._direction)

    def _watched(self) -> bool:
        """Whether someone is playing this camera's stream right now.

        A stream whose source died keeps its outputs while the worker retries (seen
        retrying an expired URL for 6 h). A short drop is not that: the unit's link
        comes back within minutes, so a stream that went down counts as watched for
        DROP_TOLERANCE more -- long enough for the car to return and the start to be
        re-sent (auto-renew) -- and only then is it ended.
        """
        if not (self.stream and self.stream.outputs()):
            self._down_since = None
            return False
        if self.stream.available:
            self._down_since = None
            return True
        if self._down_since is None:
            self._down_since = time.monotonic()
        return time.monotonic() - self._down_since < DROP_TOLERANCE

    async def _async_end_stream(self) -> None:
        """The car stopped pushing this camera: end the HA stream rather than let it
        retry a dead URL. The next viewing restarts it (async_create_stream)."""
        if self.stream is not None:
            # Keep its last frame for the card first: the car is about to go quiet.
            if self._watched():
                try:
                    if image := await self.stream.async_get_image():
                        self._saved_at = 0.0
                        self._keep_image(image)
                except Exception:  # noqa: BLE001 - a missing frame must not block the stop
                    pass
            await self.stream.stop()

    async def _async_go_live(self, *, take_over: bool) -> dict[str, Any] | None:
        """Fetch the play URLs and get the car pushing this camera.

        `lives/getLives` returns routes, each with a `push_url` (where the car must publish)
        and the play URLs that serve that same stream; the coordinator sends the start with
        that push URL and keeps the car on one camera at a time. Returns None when the car
        stays on another camera (take_over=False) or cannot be reached.
        """
        if not self._urls or (time.monotonic() - self._urls_at) > _URL_TTL:
            app_version = self.car.get("app_version") or 0
            self._urls = await self.coordinator.client.async_get_lives(
                self._device_id, self._direction, app_version=app_version
            )
            self._urls_at = time.monotonic()
        try:
            live = await self.coordinator.async_live(
                self._device_id,
                self._direction,
                self._urls.get("push_url") or "",
                take_over=take_over,
                watched=self._watched,
                on_stop=self._async_end_stream,
            )
        except TeyesCommandError as err:
            _LOGGER.warning("Could not start live for %s: %s", self._device_id, err)
            return None
        return self._urls if live else None

    @staticmethod
    def _source(urls: dict[str, Any] | None) -> str | None:
        """FLV first (video within seconds of the start), HLS as the fallback."""
        return (urls.get("flv_play_url") or urls.get("hls_play_url")) if urls else None

    async def _async_wait_for_video(self, url: str, timeout: float = 20) -> None:
        """Wait until the play URL serves video: the car takes 5-20 s to start pushing,
        and a stream opened before that fails and only retries 10+ s later.

        The CDN answers 200 at once even when nothing is being pushed and then sends no
        body, so only actual bytes count (an FLV starts with b"FLV")."""
        session = async_get_clientsession(self.hass)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                async with session.get(
                    url, timeout=aiohttp.ClientTimeout(total=5, sock_read=4)
                ) as resp:
                    if resp.status == 200 and await resp.content.read(3):
                        return
            except (aiohttp.ClientError, TimeoutError):
                pass
            await asyncio.sleep(1)

    async def async_create_stream(self) -> Stream | None:
        """Switch the car to this camera every time someone opens it.

        Home Assistant builds a camera's Stream once and reuses it, with the URL it got
        first, for every later viewer — so without this a second viewing never asked the
        car to start again, and played a URL whose auth key may have expired.
        """
        source = None
        if self.coordinator.is_online(self._device_id):
            source = self._source(await self._async_go_live(take_over=True))
        if source:
            await self._async_wait_for_video(source)
            if self.stream is not None and self.stream.source != source:
                self.stream.update_source(source)
        return await super().async_create_stream()

    async def stream_source(self) -> str | None:
        """The play URL, with the car switched to this camera."""
        if not self.coordinator.is_online(self._device_id):
            return None
        return self._source(await self._async_go_live(take_over=True))

    async def async_camera_image(
        self, width: int | None = None, height: int | None = None
    ) -> bytes | None:
        """A still frame: from the playing stream, else pulled with ffmpeg.

        A still never switches the car away from another camera, and the car offline
        is not asked at all: both show the last frame (kept on disk across restarts),
        so a dashboard of camera cards neither flips the car nor goes blank.
        Frames are kept full size; Home Assistant scales them for each card.
        """
        if not self.coordinator.is_online(self._device_id):
            return self._last_image or await self.hass.async_add_executor_job(_placeholder)
        image = None
        if self._watched():
            try:
                image = await self.stream.async_get_image()
            except Exception:  # noqa: BLE001 - fall back to ffmpeg
                image = None
        if image is None:
            source = self._source(await self._async_go_live(take_over=False))
            if not source:
                return self._last_image or await self.hass.async_add_executor_job(_placeholder)
            try:
                from homeassistant.components.ffmpeg import async_get_image

                image = await async_get_image(self.hass, source)
            except Exception as err:  # noqa: BLE001 - ffmpeg may be absent/timeout
                _LOGGER.debug("Could not grab a still for %s: %s", self.entity_id, err)
                image = None
        if image:
            self._keep_image(image)
        return image or self._last_image or await self.hass.async_add_executor_job(_placeholder)

    async def async_will_remove_from_hass(self) -> None:
        """Stop the push if it is this camera's when the entity goes away."""
        await self.coordinator.async_release_live(self._device_id, self._direction)
        await super().async_will_remove_from_hass()
