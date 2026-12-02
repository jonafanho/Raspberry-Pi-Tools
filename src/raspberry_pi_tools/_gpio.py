"""Lazy loader for Raspberry Pi GPIO support."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Any

LOGGER = logging.getLogger(__name__)


class SimulatedGPIO:
	"""Stand-in for RPi.GPIO so the tools can run on a PC.

	The methods intentionally do nothing; state changes are still visible in the
	service logs.
	"""

	BCM = "BCM"
	OUT = "OUT"

	def setwarnings(self, enabled: bool) -> None:
		pass

	def setmode(self, mode: str) -> None:
		pass

	def setup(self, pin: int, mode: str) -> None:
		pass

	def output(self, pin: int, value: bool) -> None:
		pass

	def cleanup(self, pins: Sequence[int] | None = None) -> None:
		pass


def load_gpio() -> Any:
	"""Return ``RPi.GPIO``, or a no-op simulator when it is unavailable."""
	try:
		import RPi.GPIO as gpio
	except (ImportError, RuntimeError) as e:
		LOGGER.warning("RPi.GPIO is unavailable (%s); using simulated GPIO. Hardware calls will be ignored.", e)
		return SimulatedGPIO()

	return gpio
