# Raspberry Pi Tools

A small collection of Python automation tools.

## Tools

| Command               | Description                                                                                                                                 |
|-----------------------|---------------------------------------------------------------------------------------------------------------------------------------------|
| `deepseek-peak-hours` | Drives a GPIO pin high while DeepSeek peak hours are active in Hong Kong (weekdays 09:00–12:00 and 14:00–18:00, excluding public holidays). |
| `opencode-poller`     | Polls a local OpenCode server and publishes the latest assistant messages and tool counts to a `Display` (console by default).              |

## Requirements

- Python 3.10 or newer.
- Raspberry Pi OS for `deepseek-peak-hours` to drive real hardware (`RPi.GPIO`
  plus physical GPIO access). Everywhere else the tool runs with a simulated
  GPIO that ignores hardware calls.
- A running OpenCode server for `opencode-poller`.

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

Authentication is read from environment variables:

```bash
export OPENCODE_USERNAME=opencode
export OPENCODE_PASSWORD=your-password
```

`PASSWORD` is still accepted as a fallback for `OPENCODE_PASSWORD`. If no
password is set, requests are sent without authentication. The poller shows the
first session returned by the server. It walks the assistant message pages until
it has `--message-limit` messages (three by default) or reaches the end, with a
safety cap of 20 pages per poll.

## Displays

`OpenCodePoller` depends only on the `Display` abstraction in
`opencode_poller/display/base.py`. It calls `update(state)` when the polled
state changes and `close()` on shutdown. `ConsoleDisplay` is the default.

To add hardware, create a sibling module under `display/`, subclass `Display`,
and implement `update()`. Each implementation owns its own layout, positioning,
and font choices:

```python
from raspberry_pi_tools.opencode_poller import OpenCodePoller
from raspberry_pi_tools.opencode_poller.display.st7920 import ST7920Display

OpenCodePoller(display=ST7920Display(chip_select_pin=8, serial_input_data_pin=10, serial_clock_pin=11)).run()
```

`display/st7920.py` is a scaffold: the GPIO pins are configured, but the panel
initialisation and the actual text/font rendering are left as TODOs.
`DisplayState` carries `title`, `messages`, and `tool_counts`; `messages` is an
empty list when there is nothing to show and otherwise holds at most
`message_limit` newest messages, so different display classes can format the
same data differently.

## Running both tools

The two commands are independent processes and share no runtime state, so they
can run at the same time in separate terminals or as separate systemd services.
The example unit above covers `deepseek-peak-hours`; create a second unit with
`ExecStart=.../.venv/bin/opencode-poller` for the poller.

## Development

```bash
pytest
ruff check .
ruff format .
```

Project layout:

```text
.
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
│               └── st7920.py
└── tests/
    ├── test_deepseek_peak_hours.py
    ├── test_display.py
    ├── test_gpio.py
    └── test_opencode_poller.py
```

## License

MIT
