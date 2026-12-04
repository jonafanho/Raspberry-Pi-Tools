from collections import Counter

import pytest
from PIL import ImageDraw

from raspberry_pi_tools._gpio import SimulatedGPIO
from raspberry_pi_tools.opencode_poller.display import ConsoleDisplay, Display, DisplayState, format_counts
from raspberry_pi_tools.opencode_poller.display.st7305 import BLACK, WHITE, ST7305Display


def make_display(**keyword_arguments: object) -> ST7305Display:
	# SimulatedGPIO plus no SPI device keeps the test off the real hardware.
	return ST7305Display(gpio=SimulatedGPIO(), spi_bus=None, **keyword_arguments)


def test_format_counts() -> None:
	assert format_counts(Counter({"read_file": 2, "bash": 1})) == "(Read File x2) (Bash x1)"


def test_format_counts_skips_zero_values() -> None:
	assert format_counts({"bash": 0}) == ""


def test_console_update_prints_title_messages_and_summary(
	monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
	display = ConsoleDisplay()
	monkeypatch.setattr(display, "_clear_console", lambda: None)

	display.update(DisplayState(title="Demo", messages=["Done", "Next"], tool_counts={"read_file": 2}))

	output = capsys.readouterr().out
	assert "Demo" in output
	assert "Done" in output
	assert "Next" in output
	assert "(Read File x2)" in output


def test_display_state_defaults() -> None:
	state = DisplayState(title="Only a title")
	assert state.messages == []
	assert state.tool_counts == {}


def test_hardware_display_implements_the_display_contract() -> None:
	assert issubclass(ST7305Display, Display)


def test_st7305_portrait_pixel_packing() -> None:
	display = make_display(width=300, height=400, portrait=True)

	display._image.putpixel((0, 0), BLACK)
	assert display._pack()[0] == 0x7F

	display._image.putpixel((1, 0), BLACK)
	assert display._pack()[0] == 0x5F

	display._image.putpixel((3, 1), BLACK)
	assert display._pack()[0] == 0x5E

	display._image.putpixel((4, 0), BLACK)
	assert display._pack()[1] == 0x7F


def test_st7305_defaults_to_landscape() -> None:
	display = make_display()

	assert (display.width, display.height, display.portrait) == (400, 300, False)
	display._image.putpixel((0, 299), BLACK)
	assert display._pack()[0] == 0x7F


def test_st7305_wraps_words_and_long_words() -> None:
	display = make_display()
	draw = ImageDraw.Draw(display._image)

	assert display._wrap_text(draw, "hello world", display._body_font, 30) == ["hello", "world"]
	lines = display._wrap_text(draw, "abcdefgh", display._body_font, 20)
	assert len(lines) > 1
	assert "".join(lines) == "abcdefgh"
	assert display._wrap_text(draw, "one\n\ntwo", display._body_font, 100) == ["one", "", "two"]


def test_st7305_render_draws_text_on_the_buffer() -> None:
	display = make_display()

	display._render(DisplayState(title="Demo", messages=["Done"], tool_counts={"read_file": 2}))

	assert display._image.getextrema() == (BLACK, WHITE)
	assert any(value != 0xFF for value in display._pack())
	assert format_counts({"read_file": 2, "bash": 0}) == "(Read File x2)"
