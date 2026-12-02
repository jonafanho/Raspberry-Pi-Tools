from collections import Counter

import pytest

from raspberry_pi_tools.opencode_poller.display import ConsoleDisplay, Display, DisplayState


def test_format_counts() -> None:
	assert ConsoleDisplay._format_counts(Counter({"read_file": 2, "bash": 1})) == "(Read File x2) (Bash x1)"


def test_format_counts_skips_zero_values() -> None:
	assert ConsoleDisplay._format_counts({"bash": 0}) == ""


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


def test_hardware_display_module_is_importable_without_gpio() -> None:
	from raspberry_pi_tools.opencode_poller.display.st7920 import ST7920Display

	assert issubclass(ST7920Display, Display)
