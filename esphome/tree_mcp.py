"""Local MCP control for the NeoPixel Tree's encrypted ESPHome API."""

import asyncio
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any

import yaml
from aioesphomeapi import APIClient, APIConnectionError, LightInfo, LightState
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field

mcp = FastMCP(
    "NeoPixel Tree",
    instructions=(
        "Control the NeoPixel Tree. Use get_tree_state to read its current settings "
        "and available patterns. Use set_tree to change only the requested settings."
    ),
)


@asynccontextmanager
async def tree_connection() -> AsyncIterator[tuple[APIClient, LightInfo]]:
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
            entities, _ = await client.list_entities_services()
            lights = [entity for entity in entities if isinstance(entity, LightInfo)]
            if len(lights) != 1:
                raise RuntimeError("Expected exactly one light on the configured ESPHome tree.")
            yield client, lights[0]
    except (APIConnectionError, TimeoutError) as exc:
        raise RuntimeError(
            f"ESPHome request to {host} failed ({type(exc).__name__}). "
            "Check that the tree is online and that its address and API key match."
        ) from exc
    finally:
        await client.disconnect()


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False))
async def get_tree_state() -> dict[str, Any]:
    """Read power, brightness percentage, RGB color, active pattern, and available patterns."""
    async with tree_connection() as (client, light):
        state_received = asyncio.get_running_loop().create_future()

        def on_state(state):
            if isinstance(state, LightState) and state.key == light.key and not state_received.done():
                state_received.set_result(state)

        client.subscribe_states(on_state)
        state = await state_received
        rgb = tuple(
            round(channel * state.color_brightness * 255)
            for channel in (state.red, state.green, state.blue)
        )
        pattern = state.effect or "None"
        return {
            "power": "on" if state.state else "off",
            "brightness_percent": round(state.brightness * 100),
            "color": "#{:02X}{:02X}{:02X}".format(*rgb),
            "pattern": None if pattern.casefold() == "none" else pattern,
            "available_patterns": [effect for effect in light.effects if effect.lower() != "none"],
        }


@mcp.tool(annotations=ToolAnnotations(destructiveHint=False, idempotentHint=True, openWorldHint=False))
async def set_tree(
    power: Annotated[bool | None, Field(description="True to turn on, false to turn off.")] = None,
    brightness_percent: Annotated[int | None, Field(ge=1, le=100)] = None,
    color: Annotated[str | None, Field(pattern=r"^#[0-9a-fA-F]{6}$", description="Solid RGB color as #RRGGBB.")] = None,
    pattern: Annotated[str | None, Field(description="Firmware pattern name, or 'none' for solid color.")] = None,
) -> dict[str, bool]:
    """Change tree power, brightness (1–100), solid color, or a firmware pattern.

    Setting a color or pattern turns the tree on. Request power=false separately.
    Setting brightness alone preserves power. Setting a color clears the active pattern.
    Use get_tree_state to discover the available patterns.
    """
    if all(value is None for value in (power, brightness_percent, color, pattern)):
        raise ValueError("Provide power, brightness_percent, color, or pattern.")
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

    async with tree_connection() as (client, light):
        if pattern is not None:
            effects = {effect.casefold(): effect for effect in light.effects}
            effects["none"] = "None"
            if pattern.casefold() not in effects:
                raise ValueError(f"Unknown pattern {pattern!r}. Choose from {', '.join(effects.values())}.")
            changes["effect"] = effects[pattern.casefold()]
        client.light_command(light.key, **changes)
        # The native light command has no response. Wait for a subsequent API reply.
        await client.device_info()
    return {"command_sent": True}


if __name__ == "__main__":
    mcp.run()
