# TriCaster MCP Server

An MCP (Model Context Protocol) server that lets Claude control a Vizrt TriCaster via its HTTP API. Once installed, you can talk to Claude in plain English to control your TriCaster — switch sources, trigger transitions, manage recording and streaming, control audio, run macros, and more.

Tested against: **TriCaster Mini S, v8-5, 1080p29.97** and **TriCaster Mini X, v8-5, 1080p29.97**

---

<img width="2368" height="2002" alt="image" src="https://github.com/user-attachments/assets/130f0e83-d10e-4f47-ac68-f4ac27c36b23" />

---

## What you need before starting

- **Claude Desktop** installed on your computer (download from [claude.ai/download](https://claude.ai/download))
- **A Vizrt TriCaster** connected to the same network as your computer, with its HTTP API accessible on port 80
- **Python 3.11 or newer** (see instructions below if you don't have it)
- **uv** — a fast Python package manager (see instructions below)
- **Git** — for downloading the project (see instructions below)

---

## Step 1 — Install the required tools

### Install Python

Python is the programming language this server is written in. You need version 3.11 or newer.

**macOS:**
1. Open **Terminal** (press `Cmd+Space`, type `Terminal`, press Enter)
2. Run: `python3 --version`
3. If it says `Python 3.11` or higher, you're good. If not, download the latest Python installer from [python.org/downloads](https://www.python.org/downloads/) and run it.

**Windows:**
1. Open **Command Prompt** (press `Win+R`, type `cmd`, press Enter)
2. Run: `python --version`
3. If it says `Python 3.11` or higher, you're good. If not, download the latest Python installer from [python.org/downloads](https://www.python.org/downloads/). **During installation, check the box that says "Add Python to PATH"** before clicking Install.

---

### Install uv

`uv` is a tool that automatically manages Python dependencies for you. It means you don't need to manually install any libraries — just run the server and `uv` handles everything.

**macOS:**

Open Terminal and run:
```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```
After it finishes, close and reopen Terminal so the change takes effect. Verify it worked by running:
```bash
uv --version
```
You should see a version number like `uv 0.5.x`.

**Windows:**

Open Command Prompt and run:
```
winget install astral-sh.uv
```
Or if you prefer, download the installer from [github.com/astral-sh/uv/releases](https://github.com/astral-sh/uv/releases) — grab the `.msi` file and run it.

After installing, close and reopen Command Prompt. Verify by running:
```
uv --version
```

---

### Install Git

Git is used to download (clone) this project to your computer.

**macOS:**

Git usually comes pre-installed. Open Terminal and run:
```bash
git --version
```
If it's not installed, macOS will prompt you to install it automatically. Follow the on-screen instructions.

**Windows:**

Download Git from [git-scm.com/download/win](https://git-scm.com/download/win) and run the installer. Leave all options at their defaults.

After installing, close and reopen Command Prompt. Verify by running:
```
git --version
```

---

## Step 2 — Download the TriCaster MCP Server

Open Terminal (macOS) or Command Prompt (Windows) and navigate to the folder where you want to store the project. For example, to put it in your Documents folder:

**macOS:**
```bash
cd ~/Documents
git clone https://github.com/mkammes/TriCaster_MCP.git
```

**Windows:**
```
cd %USERPROFILE%\Documents
git clone https://github.com/mkammes/TriCaster_MCP.git
```

This creates a folder called `TriCaster_MCP` containing all the server files. You do **not** need to run any install commands inside it — `uv` will handle everything automatically the first time the server starts.

---

## Step 3 — Tell the server which TriCaster to use

A TriCaster can't announce its own address, so the server needs to be told once. There is **no built-in default address** — it will never guess. Pick whichever option suits you:

### Option A — Let Claude find it (no configuration)

Skip this step. After setup (Steps 4–6), ask Claude to *"find the TriCasters on my network"* (the `find_tricasters` tool), then *"use the Mini S"* (the `use_tricaster` tool). The units it finds, and the one you choose, are remembered across restarts in `~/.tricaster_mcp.json`. This also works well when you have more than one TriCaster: say *"switch to the TC2"* any time.

### Option B — One TriCaster, set in the config

Add an `"env"` section to the tricaster entry in `claude_desktop_config.json` (see Step 5):

```json
"tricaster": {
  "command": "/path/to/uv",
  "args": [ "run", "--project", "/path/to/TriCaster_MCP", "python", "/path/to/TriCaster_MCP/server.py" ],
  "env": {
    "TRICASTER_HOST": "192.168.1.94"
  }
}
```

`TRICASTER_PORT` is also supported if your TriCaster isn't on port 80. You can find a TriCaster's IP address in its network settings, or by checking your router's connected devices list.

### Option C — Several named TriCasters

```json
"env": {
  "TRICASTER_UNITS": "mini=192.168.1.94,tc2=192.168.1.95",
  "TRICASTER_DEFAULT": "mini"
}
```

Switch between them with `use_tricaster`. If you list several units and don't set `TRICASTER_DEFAULT`, the server refuses to send anything until you pick one for the first time — control commands change what is on air, so it won't choose for you. After that, your choice is remembered (see below), and **every reply ends with a `[TriCaster: name @ address]` line** so you can always see which unit a command went to.

How the sources combine: if the environment names exactly one unit (`TRICASTER_HOST`, or a one-entry `TRICASTER_UNITS`), that unit is used. With several named units, a remembered selection is honoured, and `TRICASTER_DEFAULT` overrides it. A `TRICASTER_DEFAULT` that names no known unit is reported as an error instead of being silently ignored. Each unit's machine name is recorded the first time it is used; if that address later answers as a *different* machine (for example after a DHCP change), commands are refused until you re-select it with `use_tricaster`.

---

## Step 4 — Find the paths you need for configuration

Before editing the Claude Desktop config file, you need to know two things:
- Where `uv` is installed
- The full path to the `TriCaster_MCP` folder

### Find the uv path

**macOS** — run this in Terminal:
```bash
which uv
```
Example output: `/Users/yourname/.local/bin/uv`

**Windows** — run this in Command Prompt:
```
where uv
```
Example output: `C:\Users\yourname\.local\bin\uv.exe`

Write this path down — you'll need it in the next step.

### Find the TriCaster_MCP folder path

**macOS** — if you cloned into Documents:
```
/Users/yourname/Documents/TriCaster_MCP
```
To find your exact username, run `echo $HOME` in Terminal.

**Windows** — if you cloned into Documents:
```
C:\Users\yourname\Documents\TriCaster_MCP
```
To find your exact username, run `echo %USERPROFILE%` in Command Prompt.

---

## Step 5 — Configure Claude Desktop

Claude Desktop uses a configuration file to know which MCP servers to load. You need to add an entry for the TriCaster server.

### Locate the config file

**macOS:**

The file is at:
```
/Users/yourname/Library/Application Support/Claude/claude_desktop_config.json
```
The `Library` folder is hidden by default. The easiest way to open it:
1. Open **Finder**
2. From the menu bar, click **Go → Go to Folder...**
3. Paste in: `~/Library/Application Support/Claude/`
4. Press Enter
5. Open `claude_desktop_config.json` with TextEdit

**Windows:**

The file is at:
```
C:\Users\yourname\AppData\Roaming\Claude\claude_desktop_config.json
```
The `AppData` folder is hidden by default. The easiest way:
1. Press `Win+R`, type `%APPDATA%\Claude\` and press Enter
2. Open `claude_desktop_config.json` with Notepad

---

### Edit the config file

The file contains JSON. It may already have some content, or it may be empty. You need to add a `"tricaster"` entry inside the `"mcpServers"` section.

**If the file is empty or looks like `{}`**, replace the entire contents with:

```json
{
  "mcpServers": {
    "tricaster": {
      "command": "/path/to/uv",
      "args": [
        "run",
        "--project",
        "/path/to/TriCaster_MCP",
        "python",
        "/path/to/TriCaster_MCP/server.py"
      ]
    }
  }
}
```

**If the file already has other MCP servers**, find the `"mcpServers": {` line and add the tricaster entry alongside the others:

```json
{
  "mcpServers": {
    "some-other-server": {
      ...
    },
    "tricaster": {
      "command": "/path/to/uv",
      "args": [
        "run",
        "--project",
        "/path/to/TriCaster_MCP",
        "python",
        "/path/to/TriCaster_MCP/server.py"
      ]
    }
  }
}
```

**Replace the placeholder paths with your real paths from Step 4.**

---

### macOS example (filled in)

```json
{
  "mcpServers": {
    "tricaster": {
      "command": "/Users/yourname/.local/bin/uv",
      "args": [
        "run",
        "--project",
        "/Users/yourname/Documents/TriCaster_MCP",
        "python",
        "/Users/yourname/Documents/TriCaster_MCP/server.py"
      ]
    }
  }
}
```

---

### Windows example (filled in)

On Windows, use forward slashes (`/`) in the JSON file even though Windows normally uses backslashes:

```json
{
  "mcpServers": {
    "tricaster": {
      "command": "C:/Users/yourname/.local/bin/uv.exe",
      "args": [
        "run",
        "--project",
        "C:/Users/yourname/Documents/TriCaster_MCP",
        "python",
        "C:/Users/yourname/Documents/TriCaster_MCP/server.py"
      ]
    }
  }
}
```

---

### Save and restart Claude Desktop

1. Save the config file
2. Fully quit Claude Desktop (on macOS: right-click the dock icon → Quit; on Windows: right-click the system tray icon → Quit)
3. Reopen Claude Desktop

To verify the server loaded correctly, look for a small hammer icon (🔨) or tools indicator in the Claude Desktop interface. You can also type `"what TriCaster tools do you have?"` and Claude should list the available tools.

---

## Step 6 — Test it

With your TriCaster powered on and connected to the network, try asking Claude:

- *"What is the TriCaster's system info?"*
- *"What's currently on program?"*
- *"Switch program to input 2"*
- *"Start recording"*

If Claude responds with real data from your TriCaster, everything is working.

---

## Troubleshooting

**Claude says it doesn't have TriCaster tools:**
- Make sure you fully quit and restarted Claude Desktop (not just closed the window)
- Double-check the paths in `claude_desktop_config.json` — a typo in any path will silently prevent the server from loading
- Make sure the JSON is valid (no missing commas or mismatched brackets) — you can paste it into [jsonlint.com](https://jsonlint.com) to check

**Claude says "connection error" or "could not reach TriCaster":**
- Ask Claude to run `use_tricaster` (lists the known units and which is selected) or `find_tricasters` (scans your network). Check the address with `get_capabilities`
- Make sure your computer and TriCaster are on the same network
- Try opening `http://YOUR_TRICASTER_IP/` in a web browser — you should see the TriCaster LivePanel interface if the API is accessible

**uv command not found:**
- Close and reopen your Terminal/Command Prompt after installing uv
- On macOS, make sure you ran the install script in a terminal session that was restarted

---

## Available tools

Once installed, Claude has access to the following tools for controlling your TriCaster:

| Tool | Description |
|---|---|
| **System** | |
| `get_system_info` | TriCaster model, version, session name, resolution, and frame rate |
| `get_tally` | Shows which sources are currently on Program and Preview |
| `list_sources` | List all available source names with their friendly labels (e.g. `input1 (INPUT 1)`) |
| `get_capabilities` | Identify the unit: model, software version/build, session, and how many inputs, DDRs, GFX and DSK layers it has |
| `find_tricasters` | Scan the local network (or a given subnet) for TriCasters and list name, address, model, version and session |
| `use_tricaster` | Choose which TriCaster the other tools control, by name or address; with no argument lists the known units |
| `list_shortcuts` | Search the shortcuts this unit's software defines (read live, so it reflects the installed version), with value types, arguments and descriptions |
| **Switcher** | |
| `get_switcher_state` | Program source, Preview source, active effect, T-bar position, input labels, and overlay sources. With `me`: that M/E's rows, mode, AI/R status and KEYs |
| `switch_program` | Cut directly to a new Program source (goes to air immediately) |
| `switch_preview` | Arm a new source on Preview without going to air |
| `auto_transition` | Perform an Auto transition, taking Preview to Program using the current effect |
| `cut_transition` | Perform an instant Cut, swapping Program and Preview |
| `set_transition_effect` | Change the active transition effect — `"fade"`/`"dissolve"`, `"cut"`, or the name of a file-based effect from the unit's effect bin (e.g. `"Flash"`) |
| `list_transition_effects` | List the effects in the unit's effect bin |
| `fade_to_black` | Fade the program output to black; call again to fade back up |
| `take_to_black` | Instantly cut the program output to black |
| **DSK** | |
| `dsk_on` / `dsk_off` / `dsk_auto` | Bring a DSK layer on air, take it off (checks its current state first), or auto-transition it. With `me`, the KEYs of that M/E |
| **M/Es and Vizion AI/R** | |
| `set_me_row` | Set the source on row A, B, C or D of an M/E (C is the AI/R tracking camera) |
| `ai_calibration` | Start, stop or reset Vizion AI/R camera training on an M/E (reset needs `confirm`) |
| **Flowics graphics (software 8-6)** | |
| `flowics_set_scene` / `flowics_set_text` | Put a Flowics scene on air, or set a text control on an overlay (name or id) |
| `flowics_overlay` / `flowics_take_all_out` | Transition one overlay, or take every overlay out, on a Flowics graphics buffer |
| **Layer positioning (software 8-6)** | |
| `set_layer_z` | Set or nudge a layer's Z position (e.g. target `main_dsk1`, `v1_dsk2`, `main_a`) |
| `apply_layer_to_comp` | Turn apply-to-comp on/off for a layer's crop, position, rotation, tbar or zoom |
| **Audio** | |
| `get_audio_state` | Mute status and volume level for every audio channel (master, inputs, DDRs, aux, phones) |
| `set_audio_mute` | Mute or unmute an audio channel |
| `set_audio_volume` | Set the volume/gain of an audio channel (0 = unity gain) |
| **DDR (media players)** | |
| `get_ddr_status` | Playback state, elapsed/remaining time, duration, playlist position, and frame rate for a DDR |
| `ddr_play` / `ddr_stop` | Start or stop playback on a DDR media player (the unit's own DDR count is checked) |
| `ddr_set_loop` | Enable or disable loop mode on a DDR |
| `ddr_set_autoplay` | Enable or disable autoplay mode on a DDR |
| **Recording & Streaming** | |
| `start_record` / `stop_record` | Start or stop recording (starts every enabled recorder row; the TriCaster has a single record control, so only `recorder` 1 is accepted) |
| `get_record_state` | Check whether recording is currently active |
| `start_stream` / `stop_stream` | Start or stop streaming |
| `get_stream_state` | Check whether streaming is currently active |
| **Media & Macros** | |
| `browse_media` | List all media files on the TriCaster, grouped by folder |
| `list_macros` | List all macros available on the TriCaster by name and ID |
| `run_macro` | Execute a macro by name |
| **Advanced** | |
| `get_dictionary` | Read any TriCaster state dictionary by key (returns raw XML) |
| `get_datalink` | Get all current DataLink key/value pairs (live data fields like scores, lower-thirds) |
| `set_datalink` | Set a DataLink key to a value (e.g. update a score or lower-third text) |
| `send_shortcut` | Send any shortcut. The name is checked against the unit's own list first (with "did you mean" hints); `params` carries extra named arguments. Programs-launching shortcuts (`launch_exe` and similar) are always refused; undocumented, internal, deprecated or delete/remove shortcuts need `force=true`. This is a safety net against mistakes, not a security boundary |

### Audio channel names

Use these names with `set_audio_mute` and `set_audio_volume`:

`master`, `input1`–`input8`, `ddr1`, `ddr2`, `aux1`, `aux2`, `aux3`, `phones`

> Use `get_audio_state` to see which channels your TriCaster model actually exposes — the exact list varies by model.

### Common source names

Use `list_sources` to see all sources your TriCaster actually exposes. Typical names:

`input1` through `input8` — physical video inputs
`ddr1`, `ddr2` — DDR media players
`gfx1`, `gfx2` — graphics channels
`bfr1` through `bfr15` — buffers
`black` — black/no source

---

## M/Es and Vizion AI/R

Most switcher tools take an optional `me` number (1 = M/E 1, which is V1). Leave it out and they control the main switcher exactly as before. `me` works on `switch_program`, `switch_preview` (the M/E's A and B rows), `auto_transition`, `cut_transition`, `set_transition_effect`, `list_transition_effects`, `dsk_on`/`dsk_off`/`dsk_auto` (the M/E's KEYs) and `get_switcher_state`. `fade_to_black` and `take_to_black` are Main-only. How many M/Es there are comes from the unit (Mini S: 4, Vizion and TC2: 8), and a number past that is rejected before anything is sent.

- Responses say when the M/E you changed is currently on Main program, so the change is live. Row changes are read back and a mismatch is reported (rows can be linked in the TriCaster, and it accepts any source name).
- An M/E whose background is a LiveSet is in **Effect mode**. It has no A to B transition, so `auto_transition`, `cut_transition` and `set_transition_effect` refuse it. `set_transition_effect` also refuses the LiveSet slots in an M/E's effect list; this server does not load LiveSets or change an M/E's mode.
- Fade is selected with preset index 0 and cut by stepping back one from there (verified on a Mini S and a Vizion). On a Vizion the shortcut `select_fade` does nothing while a file effect is selected, which is why it is not used.
- **Vizion AI/R:** `ai_calibration` works only on an M/E that has the AI/R effect loaded, and reads the calibration state back. `reset` throws the training away and needs `confirm=true`; `start`/`reset` on an M/E that is on Main program also need it. **Not available through the TriCaster's API:** Talent in Front, Remove Background, and setting insert opacity with the T-bar. Do those in the TriCaster's own UI. Whether an AI/R subscription is active cannot be read.
- AI/R is one camera on the **C row** plus inserts on **A/B**, not a talent/foreground/background trio. Verified live on a Vizion: training, a DDR insert on A, and the insert tracking the camera's pan and zoom. Not yet verified: Talent in Front and Remove Background on a real person. Things that catch people out: train while moving the *same* camera that is on C; Remove Background erases everything that is not a person, so an empty studio goes black; Remove Background only targets inputs (not DDRs or buffers); and the T-bar beside the A/B/C strips (not the PGM/PREV one) controls whether an insert shows. Step-by-step recipe and gotchas: [docs/ai-r-walkthrough.md](docs/ai-r-walkthrough.md).
- `set_layer_z` and `apply_layer_to_comp` already take any layer prefix, so the A/B inserts of an AI/R M/E can be positioned with targets like `v2_a`.

## Technical notes

- Uses the TriCaster HTTP API v1 (`/v1/shortcut`, `/v1/dictionary`, `/v1/trigger`, `/v1/datalink`)
- Communicates over HTTP/1.0 using Python's stdlib `http.client` with `Connection: close`
- No third-party HTTP library required — the only external dependency is `mcp`
- The server runs as a local subprocess launched by Claude Desktop over stdio — no ports are opened on your computer
- The TriCaster to control comes from `TRICASTER_UNITS` / `TRICASTER_HOST` / `TRICASTER_PORT`, or from `find_tricasters` / `use_tricaster` (remembered in `~/.tricaster_mcp.json`, overridable with `TRICASTER_STATE_FILE`). There is no hardcoded address. `find_tricasters` only probes `GET /v1/version` on port 80, only on private networks, and refuses ranges larger than a /22 (the automatic scan skips networks that don't fit and says which). `use_tricaster` only accepts private/LAN addresses. Names shown to Claude from a unit are length-limited and stripped of control characters
- On first use the server asks the TriCaster what it is (`/v1/version`, the `switcher` dictionary and `shortcuts_config`) and caches the answer for 5 minutes, so one server works across models and software versions. Shortcuts sent by the typed tools are checked against that list before they are sent, which catches typos and commands the unit's software doesn't have; it does not make an arbitrary shortcut safe, and the check is skipped if the unit can't be queried. `run_macro`, `set_datalink` and the read tools are not validated this way. `shortcuts_config` is the software's catalog, not a list of installed hardware, so input/DDR/DSK counts come from the `switcher` dictionary.
- Offline tests (no TriCaster needed): `python -m unittest discover -s tests`
