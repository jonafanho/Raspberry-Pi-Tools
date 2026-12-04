"""ST7305 400x300 landscape monochrome reflective TFT display.

The panel defaults to landscape. Pass ``width=300, height=400, portrait=True``
for a portrait panel.

The ST7305 is a 1-bit-per-pixel controller. Its frame memory is arranged in
12-column x 2-row blocks (three bytes per address), so the packed framebuffer
is not a normal linear bitmap::

    index = (y // 2) * (width // 4) + (x // 4)
    bit   = 7 - (((x % 4) * 2) + (y % 2))

The init sequence enables display inversion (command 0x21), so a set bit is
white and a clear bit is black. Pillow draws black text on a white canvas;
packing maps white pixels to set bits and black pixels to clear bits.

Wiring (BCM pin numbers, 4-wire SPI)::

    VCC   -> 3.3V
    GND   -> GND
    DIN   -> GPIO10 (MOSI, physical pin 19)
    CLK   -> GPIO11 (SCLK, physical pin 23)
    CS    -> GPIO8  (CE0,  physical pin 24)
    DC    -> GPIO25 (physical pin 22)
    RST   -> GPIO27 (physical pin 13)
    TE    -> not connected

Hardware SPI through ``spidev`` is required. If the SPI bus is unavailable the
driver raises an error instead of silently falling back to bit-banging.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from .base import Display, DisplayState, format_counts
from .markdown import LayoutLine, MarkdownRenderer, MarkdownStyle
from ..._gpio import load_gpio

LOGGER = logging.getLogger(__name__)

BLACK = 0
WHITE = 255

MARGIN = 4
# Pillow sizes are in pixels, so convert the point sizes at 96 DPI.
TITLE_SIZE = 16
BODY_SIZE = 12
MONO_SIZE = 10
FONT_DIRECTORY = Path(__file__).with_name("font")
UPDATE_PAGE_INTERVAL = 5.0
MARQUEE_WIDTH = 16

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


def format_elapsed(timestamp: int | None, now: float | None = None) -> str:
	"""Format the time since an epoch-millisecond timestamp."""
	if timestamp is None:
		return ""

	current = time.time() if now is None else now
	elapsed = max(0, int(current - timestamp / 1000))
	if elapsed < 60:
		return f"0:{elapsed:02d}"
	if elapsed < 3600:
		return f"{elapsed // 60}:{elapsed % 60:02d}"
	return f"{elapsed // 3600}:{(elapsed % 3600) // 60:02d}:{elapsed % 60:02d}"


# Vendor (Waveshare ESP32-S3-RLCD-4.2) sequence, as used by ESPHome's
# WAVESHARE-400X300 model. This is the sequence proven on the 4.2" panel.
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


class ST7305Display(Display):
	"""Render :class:`DisplayState` to a 300x400 ST7305 panel."""

	def __init__(
		self,
		cs_pin: int = 8,
		dc_pin: int = 25,
		reset_pin: int = 27,
		sclk_pin: int = 11,
		mosi_pin: int = 10,
		width: int = 400,
		height: int = 300,
		portrait: bool = False,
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

		self._title_font = self._load_font("Inter-SemiBold.ttf", TITLE_SIZE)
		self._body_font = self._load_font("Inter-Regular.ttf", BODY_SIZE)
		self._body_semibold_font = self._load_font("Inter-SemiBold.ttf", BODY_SIZE)
		self._body_italic_font = self._load_font("Inter-Italic.ttf", BODY_SIZE)
		self._body_semibold_italic_font = self._load_font("Inter-SemiBoldItalic.ttf", BODY_SIZE)
		self._mono_font = self._load_font("JetBrainsMono-Regular.ttf", MONO_SIZE)
		self._markdown = MarkdownRenderer(MarkdownStyle(regular=self._body_font, semibold=self._body_semibold_font, italic=self._body_italic_font, semibold_italic=self._body_semibold_italic_font, monospace=self._mono_font))
		self._image = Image.new("1", (width, height), WHITE)
		self._state: DisplayState | None = None
		self._plain_title_cache: tuple[str, str] | None = None
		self._update_page = 0
		self._update_page_started = 0.0
		self._update_pages: list[list[LayoutLine]] = [[]]
		self._update_page_key: tuple[str, int] | None = None
		self._marquee_x = -MARQUEE_WIDTH
		self._marquee_last_advance = 0.0
		self._last_elapsed = ""
		self._packed: bytes | None = None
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

		self._reset()
		self._send_init_sequence()
		self._flush()

	@staticmethod
	def _load_font(filename: str, size: int) -> ImageFont.FreeTypeFont:
		return ImageFont.truetype(str(FONT_DIRECTORY / filename), size)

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

	def _pack(self) -> bytes:
		"""Convert the Pillow image to the ST7305's block-packed framebuffer."""
		image = self._image if self.portrait else self._image.transpose(Image.Transpose.ROTATE_270)
		width, height = image.size
		pixels = image.convert("L").tobytes()
		data = bytearray(width * height // 8)
		for y in range(0, height, 2):
			row0 = y * width
			row1 = row0 + width
			out = (y // 2) * (width // 4)
			for x in range(0, width, 4):
				p = row0 + x
				q = row1 + x
				data[out] = ((1 << 7 if pixels[p] else 0) | (1 << 6 if pixels[q] else 0) | (1 << 5 if pixels[p + 1] else 0) | (1 << 4 if pixels[q + 1] else 0) | (1 << 3 if pixels[p + 2] else 0) | (1 << 2 if pixels[q + 2] else 0) | (1 << 1 if pixels[p + 3] else 0) | (1 if pixels[q + 3] else 0))
				out += 1
		return bytes(data)

	def _flush(self) -> None:
		# Write the frame in whole row-address chunks that fit in one SPI
		# transfer. Re-setting the window for each chunk keeps the write
		# correct even when the SPI controller toggles chip select between
		# chunks (as it does with hardware CE0/CE1).
		buffer = self._pack()
		if buffer == self._packed:
			return

		bytes_per_row = self.width // 4 if self.portrait else self.height // 4
		total_rows = len(buffer) // bytes_per_row
		rows_per_chunk = max(1, 4096 // bytes_per_row)
		previous = self._packed
		self._packed = buffer

		if previous is None:
			ranges = [(0, total_rows)]
		else:
			ranges: list[tuple[int, int]] = []
			start: int | None = None
			for row in range(total_rows):
				offset = row * bytes_per_row
				changed = buffer[offset:offset + bytes_per_row] != previous[offset:offset + bytes_per_row]
				if changed and start is None:
					start = row
				elif not changed and start is not None:
					ranges.append((start, row))
					start = None
			if start is not None:
				ranges.append((start, total_rows))

		for range_start, range_end in ranges:
			offset = range_start
			while offset < range_end:
				count = min(rows_per_chunk, range_end - offset)
				start = offset * bytes_per_row
				end = start + count * bytes_per_row
				self._send(0x2A, bytes((self.column_start, self.column_end)))
				self._send(0x2B, bytes((self.row_start + offset, self.row_start + offset + count - 1)))
				self._send(0x2C, buffer[start:end])
				offset += count

	@staticmethod
	def _wrap_text(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, max_width: int) -> list[str]:
		"""Wrap text to ``max_width`` pixels, splitting words that are too long."""
		lines: list[str] = []
		for paragraph in text.splitlines() or [""]:
			words = paragraph.split()
			if not words:
				lines.append("")
				continue

			line = ""
			for word in words:
				candidate = f"{line} {word}" if line else word
				if draw.textlength(candidate, font=font) <= max_width:
					line = candidate
					continue
				if line:
					lines.append(line)
					line = ""
				while draw.textlength(word, font=font) > max_width:
					cut = len(word)
					while cut > 1 and draw.textlength(word[:cut], font=font) > max_width:
						cut -= 1
					lines.append(word[:cut])
					word = word[cut:]
				line = word
			if line:
				lines.append(line)
		return lines

	@staticmethod
	def _line_height(font: ImageFont.FreeTypeFont) -> int:
		ascent, descent = font.getmetrics()
		return ascent + descent

	@classmethod
	def _line_height_for(cls, line: str, font: ImageFont.FreeTypeFont) -> int:
		# Blank lines only need the gap above and below, not a full text line.
		return 2 * MARGIN if not line else cls._line_height(font)

	@classmethod
	def _lines_height(cls, lines: list[str], font: ImageFont.FreeTypeFont) -> int:
		return sum(cls._line_height_for(line, font) for line in lines)

	@staticmethod
	def _ellipsize_line(draw: ImageDraw.ImageDraw, line: str, font: ImageFont.FreeTypeFont, max_width: int, force: bool = False) -> str:
		"""Shorten ``line`` to ``max_width`` pixels, adding an ellipsis if needed."""
		if max_width <= 0:
			return ""
		if not force and draw.textlength(line, font=font) <= max_width:
			return line

		suffix = "..."
		if draw.textlength(suffix, font=font) > max_width:
			suffix = ""
		trimmed = line.rstrip()
		while trimmed and draw.textlength(f"{trimmed}{suffix}", font=font) > max_width:
			trimmed = trimmed[:-1]
		result = f"{trimmed.rstrip()}{suffix}"
		# ``suffix`` alone can still be too wide for extremely narrow areas.
		while result and draw.textlength(result, font=font) > max_width:
			result = result[:-1]
		return result

	def _draw_lines(self, draw: ImageDraw.ImageDraw, lines: list[str], font: ImageFont.FreeTypeFont, x: int, y: int, max_bottom: int | None = None, ellipsis: bool = False) -> int:
		max_width = self.width - MARGIN - x
		drawn: list[tuple[int, str, int]] = []
		for index, line in enumerate(lines):
			line_height = self._line_height_for(line, font)
			if max_bottom is not None and y + line_height > max_bottom:
				remaining = any(text.strip() for text in lines[index:])
				if ellipsis and remaining:
					for previous_y, previous_line, previous_height in reversed(drawn):
						if not previous_line.strip():
							continue
						draw.rectangle((x, previous_y, self.width - 1, previous_y + previous_height - 1), fill=WHITE)
						fitted = self._ellipsize_line(draw, previous_line, font, max_width, force=True)
						draw.text((x, previous_y), fitted, font=font, fill=BLACK)
						break
				break
			if line:
				draw.text((x, y), line, font=font, fill=BLACK)
			drawn.append((y, line, line_height))
			y += line_height
		return y

	@classmethod
	def _truncate_lines(cls, draw: ImageDraw.ImageDraw, lines: list[str], font: ImageFont.FreeTypeFont, max_width: int, max_lines: int) -> list[str]:
		truncated = lines[:max_lines]
		for index, line in enumerate(truncated):
			force = index == max_lines - 1 and len(lines) > max_lines
			truncated[index] = cls._ellipsize_line(draw, line, font, max_width, force=force)
		return truncated

	@staticmethod
	def _split_height(update_height: int, reasoning_height: int, available: int, line_height: int) -> tuple[int, int]:
		"""Divide ``available`` pixels in proportion to the wrapped text heights."""
		total = update_height + reasoning_height
		if total <= 0 or available <= 0:
			return 0, 0
		if update_height <= 0:
			return 0, available
		if reasoning_height <= 0:
			return available, 0

		update_share = round(available * update_height / total)
		if available >= 2 * line_height:
			update_share = max(line_height, min(update_share, available - line_height))
		else:
			# Not enough room for both: keep the newest update visible.
			update_share = min(available, max(update_share, line_height))
		return update_share, available - update_share

	@staticmethod
	def _paginate_lines(lines: Sequence[LayoutLine], max_height: int) -> list[list[LayoutLine]]:
		"""Split rendered lines into pages that fit within ``max_height`` pixels."""
		if not lines:
			return [[]]
		if max_height <= 0:
			return [list(lines)]

		pages: list[list[LayoutLine]] = []
		page: list[LayoutLine] = []
		height = 0
		for line in lines:
			line_height = line.height
			if page and height + line_height > max_height:
				pages.append(page)
				page = [line]
				height = line_height
			else:
				page.append(line)
				height += line_height
		if page:
			pages.append(page)
		return pages or [list(lines)]

	def _advance_marquee(self) -> None:
		self._marquee_x += 1
		if self._marquee_x >= self.width:
			self._marquee_x = -MARQUEE_WIDTH

	def _draw_marquee(self, draw: ImageDraw.ImageDraw, y: int) -> None:
		x0 = max(0, self._marquee_x)
		x1 = min(self.width - 1, self._marquee_x + MARQUEE_WIDTH - 1)
		if x0 <= x1:
			draw.line((x0, y, x1, y), fill=WHITE)

	def _plain_title(self, title: str) -> str:
		if self._plain_title_cache is None or self._plain_title_cache[0] != title:
			self._plain_title_cache = (title, self._markdown.plain_text(title))
		return self._plain_title_cache[1]

	def _draw_title(self, draw: ImageDraw.ImageDraw, state: DisplayState, width: int, page_indicator: str = "") -> None:
		right_text = format_elapsed(state.last_user_timestamp) if state.running else page_indicator
		right_width = int(draw.textlength(right_text, font=self._body_font)) if right_text else 0
		title_width = width - (right_width + MARGIN if right_text else 0)
		title = " ".join(self._plain_title(state.title).split())
		title_lines = self._truncate_lines(draw, [title], self._title_font, max(0, title_width), 1)

		self._draw_lines(draw, title_lines, self._title_font, MARGIN, MARGIN)
		if right_text:
			title_height = self._line_height(self._title_font)
			body_height = self._line_height(self._body_font)
			right_y = MARGIN + max(0, (title_height - body_height) // 2)
			draw.text((self.width - MARGIN - right_width, right_y), right_text, font=self._body_font, fill=BLACK)

	def _render(self, state: DisplayState) -> None:
		image = Image.new("1", (self.width, self.height), WHITE)
		draw = ImageDraw.Draw(image)
		width = self.width - 2 * MARGIN

		# The title and tally each occupy exactly one line and never wrap.
		update_text = state.update_messages[0].strip() if state.update_messages else ""
		reasoning_text = state.reasoning_messages[0].strip() if state.reasoning_messages else ""
		update_layout = self._markdown.layout(update_text, width) if update_text else []
		reasoning_layout = self._markdown.layout(reasoning_text, width) if reasoning_text else []
		counts = format_counts(state.tool_counts)
		counts_lines = self._truncate_lines(draw, [f"{counts} |"], self._body_font, width, 1) if counts else []

		title_height = self._line_height(self._title_font)
		body_height = self._line_height(self._body_font)
		content_top = MARGIN + title_height + MARGIN + 1 + MARGIN

		if counts_lines:
			counts_y = self.height - MARGIN - body_height
			counts_line_y = counts_y - MARGIN
			reasoning_bottom = counts_line_y - MARGIN
		else:
			counts_y = None
			counts_line_y = None
			reasoning_bottom = self.height - MARGIN

		reasoning_y = content_top
		update_bottom = reasoning_bottom
		reasoning_max_bottom = reasoning_bottom

		if update_layout and reasoning_layout:
			separator_height = MARGIN + 1 + MARGIN
			available = max(0, reasoning_bottom - content_top - separator_height)
			update_height, reasoning_share = self._split_height(self._markdown.height(update_layout), self._markdown.height(reasoning_layout), available, body_height)
			update_bottom = content_top + update_height
			reasoning_y = update_bottom + separator_height
			reasoning_max_bottom = reasoning_y + reasoning_share

		update_area_height = max(0, update_bottom - content_top)
		if not state.running and update_layout and self._markdown.height(update_layout) > update_area_height:
			pages = self._paginate_lines(update_layout, update_area_height)
			page_key = (update_text, update_area_height)
			if page_key != self._update_page_key:
				self._update_page_key = page_key
				self._update_page = 0
				self._update_page_started = time.monotonic()
			self._update_pages = pages
			if self._update_page >= len(self._update_pages):
				self._update_page = 0
			current_update_layout = self._update_pages[self._update_page]
		else:
			self._update_pages = [update_layout] if update_layout else [[]]
			self._update_page_key = None
			self._update_page = 0
			current_update_layout = update_layout

		page_indicator = ""
		if not state.running and len(self._update_pages) > 1:
			page_indicator = f"({self._update_page + 1}/{len(self._update_pages)})"

		self._draw_title(draw, state, width, page_indicator=page_indicator)
		separator_y = MARGIN + title_height + MARGIN
		draw.line((0, separator_y, self.width, separator_y), fill=BLACK)
		if state.running:
			self._draw_marquee(draw, separator_y)
		else:
			self._marquee_x = -MARQUEE_WIDTH

		if current_update_layout:
			self._markdown.draw(draw, current_update_layout, MARGIN, content_top, width, update_bottom, clear_right=self.width)
		if update_layout and reasoning_layout:
			reasoning_separator_y = update_bottom + MARGIN
			draw.line((0, reasoning_separator_y, self.width, reasoning_separator_y), fill=BLACK)
		if reasoning_layout:
			self._markdown.draw(draw, reasoning_layout, MARGIN, reasoning_y, width, reasoning_max_bottom, clear_right=self.width)

		if counts_lines:
			draw.line((0, counts_line_y, self.width, counts_line_y), fill=BLACK)
			self._draw_lines(draw, counts_lines, self._body_font, MARGIN, counts_y)

		self._image = image

	def update(self, state: DisplayState) -> None:
		self._state = state
		self._render(state)
		self._flush()

	def tick(self, state: DisplayState | None) -> None:
		if state is None:
			return

		if state.running:
			now = time.monotonic()
			marquee_moved = False
			if now - self._marquee_last_advance >= 0.1:
				self._advance_marquee()
				self._marquee_last_advance = now
				marquee_moved = True

			elapsed = format_elapsed(state.last_user_timestamp) if state.last_user_timestamp is not None else ""
			elapsed_changed = elapsed != self._last_elapsed

			if state is not self._state:
				self._state = state
				self._last_elapsed = elapsed
				self._render(state)
				self._flush()
				return

			if not marquee_moved and not elapsed_changed:
				return

			self._last_elapsed = elapsed
			draw = ImageDraw.Draw(self._image)
			title_bottom = MARGIN + self._line_height(self._title_font)
			draw.rectangle((0, 0, self.width - 1, title_bottom - 1), fill=WHITE)
			self._draw_title(draw, state, self.width - 2 * MARGIN)
			separator_y = title_bottom + MARGIN
			draw.line((0, separator_y, self.width - 1, separator_y), fill=BLACK)
			self._draw_marquee(draw, separator_y)
			self._flush()
			return

		if len(self._update_pages) <= 1:
			return

		now = time.monotonic()
		if now - self._update_page_started < UPDATE_PAGE_INTERVAL:
			return

		self._update_page = (self._update_page + 1) % len(self._update_pages)
		self._update_page_started = now
		self._state = state
		self._render(state)
		self._flush()

	def close(self) -> None:
		if self._spi is not None:
			self._spi.close()
		self.gpio.cleanup(self._output_pins)
