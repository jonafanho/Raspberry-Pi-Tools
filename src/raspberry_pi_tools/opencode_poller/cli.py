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
	parser = argparse.ArgumentParser(description="Show the latest OpenCode session activity in the console.")
	parser.add_argument("--base-url", default=DEFAULT_BASE_URL, help="OpenCode server URL (default: %(default)s)")
	parser.add_argument("--interval", type=float, default=DEFAULT_POLLING_INTERVAL, help="Seconds between polls (default: %(default)s)")
	parser.add_argument("--timeout", type=float, default=DEFAULT_REQUEST_TIMEOUT, help="Request timeout in seconds (default: %(default)s)")
	parser.add_argument("--message-limit", type=non_negative_integer, default=DEFAULT_MESSAGE_LIMIT, help="Maximum messages to show (default: %(default)s)")
	parsed_arguments = parser.parse_args(arguments)

	# Swap this for another Display implementation, e.g. ST7920Display(...).
	display = ConsoleDisplay()
	OpenCodePoller(parsed_arguments.base_url, parsed_arguments.interval, parsed_arguments.timeout, display=display, message_limit=parsed_arguments.message_limit).run()


if __name__ == "__main__":
	main()
