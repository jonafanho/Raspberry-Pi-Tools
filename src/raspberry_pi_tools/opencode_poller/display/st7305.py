"""ST7305 300x400 monochrome reflective TFT display.

The ST7305 is a 1-bit-per-pixel controller.  Its frame memory is arranged in
12-column x 2-row blocks (three bytes per address), which is why the pixel
packing below does not look like a normal linear framebuffer.  This driver
follows the panel layout used by the 300x400 ST7305/ST7306 modules::

    index = (y // 2) * (width // 4) + (x // 4)
    bit   = 7 - (((x % 4) * 2) + (y % 2))

The init sequence enables display inversion (command 0x21), so a set bit is
white and a clear bit is black.  The buffer starts white and text is drawn by
clearing bits.

Wiring (BCM pin numbers, 4-wire SPI)::

    VCC   -> 3.3V
    GND   -> GND
    DIN   -> GPIO10 (MOSI, physical pin 19)
    CLK   -> GPIO11 (SCLK, physical pin 23)
    CS    -> GPIO8  (CE0,  physical pin 24)
    DC    -> GPIO25 (physical pin 22)
    RST   -> GPIO27 (physical pin 13)
    TE    -> not connected

Hardware SPI through ``spidev`` is required.  If the SPI bus is unavailable the
driver raises an error instead of silently falling back to bit-banging.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Mapping
from typing import Any

from .base import Display, DisplayState
from ..._gpio import load_gpio

LOGGER = logging.getLogger(__name__)

BLACK = 0
WHITE = 1

MARGIN = 8
FONT_WIDTH = 5
FONT_HEIGHT = 7
FONT_ADVANCE = FONT_WIDTH + 1

# Raspberry Pi SPI hardware chip-select pins (BCM) for bus/device pairs.
_RPI_HARDWARE_CS = {
	0: {0: 8, 1: 7},
	1: {0: 18, 1: 17},
}

_SPI_HELP = (
	"{reason}. Enable the Raspberry Pi SPI bus and reboot: "
	"`sudo raspi-config nonint do_spi 0` (or add `dtparam=spi=on` to "
	"/boot/firmware/config.txt), then check that `ls /dev/spidev*` shows "
	"/dev/spidev0.0. Add your user to the spi group with "
	"`sudo usermod -aG spi $USER` and log in again."
)

# Vendor (Waveshare ESP32-S3-RLCD-4.2) sequence, as used by ESPHome's
# WAVESHARE-400X300 model.  This is the sequence proven on the 4.2" panel.
_WAVESHARE_INIT = (
	(0xD6, b"\x17\x02", 0.0),  # NVM load control
	(0xD1, b"\x01", 0.0),  # booster enable
	(0xC0, b"\x11\x04", 0.0),  # gate voltage
	(0xC1, b"\x69\x69\x69\x69", 0.0),  # VSHP
	(0xC2, b"\x19\x19\x19\x19", 0.0),  # VSLP
	(0xC4, b"\x4b\x4b\x4b\x4b", 0.0),  # VSHN
	(0xC5, b"\x19\x19\x19\x19", 0.0),  # VSLN
	(0xD8, b"\x80\xe9", 0.0),  # oscillator
	(0xB2, b"\x02", 0.0),  # frame rate
	(0xB3, b"\xe5\xf6\x05\x46\x77\x77\x77\x77\x76\x45", 0.0),  # HPM gate EQ
	(0xB4, b"\x05\x46\x77\x77\x77\x77\x76\x45", 0.0),  # LPM gate EQ
	(0x62, b"\x32\x03\x1f", 0.0),  # gate timing
	(0xB7, b"\x13", 0.0),  # source EQ
	(0xB0, b"\x64", 0.0),  # gate line setting: 400 lines
	(0x11, b"", 0.200),  # sleep out
	(0xC9, b"\x00", 0.0),  # source voltage select
	(0x36, b"\x48", 0.0),  # MADCTL: MX=1, DO=1
	(0x3A, b"\x11", 0.0),  # 1-bit data, 3 bytes per 24-pixel block
	(0xB9, b"\x20", 0.0),  # gamma: mono
	(0xB8, b"\x29", 0.0),  # panel setting
)

# Classic 5x7 ASCII font (0x20-0x7E).  Each glyph is five column bytes; bit 0
# is the top row.  From the Adafruit GFX "classic" font, Copyright (c) Adafruit
# Industries, BSD licence.
_FONT = bytes.fromhex(
	"""
    00 00 00 00 00 00 00 5F 00 00 00 07 00 07 00
    14 7F 14 7F 14 24 2A 7F 2A 12 23 13 08 64 62
    36 49 56 20 50 00 08 07 03 00 00 1C 22 41 00
    00 41 22 1C 00 2A 1C 7F 1C 2A 08 08 3E 08 08
    00 80 70 30 00 08 08 08 08 08 00 00 60 60 00
    20 10 08 04 02 3E 51 49 45 3E 00 42 7F 40 00
    72 49 49 49 46 21 41 49 4D 33 18 14 12 7F 10
    27 45 45 45 39 3C 4A 49 49 31 41 21 11 09 07
    36 49 49 49 36 46 49 49 29 1E 00 00 14 00 00
    00 40 34 00 00 00 08 14 22 41 14 14 14 14 14
    00 41 22 14 08 02 01 59 09 06 3E 41 5D 59 4E
    7C 12 11 12 7C 7F 49 49 49 36 3E 41 41 41 22
    7F 41 41 41 3E 7F 49 49 49 41 7F 09 09 09 01
    3E 41 41 51 73 7F 08 08 08 7F 00 41 7F 41 00
    20 40 41 3F 01 7F 08 14 22 41 7F 40 40 40 40
    7F 02 1C 02 7F 7F 04 08 10 7F 3E 41 41 41 3E
    7F 09 09 09 06 3E 41 51 21 5E 7F 09 19 29 46
    26 49 49 49 32 03 01 7F 01 03 3F 40 40 40 3F
    1F 20 40 20 1F 3F 40 38 40 3F 63 14 08 14 63
    03 04 78 04 03 61 59 49 4D 43 00 7F 41 41 41
    02 04 08 10 20 00 41 41 41 7F 04 02 01 02 04
    40 40 40 40 40 00 03 07 08 00 20 54 54 78 40
    7F 28 44 44 38 38 44 44 44 28 38 44 44 28 7F
    38 54 54 54 18 00 08 7E 09 02 18 A4 A4 9C 78
    7F 08 04 04 78 00 44 7D 40 00 20 40 40 3D 00
    7F 10 28 44 00 00 41 7F 40 00 7C 04 78 04 78
    7C 08 04 04 78 38 44 44 44 38 FC 18 24 24 18
    18 24 24 18 FC 7C 08 04 04 08 48 54 54 54 24
    04 04 3F 44 24 3C 40 40 20 7C 1C 20 40 20 1C
    3C 40 30 40 3C 44 28 10 28 44 4C 90 90 90 7C
    44 64 54 4C 44 00 08 36 41 00 00 00 77 00 00
    00 41 36 08 00 02 01 02 04 02
    """
)


class ST7305Display(Display):
	"""Render :class:`DisplayState` to a 300x400 ST7305 panel."""

	def __init__(
		self,
		cs_pin: int = 8,
		dc_pin: int = 25,
		reset_pin: int = 27,
		sclk_pin: int = 11,
		mosi_pin: int = 10,
		width: int = 300,
		height: int = 400,
		portrait: bool = True,
		column_start: int = 0x12,
		column_end: int | None = None,
		row_start: int = 0x00,
		row_end: int | None = None,
		spi_bus: int | None = 0,
		spi_device: int = 0,
		spi_speed_hz: int = 10_000_000,
		gpio: Any | None = None,
	) -> None:
		self.cs_pin = cs_pin
		self.dc_pin = dc_pin
		self.reset_pin = reset_pin
		self.sclk_pin = sclk_pin
		self.mosi_pin = mosi_pin
		self.width = width
		self.height = height
		self.portrait = portrait
		self.column_start = column_start
		self.row_start = row_start

		if portrait:
			if width % 12 or height % 2:
				raise ValueError("portrait ST7305 panels need a width divisible by 12 and a height divisible by 2")
			columns = width // 12
			rows = height // 2
		else:
			if width % 2 or height % 12:
				raise ValueError("landscape ST7305 panels need a width divisible by 2 and a height divisible by 12")
			columns = height // 12
			rows = width // 2
		if columns < 1 or rows < 1:
			raise ValueError("display dimensions are too small for an ST7305 panel")

		self.column_end = column_end if column_end is not None else column_start + columns - 1
		self.row_end = row_end if row_end is not None else row_start + rows - 1
		for name, value in (("column_start", self.column_start), ("column_end", self.column_end), ("row_start", self.row_start), ("row_end", self.row_end),):
			if not 0 <= value <= 0xFF:
				raise ValueError(f"{name} must fit in one byte")

		self._buffer = bytearray(width * height // 8)
		self._spi: Any | None = None
		self._manual_cs = True
		self._output_pins = [self.dc_pin, self.reset_pin]

		self.gpio = gpio if gpio is not None else load_gpio()
		self.gpio.setwarnings(False)
		self.gpio.setmode(self.gpio.BCM)

		self._open_spi(spi_bus, spi_device, spi_speed_hz)
		if self._manual_cs:
			self._output_pins.append(self.cs_pin)

		for pin in self._output_pins:
			self.gpio.setup(pin, self.gpio.OUT)
		if self._manual_cs:
			self.gpio.output(self.cs_pin, 1)
		self.gpio.output(self.dc_pin, 1)
		self.gpio.output(self.reset_pin, 1)

		self._fill_background()
		self._reset()
		self._send_init_sequence()
		self._flush()

	def _open_spi(self, bus: int | None, device: int, speed_hz: int) -> None:
		if bus is None:
			# Used by tests: no SPI device is opened and writes are discarded.
			return
		try:
			import spidev
		except ImportError as e:
			raise RuntimeError(_SPI_HELP.format(reason="spidev is not installed")) from e

		spi = None
		try:
			spi = spidev.SpiDev()
			spi.open(bus, device)
			spi.max_speed_hz = speed_hz
			spi.mode = 0
			hardware_cs_pin = _RPI_HARDWARE_CS.get(bus, {}).get(device)
			if hardware_cs_pin == self.cs_pin:
				# CE0/CE1 already drive this pin, so let the SPI controller toggle it.
				self._manual_cs = False
			else:
				try:
					# Keep CS under our control so a command and its data can
					# share one chip-select pulse.
					spi.no_cs = True
				except (AttributeError, OSError) as e:
					spi.close()
					raise RuntimeError(_SPI_HELP.format(reason=f"SPI chip select {self.cs_pin} is not a hardware CS pin and no_cs is unavailable ({e})")) from e
				self._manual_cs = True
			self._spi = spi
			LOGGER.info("ST7305 SPI ready: bus %s device %s, %s CS, %.1f MHz", bus, device, "GPIO" if self._manual_cs else "hardware", speed_hz / 1_000_000)
		except (OSError, ValueError) as e:
			if spi is not None:
				spi.close()
			raise RuntimeError(_SPI_HELP.format(reason=f"could not open /dev/spidev{bus}.{device} ({e})")) from e

	def _reset(self) -> None:
		# Match the vendor/ESPHome reset: high 50 ms, low 20 ms, then settle.
		self.gpio.output(self.reset_pin, 1)
		time.sleep(0.050)
		self.gpio.output(self.reset_pin, 0)
		time.sleep(0.020)
		self.gpio.output(self.reset_pin, 1)
		time.sleep(0.050)

	def _send_init_sequence(self) -> None:
		for command, data, delay in _WAVESHARE_INIT:
			self._send(command, data)
			if delay:
				time.sleep(delay)

		self._send(0x21)  # display inversion on (set bit = white)
		self._send(0x2A, bytes((self.column_start, self.column_end)))
		self._send(0x2B, bytes((self.row_start, self.row_end)))
		self._send(0x35, b"\x00")  # tearing effect off
		self._send(0xD0, b"\xff")  # auto power down
		self._send(0x38)  # high power mode
		self._send(0x29)  # display on
		LOGGER.info("ST7305 initialised: %dx%d %s, columns 0x%02X-0x%02X, rows 0x%02X-0x%02X", self.width, self.height, "portrait" if self.portrait else "landscape", self.column_start, self.column_end, self.row_start, self.row_end)

	def _send(self, command: int, data: bytes = b"") -> None:
		self._cs(False)
		self._dc(False)
		self._write_bytes(bytes((command,)))
		if data:
			self._dc(True)
			self._write_bytes(data)
		self._cs(True)

	def _cs(self, low: bool) -> None:
		if self._manual_cs:
			self.gpio.output(self.cs_pin, 0 if low else 1)

	def _dc(self, data: bool) -> None:
		self.gpio.output(self.dc_pin, 1 if data else 0)

	def _write_bytes(self, data: bytes) -> None:
		if self._spi is None:
			# No SPI device (tests): discard the bytes.
			return
		writebytes2 = getattr(self._spi, "writebytes2", None)
		if writebytes2 is not None:
			writebytes2(data)
		else:
			# Older spidev builds cap a single write at 4096 bytes.
			for start in range(0, len(data), 4096):
				self._spi.writebytes(list(data[start: start + 4096]))

	def _flush(self) -> None:
		# Write the frame in whole row-address chunks that fit in one SPI
		# transfer.  Re-setting the window for each chunk keeps the write
		# correct even when the SPI controller toggles chip select between
		# chunks (as it does with hardware CE0/CE1).
		bytes_per_row = self.width // 4 if self.portrait else self.height // 4
		total_rows = len(self._buffer) // bytes_per_row
		rows_per_chunk = max(1, 4096 // max(1, bytes_per_row))
		for offset in range(0, total_rows, rows_per_chunk):
			count = min(rows_per_chunk, total_rows - offset)
			start = offset * bytes_per_row
			end = start + count * bytes_per_row
			self._send(0x2A, bytes((self.column_start, self.column_end)))
			self._send(0x2B, bytes((self.row_start + offset, self.row_start + offset + count - 1)))
			self._send(0x2C, bytes(self._buffer[start:end]))

	def _fill_background(self) -> None:
		# Inversion is on, so a set bit is white.
		self._buffer[:] = b"\xff" * len(self._buffer)

	def _set_pixel(self, x: int, y: int, color: int) -> None:
		if not (0 <= x < self.width and 0 <= y < self.height):
			return

		if self.portrait:
			index = (y >> 1) * (self.width // 4) + (x >> 2)
			bit = 7 - (((x & 3) << 1) | (y & 1))
		else:
			inverted_y = self.height - 1 - y
			index = (x >> 1) * (self.height // 4) + (inverted_y >> 2)
			bit = 7 - (((inverted_y & 3) << 1) | (x & 1))

		mask = 1 << bit
		if color == WHITE:
			self._buffer[index] |= mask
		else:
			self._buffer[index] &= ~mask & 0xFF

	def _fill_rect(self, x: int, y: int, width: int, height: int, color: int) -> None:
		for pixel_y in range(y, y + height):
			for pixel_x in range(x, x + width):
				self._set_pixel(pixel_x, pixel_y, color)

	def _draw_char(self, x: int, y: int, character: str, scale: int, color: int) -> None:
		code = ord(character)
		if not 0x20 <= code <= 0x7E:
			code = ord("?")
		offset = (code - 0x20) * FONT_WIDTH
		for column in range(FONT_WIDTH):
			bits = _FONT[offset + column]
			for row in range(FONT_HEIGHT):
				if bits & (1 << row):
					self._fill_rect(x + column * scale, y + row * scale, scale, scale, color)

	def _draw_line(self, x: int, y: int, text: str, scale: int, color: int) -> None:
		for character in text:
			self._draw_char(x, y, character, scale, color)
			x += FONT_ADVANCE * scale

	@staticmethod
	def _line_height(scale: int) -> int:
		return FONT_HEIGHT * scale + 3

	@staticmethod
	def _wrap_text(text: str, max_characters: int) -> list[str]:
		lines: list[str] = []
		for paragraph in text.splitlines() or [""]:
			words = paragraph.split()
			if not words:
				lines.append("")
				continue

			current = ""
			for word in words:
				while len(word) > max_characters:
					if current:
						lines.append(current)
						current = ""
					lines.append(word[:max_characters])
					word = word[max_characters:]
				candidate = word if not current else f"{current} {word}"
				if len(candidate) <= max_characters:
					current = candidate
				else:
					if current:
						lines.append(current)
					current = word
			if current:
				lines.append(current)
		return lines

	def _draw_wrapped_text(self, x: int, y: int, text: str, scale: int, color: int, max_lines: int | None = None, max_y: int | None = None) -> int:
		max_characters = max(1, (self.width - 2 * MARGIN) // (FONT_ADVANCE * scale))
		lines = self._wrap_text(text, max_characters)
		if max_lines is not None and len(lines) > max_lines:
			lines = lines[:max_lines]
			ellipsis = "..."
			if max_characters <= len(ellipsis):
				lines[-1] = lines[-1][:max_characters]
			else:
				lines[-1] = lines[-1][: max_characters - len(ellipsis)] + ellipsis

		line_height = self._line_height(scale)
		for line in lines:
			if max_y is not None and y + line_height > max_y:
				break
			self._draw_line(x, y, line, scale, color)
			y += line_height
		return y

	def _render(self, state: DisplayState) -> None:
		self._fill_background()

		y = self._draw_wrapped_text(MARGIN, MARGIN, state.title, scale=3, color=BLACK, max_lines=2)
		y += 4
		self._fill_rect(MARGIN, y, self.width - 2 * MARGIN, 1, BLACK)
		y += 8

		counts = self._format_counts(state.tool_counts)
		counts_height = 0
		if counts:
			counts_characters = max(1, (self.width - 2 * MARGIN) // (FONT_ADVANCE * 2))
			counts_height = len(self._wrap_text(counts, counts_characters)) * self._line_height(2)
		counts_y = self.height - MARGIN - counts_height

		for message in state.messages:
			if y >= counts_y - self._line_height(2):
				break
			y = self._draw_wrapped_text(MARGIN, y, message, scale=2, color=BLACK, max_y=counts_y)
			y += 4

		if counts:
			y = max(y, counts_y)
			self._fill_rect(MARGIN, y - 5, self.width - 2 * MARGIN, 1, BLACK)
			self._draw_wrapped_text(MARGIN, y, counts, scale=2, color=BLACK, max_y=self.height - MARGIN)

	def update(self, state: DisplayState) -> None:
		self._render(state)
		self._flush()

	@staticmethod
	def _format_counts(tool_counts: Mapping[str, int]) -> str:
		return " ".join(f"({key.replace('_', ' ').title()} x{value})" for key, value in tool_counts.items() if value > 0)

	def close(self) -> None:
		if self._spi is not None:
			self._spi.close()
		self.gpio.cleanup(self._output_pins)
