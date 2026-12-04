# Raspberry Pi Tools

A small collection of Python automation tools.

## Tools

| Command               | Description                                                                                                                                        |
|-----------------------|----------------------------------------------------------------------------------------------------------------------------------------------------|
| `deepseek-peak-hours` | Drives a GPIO pin high while DeepSeek peak hours are active in Hong Kong (weekdays 09:00–12:00 and 14:00–18:00, excluding public holidays).        |
| `opencode-poller`     | Polls a local OpenCode server and publishes the latest assistant updates, reasoning messages, and tool counts to a `Display` (console by default). |

## Requirements

- Python 3.10 or newer.
- Raspberry Pi OS for `deepseek-peak-hours` to drive real hardware (`RPi.GPIO`
  plus physical GPIO access). Everywhere else the tool runs with a simulated
  GPIO that ignores hardware calls.
- A running OpenCode server for `opencode-poller`.
- Pillow for the ST7305 display (installed by the `pi` extra).

## Setup

```bash
git clone https://github.com/jonafanho/Raspberry-Pi-Tools.git
cd Raspberry-Pi-Tools

python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate

# On a Raspberry Pi:
python -m pip install -e ".[pi,dev]"

# On any other machine (uses simulated GPIO):
python -m pip install -e ".[dev]"
```

## `deepseek-peak-hours`

The tool sets BCM GPIO 4 (physical pin 7) as an output. Connect an LED (with a
current-limiting resistor) or a relay input between that pin and ground.

```bash
deepseek-peak-hours
# or
python -m raspberry_pi_tools.deepseek_peak_hours
```

The pin is high during peak hours and low otherwise. Holiday data comes from
`https://holiday.ailcc.com`, is cached per year, and failed requests are retried
at most every 10 minutes. Change `GPIO_PIN`, `TIMEZONE`, or `PEAK_WINDOWS` in
`src/raspberry_pi_tools/deepseek_peak_hours/service.py` if needed.

Without `RPi.GPIO` (for example on a PC), the tool logs a warning at startup and
uses a simulated GPIO: pin writes are ignored, but the polling, holiday lookup,
and logging still run so you can debug the logic.

Example systemd unit (`/etc/systemd/system/deepseek-peak-hours.service`):

```ini
[Unit]
Description = DeepSeek peak hours GPIO indicator
After = network-online.target
Wants = network-online.target

[Service]
Type = simple
User = pi
WorkingDirectory = /home/pi/Raspberry-Pi-Tools
ExecStart = /home/pi/Raspberry-Pi-Tools/.venv/bin/deepseek-peak-hours
Restart = on-failure

[Install]
WantedBy = multi-user.target
```

## `opencode-poller`

```bash
opencode-poller --base-url http://localhost:4096 --interval 1 --message-limit 3
# or
python -m raspberry_pi_tools.opencode_poller
```

Add `--skip N` to ignore the first `N` events when reading messages. This is
useful for previewing a running display, for example by skipping a leading
`idle` event so the title, timer, reasoning, and counts appear.

Authentication is read from environment variables:

```bash
export OPENCODE_USERNAME=opencode
export OPENCODE_PASSWORD=your-password
```

`PASSWORD` is still accepted as a fallback for `OPENCODE_PASSWORD`. If no
password is set, requests are sent without authentication. The poller shows the
first session returned by the server. It keeps walking message pages until it
reaches the next `user` event, collecting up to `--message-limit` update messages (three by default) and then continuing only far enough to find that boundary.
If the first event is already a `user` event there is no activity to show.
Reasoning messages and tool counts only cover messages newer than the most
recent update message, and are cleared when the first event is `idle`. The
timestamp of the most recent `user` event is also kept for the elapsed timer.

## Displays

`OpenCodePoller` depends only on the `Display` abstraction in
`opencode_poller/display/base.py`. It calls `update(state)` when the polled
state changes and `close()` on shutdown. `ConsoleDisplay` is the default.

`ST7305Display` drives a 400x300 black/white reflective TFT in landscape
orientation using the ST7305 controller. Wire it for 4-wire SPI:

| Panel | Raspberry Pi (BCM) | Physical pin  |
|-------|--------------------|---------------|
| VCC   | 3.3V               | 1 or 17       |
| GND   | GND                | 6, 9, 14, ... |
| DIN   | GPIO10 (MOSI)      | 19            |
| CLK   | GPIO11 (SCLK)      | 23            |
| CS    | GPIO8 (CE0)        | 24            |
| DC    | GPIO25             | 22            |
| RST   | GPIO27             | 13            |

Enable the SPI bus before running the poller. On Raspberry Pi OS:

```bash
sudo raspi-config nonint do_spi 0   # 0 enables SPI
sudo usermod -aG spi "$USER"        # allow access to /dev/spidev*
sudo reboot
ls -l /dev/spidev*                  # must list /dev/spidev0.0
```

Alternatively add `dtparam=spi=on` to `/boot/firmware/config.txt` and reboot.
The driver requires hardware SPI through `spidev`; if `/dev/spidev0.0` is
missing it raises an error with the commands above instead of silently
bit-banging. The wiring above is the default, so the panel is selected with:

```bash
opencode-poller --display st7305
```

If you rewire the panel, adjust the pin defaults in `ST7305Display` (or pass
`cs_pin`, `dc_pin`, `reset_pin`, `spi_bus`, `spi_device`, and `spi_speed_hz`
when constructing it directly). The SPI clock and data pins are fixed by the
Raspberry Pi hardware SPI bus.

The display defaults to landscape (`width=400, height=300, portrait=False`).
For a portrait panel, construct it with `width=300, height=400, portrait=True`.

Or construct it directly:

```python
from raspberry_pi_tools.opencode_poller import OpenCodePoller
from raspberry_pi_tools.opencode_poller.display.st7305 import ST7305Display

display = ST7305Display(cs_pin=8, dc_pin=25, reset_pin=27)
OpenCodePoller(display=display).run()
```

The driver renders text with Pillow using the bundled Inter and JetBrains Mono
fonts (`display/font`, SIL Open Font License 1.1; see `OFL.txt` and
`OFL-JetBrainsMono.txt`). Markdown in update and
reasoning messages is rendered as formatted text through `markdown-it-py`:
headings use the body size in semibold, bold/italic/inline code use their own
fonts, fenced code blocks use JetBrains Mono, quotes get a left bar, lists get
bullets or numbers, and GFM tables are laid out in columns. Tables with too many
columns for a readable grid fall back to compact rows with a header line. Links
are underlined and images become `[image: alt]` placeholders; remote content is
never fetched. The console display still prints the raw Markdown text. The
`pi` extra installs `markdown-it-py` along with Pillow and the SPI/GPIO
libraries.

The title and tool counts are each limited to one line; the counts sit at the
bottom of the panel. The remaining space is divided between the newest update
message and the newest reasoning message in proportion to how much text each
wraps to. Text that does not fit is shortened with an ellipsis, including the
title, update and reasoning messages that overflow their area, and the tool
counts. While a session is running, the title separator line shows a small white
marquee that moves each display frame. When a session is not running and the
update message overflows, the update area pages through its content every 5
seconds (by rendered line, no animation) and the top-right shows the current
page as `(n/total)` in the same place as the running timer. Overflowed title
and message text is ellipsized, including paged update content. Blank lines
only add two margins of space instead of a full line. The panel is cleared to
white and draws black text; the init sequence
enables display inversion (command `0x21`), so a set frame-memory bit is white.
While the session is running, the top-right corner shows the elapsed time since
the most recent `user` event as `0:ss`, `m:ss`, or `h:mm:ss`. The poller ticks
the display every 50 ms so animations keep moving even when the server state has
not changed, and HTTP polling runs on a background thread so requests do not
block display updates. The polling interval is counted after each poll request
completes.

`DisplayState` carries `title`, `update_messages`, `reasoning_messages`,
`tool_counts`, `running`, and `last_user_timestamp`. Both message lists are
empty when there is nothing to show and otherwise hold at most
`message_limit` newest entries. Reasoning messages and tool counts only cover
messages newer than the most recent update message, so different display
classes can format the same data differently. `running` is true when the first
event is not an `idle` event; the console appends `*` to the title while
running. The console display prints every stored update and reasoning message
without trimming.

## Running both tools

The two commands are independent processes and share no runtime state, so they
can run at the same time in separate terminals or as separate systemd services.
The example unit above covers `deepseek-peak-hours`; create a second unit with
`ExecStart=.../.venv/bin/opencode-poller` for the poller.

## Docker

The image contains both commands. `docker-compose.yml` runs them as two
independent services from the same image, so one can restart without stopping
the other.

The compose file is intended for a Raspberry Pi. Enable SPI first:

```bash
sudo raspi-config nonint do_spi 0
sudo reboot
ls -l /dev/spidev0.0
```

Create the environment file and set the OpenCode password:

```bash
cp .env.example .env
nano .env
```

Then start both services:

```bash
docker compose pull
docker compose up -d
docker compose logs -f
```

The poller uses host networking so it can reach an OpenCode server bound to
`127.0.0.1:4096` on the Pi. Both services run with `privileged: true` so they
can access the GPIO and SPI devices. If the indicator pin never changes, check
`docker compose logs deepseek-peak-hours` for a simulated-GPIO warning.

The image is built for 64-bit Raspberry Pi OS (`linux/arm64`) and published by
`.github/workflows/build.yml` on pushes to `master`. For 32-bit Raspberry Pi
OS, change `linux/arm64` to `linux/arm/v7` in that workflow. GHCR packages are
private by default: either make the package public, or authenticate on the Pi
with a token that has `read:packages`:

```bash
echo "$CR_PAT" | docker login ghcr.io -u YOUR_GITHUB_USER --password-stdin
```

To build the image locally on the Pi instead:

```bash
docker build -t ghcr.io/jonafanho/raspberry-pi-tools:latest .
docker compose up -d
```

Update later with:

```bash
docker compose pull
docker compose up -d
```

## Development

```bash
pytest
ruff check .
ruff format .
```

Project layout:

```text
.
├── .env.example
├── Dockerfile
├── docker-compose.yml
├── pyproject.toml
├── src/
│   └── raspberry_pi_tools/
│       ├── __init__.py
│       ├── _gpio.py
│       ├── py.typed
│       ├── deepseek_peak_hours/
│       │   ├── __init__.py
│       │   ├── __main__.py
│       │   ├── cli.py
│       │   └── service.py
│       └── opencode_poller/
│           ├── __init__.py
│           ├── __main__.py
│           ├── cli.py
│           ├── poller.py
│           └── display/
│               ├── __init__.py
│               ├── base.py
│               ├── console.py
│               ├── markdown.py
│               ├── st7305.py
│               └── font/          # bundled Inter and JetBrains Mono fonts
└── tests/
    ├── test_deepseek_peak_hours.py
    ├── test_display.py
    ├── test_gpio.py
    ├── test_markdown.py
    └── test_opencode_poller.py
```

## License

MIT
