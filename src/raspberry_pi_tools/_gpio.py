"""Lazy loader for Raspberry Pi GPIO support."""

from __future__ import annotations

from typing import Any


def load_gpio() -> Any:
	"""Import and return ``RPi.GPIO`` with a helpful error when it is missing."""
	try:
		import RPi.GPIO as gpio
	except ImportError as e:
		raise RuntimeError(
			"RPi.GPIO is required for hardware access on a Raspberry Pi. "
			"Install it with: pip install 'raspberry-pi-tools[pi]'"
		) from e

	return gpio
