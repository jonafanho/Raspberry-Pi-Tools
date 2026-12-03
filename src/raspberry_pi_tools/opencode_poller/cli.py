"""Command-line entry point for the OpenCode poller."""

from __future__ import annotations

import argparse

from .display import ConsoleDisplay
from .poller import (
	DEFAULT_BASE_URL,
	DEFAULT_MESSAGE_LIMIT,
	DEFAULT_POLLING_INTERVAL,
	DEFAULT_REQUEST_TIMEOUT,
	OpenCodePoller,
)


def non_negative_integer(value: str) -> int:
	number = int(value)
	if number < 0:
		raise argparse.ArgumentTypeError("message limit must be zero or greater")
	return number


def main(arguments: list[str] | None = None) -> None:
	parser = argparse.ArgumentParser(description="Show the latest OpenCode session activity on a display.")
	parser.add_argument("--base-url", default=DEFAULT_BASE_URL, help="OpenCode server URL (default: %(default)s)")
	parser.add_argument("--interval", type=float, default=DEFAULT_POLLING_INTERVAL, help="Seconds between polls (default: %(default)s)")
	parser.add_argument("--timeout", type=float, default=DEFAULT_REQUEST_TIMEOUT, help="Request timeout in seconds (default: %(default)s)")
	parser.add_argument("--message-limit", type=non_negative_integer, default=DEFAULT_MESSAGE_LIMIT, help="Maximum messages to show (default: %(default)s)")
	parser.add_argument("--display", choices=("console", "st7305"), default="console", help="Output device (default: %(default)s)")
	parser.add_argument("--cs-pin", type=int, default=8, help="ST7305 chip-select BCM pin (default: %(default)s)")
	parser.add_argument("--dc-pin", type=int, default=25, help="ST7305 data/command BCM pin (default: %(default)s)")
	parser.add_argument("--reset-pin", type=int, default=27, help="ST7305 reset BCM pin (default: %(default)s)")
	parser.add_argument("--sclk-pin", type=int, default=11, help="ST7305 SPI clock BCM pin (default: %(default)s)")
	parser.add_argument("--mosi-pin", type=int, default=10, help="ST7305 SPI data BCM pin (default: %(default)s)")
	parser.add_argument("--spi-bus", type=int, default=0, help="SPI bus for hardware SPI (default: %(default)s)")
	parser.add_argument("--spi-device", type=int, default=0, help="SPI device for hardware SPI (default: %(default)s)")
	parser.add_argument("--spi-speed", type=int, default=10_000_000, help="SPI clock in Hz (default: %(default)s)")
	parser.add_argument("--bit-bang", action="store_true", help="Use bit-banged SPI instead of spidev")
	parser.add_argument("--landscape", action="store_true", help="Render the 300x400 panel in landscape")
	parsed_arguments = parser.parse_args(arguments)

	if parsed_arguments.display == "st7305":
		# Imported lazily so the console display still works on machines without GPIO support.
		from .display.st7305 import ST7305Display

		display = ST7305Display(
			cs_pin=parsed_arguments.cs_pin,
			dc_pin=parsed_arguments.dc_pin,
			reset_pin=parsed_arguments.reset_pin,
			sclk_pin=parsed_arguments.sclk_pin,
			mosi_pin=parsed_arguments.mosi_pin,
			width=400 if parsed_arguments.landscape else 300,
			height=300 if parsed_arguments.landscape else 400,
			portrait=not parsed_arguments.landscape,
			spi_bus=None if parsed_arguments.bit_bang else parsed_arguments.spi_bus,
			spi_device=parsed_arguments.spi_device,
			spi_speed_hz=parsed_arguments.spi_speed,
		)
	else:
		display = ConsoleDisplay()

	OpenCodePoller(parsed_arguments.base_url, parsed_arguments.interval, parsed_arguments.timeout, display=display, message_limit=parsed_arguments.message_limit).run()


if __name__ == "__main__":
	main()
