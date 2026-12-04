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
		raise argparse.ArgumentTypeError("value must be zero or greater")
	return number


def positive_float(value: str) -> float:
	number = float(value)
	if number <= 0:
		raise argparse.ArgumentTypeError("value must be greater than zero")
	return number


def main(arguments: list[str] | None = None) -> None:
	parser = argparse.ArgumentParser(description="Show the latest OpenCode session activity on a display.")
	parser.add_argument("--base-url", default=DEFAULT_BASE_URL, help="OpenCode server URL (default: %(default)s)")
	parser.add_argument("--interval", type=positive_float, default=DEFAULT_POLLING_INTERVAL, help="Seconds between polls (default: %(default)s)")
	parser.add_argument("--timeout", type=positive_float, default=DEFAULT_REQUEST_TIMEOUT, help="Request timeout in seconds (default: %(default)s)")
	parser.add_argument("--message-limit", type=non_negative_integer, default=DEFAULT_MESSAGE_LIMIT, help="Maximum update and reasoning messages to show (default: %(default)s)")
	parser.add_argument("--skip", type=non_negative_integer, default=0, help="Skip the first N events when reading messages (default: %(default)s)")
	parser.add_argument("--display", choices=("console", "st7305"), default="console", help="Output device (default: %(default)s)")
	parsed_arguments = parser.parse_args(arguments)

	if parsed_arguments.display == "st7305":
		# Imported lazily so the console display still works on machines without GPIO support.
		from .display.st7305 import ST7305Display

		display = ST7305Display()
	else:
		display = ConsoleDisplay()

	OpenCodePoller(parsed_arguments.base_url, parsed_arguments.interval, parsed_arguments.timeout, display=display, message_limit=parsed_arguments.message_limit, skip=parsed_arguments.skip).run()


if __name__ == "__main__":
	main()
