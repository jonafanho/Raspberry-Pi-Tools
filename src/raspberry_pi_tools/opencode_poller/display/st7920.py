"""Scaffold for an ST7920 128x64 display.

This is the place to put the panel-specific drawing code. Wire the panel in
serial mode (PSB tied low) and adjust the pins below to match your board.

``update`` deliberately does nothing yet: implement the ST7920 command sequence
and font/layout logic there. The poller calls ``update`` only when
:class:`DisplayState` changes.
"""

from __future__ import annotations

from .base import Display, DisplayState
from ..._gpio import load_gpio


class ST7920Display(Display):
	# noinspection bad-return
	def __init__(self, chip_select_pin: int = 8, serial_input_data_pin: int = 10, serial_clock_pin: int = 11, width: int = 128, height: int = 64) -> None:
		self.chip_select_pin = chip_select_pin
		self.serial_input_data_pin = serial_input_data_pin
		self.serial_clock_pin = serial_clock_pin
		self.width = width
		self.height = height

		self.gpio = load_gpio()
		self.gpio.setwarnings(False)
		self.gpio.setmode(self.gpio.BCM)
		for pin in (self.chip_select_pin, self.serial_input_data_pin, self.serial_clock_pin):
			self.gpio.setup(pin, self.gpio.OUT)

	# TODO: send the ST7920 reset/initialisation sequence here.

	def update(self, state: DisplayState) -> None:
		raise NotImplementedError(
			"ST7920 rendering is not implemented yet. Draw state.title, "
			"state.text, and state.tool_counts here using the panel command set."
		)

	def close(self) -> None:
		self.gpio.cleanup([self.chip_select_pin, self.serial_input_data_pin, self.serial_clock_pin])
