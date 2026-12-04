import time
from collections import Counter

import pytest
from PIL import ImageDraw

from raspberry_pi_tools._gpio import SimulatedGPIO
from raspberry_pi_tools.opencode_poller.display import ConsoleDisplay, Display, DisplayState, format_counts
from raspberry_pi_tools.opencode_poller.display.st7305 import BLACK, MARGIN, WHITE, ST7305Display, format_elapsed


def make_display(**keyword_arguments: object) -> ST7305Display:
	# SimulatedGPIO plus no SPI device keeps the test off the real hardware.
	return ST7305Display(gpio=SimulatedGPIO(), spi_bus=None, **keyword_arguments)


def test_format_counts() -> None:
	assert format_counts(Counter({"read_file": 2, "bash": 1})) == "(Read File x2) (Bash x1)"


def test_format_counts_skips_zero_values() -> None:
	assert format_counts({"bash": 0}) == ""


def test_console_update_prints_title_latest_messages_and_summary(
	monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
	display = ConsoleDisplay()
	monkeypatch.setattr(display, "_clear_console", lambda: None)

	display.update(DisplayState(title="Demo", update_messages=["Done", "Next"], reasoning_messages=["Thinking", "Older"], tool_counts={"read_file": 2}, running=True))

	output = capsys.readouterr().out
	assert output.splitlines() == ["Demo*", "-----", "Done", "Next", "-----", "Thinking", "Older", "-----", "(Read File x2)"]


def test_display_state_defaults() -> None:
	state = DisplayState(title="Only a title")
	assert state.update_messages == []
	assert state.reasoning_messages == []
	assert state.tool_counts == {}
	assert state.running is False
	assert state.last_user_timestamp is None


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

	assert display._wrap_text(draw, "hello world", display._body_font, 40) == ["hello", "world"]
	lines = display._wrap_text(draw, "abcdefgh", display._body_font, 20)
	assert len(lines) > 1
	assert "".join(lines) == "abcdefgh"
	assert display._wrap_text(draw, "one\n\ntwo", display._body_font, 100) == ["one", "", "two"]


def test_st7305_blank_lines_only_take_two_margins() -> None:
	display = make_display()
	draw = ImageDraw.Draw(display._image)
	line_height = display._line_height(display._body_font)

	end = display._draw_lines(draw, ["first", "", "second"], display._body_font, MARGIN, 0)

	assert end == 2 * line_height + 2 * MARGIN


def test_st7305_splits_the_middle_space_by_text_height() -> None:
	display = make_display()

	assert display._split_height(2, 2, 100, 10) == (50, 50)
	assert display._split_height(3, 1, 100, 10) == (75, 25)
	assert display._split_height(0, 5, 100, 10) == (0, 100)
	assert display._split_height(5, 0, 100, 10) == (100, 0)


def test_st7305_render_draws_text_on_the_buffer() -> None:
	display = make_display()

	display._render(DisplayState(title="Demo", update_messages=["Done"], reasoning_messages=["Thinking"], tool_counts={"read_file": 2}))

	assert display._image.getextrema() == (BLACK, WHITE)
	assert any(value != 0xFF for value in display._pack())
	assert format_counts({"read_file": 2, "bash": 0}) == "(Read File x2)"


def test_st7305_renders_elapsed_time_in_the_top_right_corner() -> None:
	display = make_display()
	title_height = display._line_height(display._title_font)
	corner = (display.width - 40, MARGIN, display.width, MARGIN + title_height)

	display._render(DisplayState(title="Demo"))
	assert display._image.crop(corner).getextrema() == (WHITE, WHITE)

	display._render(DisplayState(title="Demo", running=True, last_user_timestamp=int(time.time() * 1000) - 5000))
	assert display._image.crop(corner).getextrema() != (WHITE, WHITE)


def test_format_elapsed() -> None:
	now = 10_000.0

	assert format_elapsed(None, now) == ""
	assert format_elapsed(9_995_000, now) == "0:05"
	assert format_elapsed(9_693_000, now) == "5:07"
	assert format_elapsed(6_093_000, now) == "1:05:07"
