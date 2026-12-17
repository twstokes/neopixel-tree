"""Local MCP control for the NeoPixel Tree's encrypted ESPHome API."""

import asyncio
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any

import yaml
from aioesphomeapi import (
    APIClient, APIConnectionError, LightInfo, LightState, NumberInfo, NumberState, UserService,
)
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field

SPEED_NAMES = ("Routine Speed", "Tree Routine Speed")
PIXEL_ACTION = "set_tree_pixels"
EMBER_PALETTE_ACTION = "set_ember_glow_palette"
CUSTOM_PATTERN = "Custom Pixels"
SPEED_ADJUSTABLE_PATTERNS = (
    "Rainbow Flow", "Rainbow Cycle", "Theater Chase", "Candy Cane",
    "Aurora", "Golden Comets", "Ember Glow",
)
HexColor = Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$", description="RGB color as #RRGGBB.")]


class PixelColor(BaseModel):
    color: HexColor
    brightness_percent: Annotated[int, Field(ge=0, le=100)] = 100


class PixelEdit(PixelColor):
    index: Annotated[int, Field(ge=0, description="Zero-based LED index along the strip.")]

mcp = FastMCP(
    "NeoPixel Tree",
    instructions=(
        "Control the NeoPixel LED Christmas tree. Use get_tree_state to read its current settings "
        "and available patterns. Use set_tree for whole-tree settings and routine speed. "
        "Use set_tree_pixels for individual LEDs or a repeating palette. "
        "Use set_ember_glow_palette to run Ember Glow with custom colors."
    ),
)


@asynccontextmanager
async def tree_connection() -> AsyncIterator[
    tuple[APIClient, LightInfo, NumberInfo | None, dict[str, UserService]]
]:
    secrets_file = Path(__file__).with_name("secrets.yaml")
    try:
        secrets = yaml.load(secrets_file.read_text(), Loader=yaml.BaseLoader) or {}
    except (OSError, yaml.YAMLError):
        raise RuntimeError("Could not read ESPHome secrets.yaml beside tree_mcp.py.") from None
    key = secrets.get("api_encryption_key")
    if not key:
        raise RuntimeError("Set api_encryption_key in ESPHome secrets.yaml.")
    host = os.getenv("TREE_HOST") or secrets.get("static_ip") or "neopixel-tree.local"
    client = APIClient(host, 6053, noise_psk=key, client_info="NeoPixel Tree MCP")
    try:
        async with asyncio.timeout(10):
            await client.connect(login=True)
            entities, services = await client.list_entities_services()
            lights = [entity for entity in entities if isinstance(entity, LightInfo)]
            if len(lights) != 1:
                raise RuntimeError("Expected exactly one light on the configured ESPHome tree.")
            speed = next(
                (entity for entity in entities if isinstance(entity, NumberInfo) and entity.name in SPEED_NAMES),
                None,
            )
            yield client, lights[0], speed, {service.name: service for service in services}
    except (APIConnectionError, TimeoutError) as exc:
        raise RuntimeError(
            f"ESPHome request to {host} failed ({type(exc).__name__}). "
            "Check that the tree is online and that its address and API key match."
        ) from exc
    finally:
        await client.disconnect()


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False))
async def get_tree_state() -> dict[str, Any]:
    """Read power, brightness, base RGB color, active pattern, and supported controls."""
    async with tree_connection() as (client, light, speed, services):
        state_received = asyncio.get_running_loop().create_future()
        speed_received = asyncio.get_running_loop().create_future() if speed else None

        def on_state(state):
            if isinstance(state, LightState) and state.key == light.key and not state_received.done():
                state_received.set_result(state)
            if speed is not None and speed_received is not None and isinstance(state, NumberState):
                if state.key == speed.key and not state.missing_state and not speed_received.done():
                    speed_received.set_result(round(state.state))

        client.subscribe_states(on_state)
        state = await state_received
        rgb = tuple(
            round(channel * state.color_brightness * 255)
            for channel in (state.red, state.green, state.blue)
        )
        pattern = state.effect or "None"
        available_patterns = [
            effect for effect in light.effects if effect not in ("None", CUSTOM_PATTERN)
        ]
        return {
            "power": "on" if state.state else "off",
            "brightness_percent": round(state.brightness * 100),
            "color": "#{:02X}{:02X}{:02X}".format(*rgb),
            "pattern": None if pattern.casefold() == "none" else pattern,
            "available_patterns": available_patterns,
            "routine_speed_percent": await speed_received if speed_received is not None else None,
            "speed_adjustable_patterns": [
                effect for effect in available_patterns if speed and effect in SPEED_ADJUSTABLE_PATTERNS
            ],
            "pixel_control_supported": PIXEL_ACTION in services,
            "ember_glow_palette_supported": EMBER_PALETTE_ACTION in services,
        }


@mcp.tool(annotations=ToolAnnotations(destructiveHint=False, idempotentHint=True, openWorldHint=False))
async def set_tree(
    power: Annotated[bool | None, Field(description="True to turn on, false to turn off.")] = None,
    brightness_percent: Annotated[int | None, Field(ge=1, le=100)] = None,
    color: HexColor | None = None,
    pattern: Annotated[str | None, Field(description="Firmware pattern name, or 'none' for solid color.")] = None,
    speed_percent: Annotated[int | None, Field(ge=10, le=400)] = None,
) -> dict[str, bool]:
    """Change tree power, brightness (1–100), solid color, or a firmware pattern.

    Setting a color or pattern turns the tree on. Request power=false separately.
    Setting brightness alone preserves power. Setting a color clears the active pattern.
    Speed is a shared setting for moving routines, from 10% to 400% (100% is normal).
    Use get_tree_state to discover available patterns and which ones support speed.
    """
    if all(value is None for value in (power, brightness_percent, color, pattern, speed_percent)):
        raise ValueError("Provide power, brightness_percent, color, pattern, or speed_percent.")
    if power is False and (color is not None or pattern is not None):
        raise ValueError("Request power=false separately from a color or pattern change.")
    if pattern is not None:
        pattern = pattern.strip()
        if color is not None and pattern.casefold() != "none":
            raise ValueError("Choose a solid color or a pattern in the same request.")

    changes = {}
    if power is not None:
        changes["state"] = power
    elif color is not None or pattern is not None:
        changes["state"] = True
    if brightness_percent is not None:
        changes["brightness"] = brightness_percent / 100
    if color is not None:
        rgb = tuple(int(color[index:index + 2], 16) / 255 for index in (1, 3, 5))
        changes["rgb"] = rgb
        changes["color_brightness"] = max(rgb)
        changes["effect"] = "None"

    async with tree_connection() as (client, light, speed, _):
        if pattern is not None:
            if pattern.casefold() == CUSTOM_PATTERN.casefold():
                raise ValueError("Use set_tree_pixels to display custom pixels.")
            effects = {effect.casefold(): effect for effect in light.effects}
            effects["none"] = "None"
            if pattern.casefold() not in effects:
                raise ValueError(f"Unknown pattern {pattern!r}. Choose from {', '.join(effects.values())}.")
            changes["effect"] = effects[pattern.casefold()]
        if speed_percent is not None:
            if speed is None:
                raise RuntimeError("Routine speed requires updated ESPHome tree firmware.")
            if pattern is not None and changes["effect"] not in SPEED_ADJUSTABLE_PATTERNS:
                raise ValueError(f"{changes['effect']} has no adjustable speed.")
            client.number_command(speed.key, speed_percent)
        if changes:
            client.light_command(light.key, **changes)
        # The native light command has no response. Wait for a subsequent API reply.
        await client.device_info()
    return {"command_sent": True}


@mcp.tool(annotations=ToolAnnotations(destructiveHint=False, idempotentHint=True, openWorldHint=False))
async def set_tree_pixels(
    pixels: Annotated[list[PixelEdit] | None, Field(min_length=1)] = None,
    repeat: Annotated[list[PixelColor] | None, Field(min_length=1)] = None,
) -> dict[str, bool]:
    """Turn on Custom Pixels using indexed edits or a repeating palette.

    Supply either pixels with unique zero-based indices, or repeat with colors in strip order.
    The first indexed edit starts from black, and later edits preserve other pixels while
    Custom Pixels is active. A repeating palette replaces the full strip.
    Each color can specify brightness from 0% to 100%, scaled by the tree's master brightness.
    """
    if (pixels is None) == (repeat is None):
        raise ValueError("Provide either pixels or repeat.")
    indices = [pixel.index for pixel in pixels] if pixels is not None else []
    if len(indices) != len(set(indices)):
        raise ValueError("Each LED index can appear only once per request.")
    colors = []
    for pixel in pixels if pixels is not None else repeat:
        packed = 0
        for offset in (1, 3, 5):
            channel = int(pixel.color[offset:offset + 2], 16)
            packed = (packed << 8) | round(channel * pixel.brightness_percent / 100)
        colors.append(packed)

    async with tree_connection() as (client, _, _, services):
        pixel_action = services.get(PIXEL_ACTION)
        if pixel_action is None:
            raise RuntimeError("Pixel control requires updated ESPHome tree firmware.")
        response = await client.execute_service(
            pixel_action, {"indices": indices, "colors": colors}, return_response=True
        )
        if response is None or not response.success:
            raise ValueError(response.error_message if response else "The tree did not acknowledge the pixel update.")
    return {"pixels_set": True}


@mcp.tool(annotations=ToolAnnotations(destructiveHint=False, idempotentHint=True, openWorldHint=False))
async def set_ember_glow_palette(
    low_color: HexColor = "#410702",
    high_color: HexColor = "#FF6610",
) -> dict[str, bool]:
    """Start Ember Glow with custom shadow and highlight colors.

    Call with no arguments to restore the original colors. The palette lasts
    until the tree restarts or another palette is set.
    """
    async with tree_connection() as (client, _, _, services):
        action = services.get(EMBER_PALETTE_ACTION)
        if action is None:
            raise RuntimeError("Custom Ember Glow colors require updated ESPHome tree firmware.")
        response = await client.execute_service(
            action,
            {"low": int(low_color[1:], 16), "high": int(high_color[1:], 16)},
            return_response=True,
        )
        if response is None or not response.success:
            raise ValueError(response.error_message if response else "The tree did not acknowledge the palette.")
    return {"palette_set": True}


if __name__ == "__main__":
    mcp.run()
