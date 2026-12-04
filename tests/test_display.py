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
	assert format_counts(Counter({"read_file": 2, "bash": 1})) == "Read File ×2 | Bash ×1"


def test_format_counts_skips_zero_values() -> None:
	assert format_counts({"bash": 0}) == ""


def test_console_update_prints_title_latest_messages_and_summary(
	monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
	display = ConsoleDisplay()
	monkeypatch.setattr(display, "_clear_console", lambda: None)

	display.update(DisplayState(title="Demo", update_messages=["Done", "Next"], reasoning_messages=["Thinking", "Older"], tool_counts={"read_file": 2}, running=True))

	output = capsys.readouterr().out
	assert output.splitlines() == ["Demo*", "-----", "Done", "Next", "-----", "Thinking", "Older", "-----", "Read File ×2"]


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


def test_st7305_ellipsize_line_fits_the_available_width() -> None:
	display = make_display()
	draw = ImageDraw.Draw(display._image)
	max_width = 50

	result = display._ellipsize_line(draw, "a very long line of text", display._body_font, max_width, force=True)

	assert result.endswith("...")
	assert draw.textlength(result, font=display._body_font) <= max_width


def test_st7305_truncates_a_single_overlong_line_with_an_ellipsis() -> None:
	display = make_display()
	draw = ImageDraw.Draw(display._image)
	max_width = 60

	lines = display._truncate_lines(draw, ["a very long title that will not fit"], display._title_font, max_width, 1)

	assert lines[0].endswith("...")
	assert draw.textlength(lines[0], font=display._title_font) <= max_width


def test_st7305_ellipsizes_overflowing_wrapped_lines() -> None:
	display = make_display()
	draw = ImageDraw.Draw(display._image)
	line_height = display._line_height(display._body_font)

	end = display._draw_lines(draw, ["first", "second", "third"], display._body_font, MARGIN, 0, max_bottom=2 * line_height, ellipsis=True)

	assert end == 2 * line_height
	assert display._image.crop((MARGIN, line_height, display.width - MARGIN, 2 * line_height)).getextrema() != (WHITE, WHITE)


def test_st7305_long_title_stops_before_the_elapsed_time(monkeypatch: pytest.MonkeyPatch) -> None:
	monkeypatch.setattr("raspberry_pi_tools.opencode_poller.display.st7305.time.time", lambda: 10_000.0)
	display = make_display()
	draw = ImageDraw.Draw(display._image)

	display._render(DisplayState(title="A very long title " * 20, running=True, last_user_timestamp=9_995_000))

	elapsed_width = int(draw.textlength("0:05", font=display._body_font))
	title_width = display.width - 2 * MARGIN - (elapsed_width + MARGIN)
	gap = (MARGIN + title_width, MARGIN, display.width - MARGIN - elapsed_width, MARGIN + display._line_height(display._title_font))

	assert gap[0] < gap[2]
	assert display._image.crop(gap).getextrema() == (WHITE, WHITE)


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
	assert format_counts({"read_file": 2, "bash": 0}) == "Read File ×2"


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


def test_st7305_pages_long_update_when_not_running(monkeypatch: pytest.MonkeyPatch) -> None:
	now = [1000.0]
	monkeypatch.setattr("raspberry_pi_tools.opencode_poller.display.st7305.time.monotonic", lambda: now[0])
	display = make_display()
	message = "\n\n".join(f"line {i}" for i in range(40))
	state = DisplayState(title="Demo", update_messages=[message])

	display.update(state)

	assert len(display._update_pages) > 1
	assert display._update_page == 0
	first = display._image.copy()

	now[0] += 4.9
	display.tick(state)
	assert display._update_page == 0
	assert display._image.tobytes() == first.tobytes()

	now[0] += 0.2
	display.tick(state)
	assert display._update_page == 1
	assert display._image.tobytes() != first.tobytes()

	display._update_page = len(display._update_pages) - 1
	display._update_page_started = now[0]
	display._render(state)
	last = display._image.copy()

	now[0] += 5.0
	display.tick(state)
	assert display._update_page == 0
	assert display._image.tobytes() == first.tobytes()
	assert display._image.tobytes() != last.tobytes()


def test_st7305_does_not_page_update_while_running(monkeypatch: pytest.MonkeyPatch) -> None:
	now = [1000.0]
	monkeypatch.setattr("raspberry_pi_tools.opencode_poller.display.st7305.time.monotonic", lambda: now[0])
	display = make_display()
	message = "\n\n".join(f"line {i}" for i in range(40))
	state = DisplayState(title="Demo", update_messages=[message], running=True, last_user_timestamp=1_000_000)

	display.update(state)

	now[0] += 5.1
	display.tick(state)

	assert display._update_page == 0
	assert len(display._update_pages) == 1


def test_st7305_resets_update_page_when_content_changes(monkeypatch: pytest.MonkeyPatch) -> None:
	now = [1000.0]
	monkeypatch.setattr("raspberry_pi_tools.opencode_poller.display.st7305.time.monotonic", lambda: now[0])
	display = make_display()
	message = "\n\n".join(f"line {i}" for i in range(40))
	state = DisplayState(title="Demo", update_messages=[message])

	display.update(state)
	now[0] += 5.1
	display.tick(state)
	assert display._update_page == 1

	display.update(DisplayState(title="Demo", update_messages=[message + "\nextra"]))
	assert display._update_page == 0


def test_st7305_marquee_animates_only_while_running(monkeypatch: pytest.MonkeyPatch) -> None:
	now = [1000.0]
	monkeypatch.setattr("raspberry_pi_tools.opencode_poller.display.st7305.time.monotonic", lambda: now[0])
	display = make_display()
	running = DisplayState(title="Demo", running=True, last_user_timestamp=1_000_000)
	idle = DisplayState(title="Demo")
	separator_y = MARGIN + display._line_height(display._title_font) + MARGIN

	display.update(running)
	assert all(display._image.getpixel((px, separator_y)) == BLACK for px in range(display.width))

	now[0] += 0.1
	display.tick(running)
	assert -16 < display._marquee_x < display.width
	assert any(display._image.getpixel((px, separator_y)) == WHITE for px in range(display.width))

	display._marquee_x = display.width - 1
	now[0] += 0.1
	display.tick(running)
	assert display._marquee_x == -16

	display.update(idle)
	assert all(display._image.getpixel((px, separator_y)) == BLACK for px in range(display.width))


def test_st7305_shows_page_indicator_when_idle_and_paginated(monkeypatch: pytest.MonkeyPatch) -> None:
	now = [1000.0]
	monkeypatch.setattr("raspberry_pi_tools.opencode_poller.display.st7305.time.monotonic", lambda: now[0])
	display = make_display()
	message = "\n\n".join(f"line {i}" for i in range(40))
	state = DisplayState(title="Demo", update_messages=[message])
	title_height = display._line_height(display._title_font)
	body_height = display._line_height(display._body_font)
	top_right = (display.width - 60, MARGIN + max(0, (title_height - body_height) // 2), display.width - MARGIN, MARGIN + title_height)

	display.update(state)
	assert len(display._update_pages) > 1
	before = display._image.crop(top_right).copy()
	assert before.getextrema() != (WHITE, WHITE)

	now[0] += 5.0
	display.tick(state)
	after = display._image.crop(top_right).copy()
	assert after.getextrema() != (WHITE, WHITE)
	assert after.tobytes() != before.tobytes()
