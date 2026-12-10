# ESPHome firmware

This folder contains an ESPHome rewrite of the tree firmware so it can pair directly with Home Assistant. The light entity exposes brightness, color, and a set of effects that mirror the original UDP commands (rainbow, rainbow cycle, theater chase) plus a few extra seasonal twinkles.

## Setup

1. Install the ESPHome add-on in Home Assistant or the [ESPHome CLI](https://esphome.io/guides/getting_started_command_line.html).
2. Copy `esphome/secrets.yaml.sample` to `esphome/secrets.yaml` and fill in your Wi-Fi credentials, static IP (or remove the `manual_ip` block in `tree.yaml` to use DHCP), and an encryption key for both the API and OTA. Generate the key with `openssl rand -base64 32`.
3. Adjust `substitutions` in `esphome/tree.yaml` if your pin or LED count differs (defaults: 106 LEDs on GPIO18).

## Flashing

- **First flash (USB):** `esphome run esphome/tree.yaml --device /dev/ttyUSB0`
- **OTA updates:** After the first flash, run `esphome run esphome/tree.yaml` to push updates over Wi-Fi.

If the tree is running firmware with password-based OTA, use USB for the first encrypted build or follow the [ESPHome OTA migration steps](https://esphome.io/components/ota/esphome/#enabling-encryption-on-an-existing-device).

The device will expose a fallback AP named `NeoPixel Tree Fallback` if it cannot join Wi-Fi; connect to it to supply credentials.

## Home Assistant controls

You will get a single light entity named `NeoPixel Tree`. Use the standard brightness and color controls, and pick routines from the effect list:
- Rainbow Flow
- Rainbow Cycle
- Theater Chase
- Candy Cane
- Firefly Sparkle
- Random Sparkle

Additional telemetry entities are provided for Wi-Fi RSSI, uptime, IP address, and firmware version, plus a restart button.

## Control the tree from Codex

The local MCP server connects directly to the tree's encrypted ESPHome API. Run it on a computer that can reach the tree on TCP port 6053. It reads `api_encryption_key` and `static_ip` from the existing `secrets.yaml` beside `tree_mcp.py`. If the tree uses DHCP, set `TREE_HOST` to its current address or remove `static_ip` from the local secrets file to use `neopixel-tree.local`.

From this directory, run the following with Python 3.11 or later and the Codex CLI installed.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-mcp.txt
codex mcp add neopixel-tree -- "$PWD/.venv/bin/python" "$PWD/tree_mcp.py"
```

For a different device address, add `--env TREE_HOST=neopixel-tree.local` after `neopixel-tree` and before `--`. Other local MCP clients can launch the same Python command using stdio.

Start a new local Codex session and try “What pattern is the tree running?”, “Make the tree purple at 40 percent,” or “Switch the tree to Candy Cane.” In the ChatGPT desktop app, open a Codex task on the same host and use **Dictate** in the composer to speak the same commands. [Codex MCP setup](https://learn.chatgpt.com/docs/extend/mcp) · [Voice dictation](https://learn.chatgpt.com/docs/prompting)

`get_tree_state` reads the current settings and lists the patterns reported by the firmware. `set_tree` accepts power, brightness from 1–100 percent, solid hex colors, and pattern names. Use `pattern: "none"` to stop a pattern, or set a solid color to stop it and change the color in one call. Use `get_tree_state` after a command if you need to verify the new settings.
