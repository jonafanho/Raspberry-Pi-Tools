from raspberry_pi_tools._gpio import SimulatedGPIO
from raspberry_pi_tools.opencode_poller.display import DisplayState
from raspberry_pi_tools.opencode_poller.display.markdown import Span, TextLine, _ellipsize
from raspberry_pi_tools.opencode_poller.display.st7305 import BODY_SIZE, ST7305Display


def make_display() -> ST7305Display:
	return ST7305Display(gpio=SimulatedGPIO(), spi_bus=None)


def text_lines(layout: list) -> list[TextLine]:
	return [line for line in layout if isinstance(line, TextLine)]


def spans(layout: list) -> list:
	return [span for line in text_lines(layout) for part in line.parts for span in part.spans]


def font_names(layout: list) -> set[tuple[str, str]]:
	return {span.font.getname() for span in spans(layout)}


def test_markdown_inline_styles_use_distinct_fonts() -> None:
	display = make_display()
	layout = display._markdown.layout("**bold** *italic* `code`", 300)

	names = font_names(layout)
	assert ("Inter", "SemiBold") in names
	assert ("Inter", "Italic") in names
	assert ("JetBrains Mono", "Regular") in names


def test_markdown_headings_use_the_body_size_in_semibold() -> None:
	display = make_display()
	layout = display._markdown.layout("# Heading", 300)

	heading = next(span for span in spans(layout) if span.text == "Heading")
	assert heading.font.getname() == ("Inter", "SemiBold")
	assert heading.font.size == BODY_SIZE


def test_markdown_code_blocks_use_monospace_and_a_bar() -> None:
	display = make_display()
	layout = display._markdown.layout("```\nprint(1)\n```", 300)

	assert ("JetBrains Mono", "Regular") in font_names(layout)
	assert any(line.bar_x is not None for line in text_lines(layout))


def test_markdown_quotes_have_a_left_bar() -> None:
	display = make_display()
	layout = display._markdown.layout("> quoted", 300)

	first = text_lines(layout)[0]
	assert first.bar_x == 0
	assert first.parts[0].x == 7


def test_markdown_list_markers() -> None:
	display = make_display()

	bullets = display._markdown.layout("- one\n- two", 300)
	ordered = display._markdown.layout("1. one\n2. two", 300)
	counted = display._markdown.layout("3. three\n4. four", 300)
	nested = display._markdown.layout("- one\n  - nested", 300)

	assert text_lines(bullets)[0].parts[0].spans[0].text == "• "
	assert text_lines(ordered)[0].parts[0].spans[0].text == "1. "
	assert [line.parts[0].spans[0].text for line in text_lines(counted)] == ["3. ", "4. "]
	nested_line = next(line for line in text_lines(nested) if any(span.text == "nested" for part in line.parts for span in part.spans))
	assert nested_line.parts[0].x > text_lines(nested)[0].parts[0].x


def test_markdown_table_fits_inside_the_width() -> None:
	display = make_display()
	layout = display._markdown.layout("| Tool | Count |\n|:--|--:|\n| read | 2 |\n| edit | 1 |", 300)

	rows = [line for line in text_lines(layout) if len(line.parts) > 1]
	assert rows
	assert rows[0].parts[0].spans[0].font.getname() == ("Inter", "SemiBold")
	assert all(part.x + part.width <= 300 for line in rows for part in line.parts)


def test_markdown_wide_tables_fall_back_to_stacked_rows() -> None:
	display = make_display()
	layout = display._markdown.layout("| A | B | C | D | E | F |\n|--|--|--|--|--|--|\n| 1 | 2 | 3 | 4 | 5 | 6 |", 300)

	rows = [line for line in text_lines(layout) if len(line.parts) > 1]
	assert rows == []


def test_markdown_plain_text_removes_inline_formatting() -> None:
	display = make_display()

	assert display._markdown.plain_text("**bold** *italic* `code`") == "bold italic code"
	assert display._markdown.plain_text("one\n\ntwo") == "one two"


def test_markdown_links_are_underlined() -> None:
	display = make_display()
	layout = display._markdown.layout("[link](https://example.com)", 300)

	link = next(span for span in spans(layout) if span.text == "link")
	assert link.underline is True


def test_markdown_force_ellipsis_marks_an_otherwise_fitting_line() -> None:
	display = make_display()
	renderer = display._markdown

	result = _ellipsize([Span("short", renderer.style.regular)], 100, force=True)

	assert "".join(span.text for span in result).endswith("...")


def test_st7305_renders_markdown_messages() -> None:
	display = make_display()
	message = "## Heading\n\n**bold** and *italic* and `code`\n\n- one\n- two\n\n> quote\n\n```python\nprint(1)\n```\n\n| A | B |\n|--|--|\n| 1 | 2 |"

	display._render(DisplayState(title="Demo", update_messages=[message], reasoning_messages=["**thinking**"], tool_counts={"read_file": 1}))

	assert display._image.getextrema() == (0, 255)
	assert any(value != 0xFF for value in display._pack())
