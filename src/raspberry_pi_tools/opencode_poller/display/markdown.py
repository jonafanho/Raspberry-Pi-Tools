"""Markdown parsing, layout, and drawing for the monochrome ST7305 panel.

The display is only 400x300 pixels and has no colour, so Markdown is not
converted to HTML. Instead it is parsed into a small block/inline model and
laid out as a flat list of lines. That makes it possible to measure the
content before allocating the update/reasoning areas and to trim overflowed
content with an ellipsis.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace

from PIL import ImageDraw, ImageFont

try:
	from markdown_it import MarkdownIt
	from markdown_it.tree import SyntaxTreeNode
except ImportError as e:  # pragma: no cover - depends on the optional pi extra
	raise RuntimeError("markdown-it-py is required for Markdown rendering on the ST7305 display. Install it with `pip install 'raspberry-pi-tools[pi]'`.") from e

BLACK = 0
WHITE = 255

BLOCK_GAP = 3
LIST_GAP = 1
LIST_INDENT = 8
QUOTE_INDENT = 7
CODE_INDENT = 5
TABLE_GAP = 6
TABLE_MIN_WIDTH = 18
TABLE_MAX_COLUMNS = 4
MIN_CONTENT_WIDTH = 24
BULLET = "•"

_SPACE_RE = re.compile(r"(\s+)")


@dataclass(frozen=True)
class Span:
	"""A piece of inline text with a single font and decorations."""

	text: str
	font: ImageFont.FreeTypeFont
	underline: bool = False
	strike: bool = False
	line_break: bool = False


@dataclass(frozen=True)
class MarkdownStyle:
	"""Fonts used for Markdown content."""

	regular: ImageFont.FreeTypeFont
	semibold: ImageFont.FreeTypeFont
	italic: ImageFont.FreeTypeFont
	semibold_italic: ImageFont.FreeTypeFont
	monospace: ImageFont.FreeTypeFont


@dataclass
class TextPart:
	x: int
	width: int
	spans: list[Span]
	align: str = "left"


@dataclass
class TextLine:
	parts: list[TextPart]
	height: int
	ascent: int
	bar_x: int | None = None

	@property
	def has_content(self) -> bool:
		return any(span.text for part in self.parts for span in part.spans)

	def draw(self, draw: ImageDraw.ImageDraw, x_offset: int, y: int, ellipsis: bool = False) -> None:
		if self.bar_x is not None:
			bar_x = x_offset + self.bar_x
			draw.line((bar_x, y, bar_x, y + self.height - 1), fill=BLACK)

		parts = self.parts
		if ellipsis:
			for index in range(len(parts) - 1, -1, -1):
				if any(span.text for span in parts[index].spans):
					part = parts[index]
					parts = list(parts)
					parts[index] = replace(part, spans=_ellipsize(part.spans, part.width, force=True))
					break

		for part in parts:
			if not part.spans:
				continue
			width = _spans_width(part.spans)
			x = x_offset + part.x
			if part.align == "right":
				x += part.width - width
			elif part.align == "center":
				x += (part.width - width) // 2
			_draw_spans(draw, part.spans, x, y, self.ascent)


@dataclass
class RuleLine:
	height: int
	y_offset: int
	x1: int
	x2: int

	@property
	def has_content(self) -> bool:
		return False

	def draw(self, draw: ImageDraw.ImageDraw, x_offset: int, y: int, ellipsis: bool = False) -> None:
		line_y = y + self.y_offset
		draw.line((x_offset + self.x1, line_y, x_offset + self.x2, line_y), fill=BLACK)


@dataclass
class SpacerLine:
	height: int

	@property
	def has_content(self) -> bool:
		return False

	def draw(self, draw: ImageDraw.ImageDraw, x_offset: int, y: int, ellipsis: bool = False) -> None:
		return None


LayoutLine = TextLine | RuleLine | SpacerLine


def _text_width(text: str, font: ImageFont.FreeTypeFont) -> float:
	return font.getlength(text)


def _spans_width(spans: Iterable[Span]) -> float:
	return sum(_text_width(span.text, span.font) for span in spans if not span.line_break)


def _draw_spans(draw: ImageDraw.ImageDraw, spans: Sequence[Span], x: float, y: int, ascent: int) -> None:
	pen = x
	for span in spans:
		if span.line_break or not span.text:
			continue
		span_ascent, _ = span.font.getmetrics()
		text_y = y + ascent - span_ascent
		draw.text((pen, text_y), span.text, font=span.font, fill=BLACK)
		width = _text_width(span.text, span.font)
		if span.underline:
			draw.line((pen, y + ascent + 2, pen + width, y + ascent + 2), fill=BLACK)
		if span.strike:
			draw.line((pen, text_y + span_ascent // 2, pen + width, text_y + span_ascent // 2), fill=BLACK)
		pen += width


def _ellipsize(spans: Sequence[Span], max_width: int, force: bool = False) -> list[Span]:
	"""Trim spans to ``max_width`` pixels, adding an ellipsis when needed."""
	if max_width <= 0:
		return []
	if not force and _spans_width(spans) <= max_width:
		return list(spans)

	ellipsis = "..."
	font = spans[-1].font if spans else None
	if font is None:
		return []
	ellipsis_width = _text_width(ellipsis, font)
	if ellipsis_width > max_width:
		# Extremely narrow area: keep as much of the ellipsis as possible.
		cut = len(ellipsis)
		while cut > 0 and _text_width(ellipsis[:cut], font) > max_width:
			cut -= 1
		return [Span(ellipsis[:cut], font)] if cut else []

	budget = max_width - ellipsis_width
	result: list[Span] = []
	used = 0.0
	for span in spans:
		if span.line_break or not span.text:
			continue
		text = span.text
		cut = len(text)
		while cut > 0 and _text_width(text[:cut], span.font) > budget - used:
			cut -= 1
		if cut:
			result.append(replace(span, text=text[:cut]))
			used += _text_width(text[:cut], span.font)
		if cut < len(text):
			break

	while result and not result[-1].text.strip():
		result.pop()
	if result:
		result[-1] = replace(result[-1], text=result[-1].text.rstrip())
	result.append(Span(ellipsis, font))
	return result


class MarkdownRenderer:
	"""Parse Markdown and turn it into drawable, measurable lines."""

	def __init__(self, style: MarkdownStyle) -> None:
		self.style = style
		self._markdown = MarkdownIt("gfm-like", {"html": False, "linkify": False})
		self._body_ascent, self._body_descent = style.regular.getmetrics()
		self._line_height = self._body_ascent + self._body_descent

	def line_height(self) -> int:
		return self._line_height

	def layout(self, text: str, width: int) -> list[LayoutLine]:
		if not text.strip() or width <= 0:
			return []

		tree = SyntaxTreeNode(self._markdown.parse(text))
		lines: list[LayoutLine] = []
		self._render_children(tree.children, width, lines, indent=0, bar_x=None, gap=BLOCK_GAP)

		while lines and not lines[-1].has_content:
			lines.pop()
		return lines

	def height(self, lines: Sequence[LayoutLine]) -> int:
		return sum(line.height for line in lines)

	def draw(self, draw: ImageDraw.ImageDraw, lines: Sequence[LayoutLine], x: int, y: int, width: int, max_bottom: int, clear_right: int | None = None, ellipsis: bool = True, force_ellipsis: bool = False) -> int:
		"""Draw ``lines`` at ``x``/``y`` and clip at ``max_bottom``."""
		if clear_right is None:
			clear_right = x + width

		last_drawn: tuple[LayoutLine, int] | None = None
		drew_all = True
		for index, line in enumerate(lines):
			if y + line.height > max_bottom:
				drew_all = False
				remaining = any(candidate.has_content for candidate in lines[index:])
				if ellipsis and remaining and last_drawn is not None:
					last_line, last_y = last_drawn
					draw.rectangle((0, last_y, clear_right - 1, last_y + last_line.height - 1), fill=WHITE)
					last_line.draw(draw, x, last_y, ellipsis=True)
				break
			line.draw(draw, x, y)
			if line.has_content:
				last_drawn = (line, y)
			y += line.height

		if force_ellipsis and drew_all and last_drawn is not None:
			last_line, last_y = last_drawn
			draw.rectangle((0, last_y, clear_right - 1, last_y + last_line.height - 1), fill=WHITE)
			last_line.draw(draw, x, last_y, ellipsis=True)
		return y

	def plain_text(self, text: str) -> str:
		"""Return Markdown text with inline formatting removed."""
		if not text.strip():
			return ""
		tree = SyntaxTreeNode(self._markdown.parse(text))
		chunks: list[str] = []
		block_types = {"paragraph", "heading", "blockquote", "list_item", "fence", "code_block", "table", "thead", "tbody", "tr", "th", "td"}

		def collect(node: SyntaxTreeNode) -> None:
			if node.type == "image":
				alt = node.content or str(node.attrs.get("alt") or "")
				chunks.append(f" [image: {alt}] " if alt else " [image] ")
			elif node.type in {"softbreak", "hardbreak"}:
				chunks.append(" ")
			elif node.type in {"fence", "code_block"}:
				chunks.append(f" {node.content} ")
			elif node.children:
				for child in node.children:
					collect(child)
				if node.type in block_types:
					chunks.append(" ")
			elif node.content:
				chunks.append(node.content)

		for child in tree.children:
			collect(child)
			chunks.append(" ")
		return " ".join("".join(chunks).split())

	# ------------------------------------------------------------------
	# Block layout
	# ------------------------------------------------------------------

	def _render_children(self, children: Sequence[SyntaxTreeNode], width: int, lines: list[LayoutLine], indent: int, bar_x: int | None, gap: int) -> None:
		for child in children:
			before = len(lines)
			self._render_block(child, width, lines, indent, bar_x)
			if len(lines) > before and gap:
				lines.append(SpacerLine(gap))

	def _render_block(self, node: SyntaxTreeNode, width: int, lines: list[LayoutLine], indent: int, bar_x: int | None) -> None:
		node_type = node.type

		if node_type == "paragraph":
			spans = self._inline_spans(node.children[0].children) if node.children else []
			self._paragraph(spans, width, lines, indent, bar_x)
			return

		if node_type == "heading":
			spans = self._inline_spans(node.children[0].children) if node.children else []
			self._paragraph(self._bold_spans(spans), width, lines, indent, bar_x)
			return

		if node_type in {"bullet_list", "ordered_list"}:
			self._list(node, width, lines, indent, bar_x, ordered=node_type == "ordered_list")
			return

		if node_type == "blockquote":
			self._render_children(node.children, width, lines, indent + QUOTE_INDENT, bar_x=indent, gap=LIST_GAP)
			return

		if node_type in {"fence", "code_block"}:
			self._code_block(node.content, width, lines, indent, bar_x)
			return

		if node_type == "table":
			self._table(node, width, lines, indent, bar_x)
			return

		if node_type == "hr":
			lines.append(RuleLine(height=2 * BLOCK_GAP + 1, y_offset=BLOCK_GAP, x1=0, x2=width))
			return

		if node_type in {"html_block", "html_inline"}:
			return

		if node.children:
			self._render_children(node.children, width, lines, indent, bar_x, gap=LIST_GAP)

	def _paragraph(self, spans: Sequence[Span], width: int, lines: list[LayoutLine], indent: int, bar_x: int | None) -> None:
		indent = min(indent, max(0, width - MIN_CONTENT_WIDTH))
		max_width = max(1, width - indent)
		for wrapped in self._wrap(spans, max_width):
			lines.append(TextLine([TextPart(indent, max_width, wrapped)], self._line_height, self._body_ascent, bar_x))

	def _list(self, node: SyntaxTreeNode, width: int, lines: list[LayoutLine], indent: int, bar_x: int | None, ordered: bool) -> None:
		items = [child for child in node.children if child.type == "list_item"]
		for index, item in enumerate(items, start=1):
			marker = f"{index}." if ordered else BULLET
			self._list_item(item, marker, width, lines, indent, bar_x)
			if index < len(items) and (not lines or lines[-1].has_content):
				lines.append(SpacerLine(LIST_GAP))

	def _list_item(self, item: SyntaxTreeNode, marker: str, width: int, lines: list[LayoutLine], indent: int, bar_x: int | None) -> None:
		children = list(item.children)
		marker_font = self.style.semibold
		indent = min(indent, max(0, width - MIN_CONTENT_WIDTH))

		first = children[0] if children else None
		if first is not None and first.type == "paragraph":
			spans = self._inline_spans(first.children[0].children) if first.children else []
			spans, marker = self._task_marker(spans, marker)
			child_indent = self._marker_indent(indent, marker, width)
			wrapped = self._wrap(spans, max(1, width - child_indent))
			if wrapped:
				first_line = [Span(f"{marker} ", marker_font), *wrapped[0]]
				lines.append(TextLine([TextPart(indent, width - indent, first_line)], self._line_height, self._body_ascent, bar_x))
				for continuation in wrapped[1:]:
					lines.append(TextLine([TextPart(child_indent, width - child_indent, continuation)], self._line_height, self._body_ascent, bar_x))
			else:
				lines.append(TextLine([TextPart(indent, width - indent, [Span(marker, marker_font)])], self._line_height, self._body_ascent, bar_x))
			children = children[1:]
		else:
			child_indent = self._marker_indent(indent, marker, width)
			lines.append(TextLine([TextPart(indent, width - indent, [Span(marker, marker_font)])], self._line_height, self._body_ascent, bar_x))

		if children:
			self._render_children(children, width, lines, child_indent, bar_x, gap=LIST_GAP)

	def _marker_indent(self, indent: int, marker: str, width: int) -> int:
		marker_font = self.style.semibold
		marker_width = int(_text_width(f"{marker} ", marker_font))
		gap = max(LIST_INDENT, marker_width)
		return min(indent + gap, max(marker_width, width - MIN_CONTENT_WIDTH))

	@staticmethod
	def _task_marker(spans: Sequence[Span], marker: str) -> tuple[list[Span], str]:
		text = "".join(span.text for span in spans)
		if not text.lower().startswith(("[x]", "[ ]")):
			return list(spans), marker
		prefix = text[:3]
		remaining = 3
		result: list[Span] = []
		for span in spans:
			if remaining <= 0:
				result.append(span)
				continue
			text = span.text
			if len(text) <= remaining:
				remaining -= len(text)
				continue
			result.append(replace(span, text=text[remaining:]))
			remaining = 0
		while result and not result[0].text:
			result.pop(0)
		if result:
			result[0] = replace(result[0], text=result[0].text.lstrip())
		return result, prefix.upper()

	def _code_block(self, content: str, width: int, lines: list[LayoutLine], indent: int, bar_x: int | None) -> None:
		indent = min(indent, max(0, width - MIN_CONTENT_WIDTH))
		code_indent = indent + CODE_INDENT
		max_width = max(1, width - code_indent)
		source = content.rstrip("\n").splitlines() or [""]
		for source_line in source:
			text = source_line.expandtabs(4)
			span = Span(text, self.style.monospace)
			if _text_width(text, self.style.monospace) > max_width:
				ellipsis_spans = _ellipsize([span], max_width)
			else:
				ellipsis_spans = [span]
			lines.append(TextLine([TextPart(code_indent, max_width, ellipsis_spans)], self._line_height, self._body_ascent, bar_x if bar_x is not None else indent))

	# ------------------------------------------------------------------
	# Tables
	# ------------------------------------------------------------------

	def _table(self, node: SyntaxTreeNode, width: int, lines: list[LayoutLine], indent: int, bar_x: int | None) -> None:
		header_rows: list[list[SyntaxTreeNode]] = []
		body_rows: list[list[SyntaxTreeNode]] = []
		for section in node.children:
			if section.type == "thead":
				header_rows = [row.children for row in section.children if row.type == "tr"]
			elif section.type == "tbody":
				body_rows = [row.children for row in section.children if row.type == "tr"]

		rows = header_rows + body_rows
		if not rows:
			return

		column_count = max(len(row) for row in rows)
		if column_count == 0:
			return

		cell_spans: list[list[list[Span]]] = []
		cell_align: list[list[str]] = []
		natural = [TABLE_MIN_WIDTH] * column_count
		for row in rows:
			row_spans: list[list[Span]] = []
			row_align: list[str] = []
			for column in range(column_count):
				if column < len(row):
					cell = row[column]
					spans = self._inline_spans(cell.children[0].children) if cell.children else []
					row_spans.append(spans)
					row_align.append(self._cell_alignment(cell))
					natural[column] = max(natural[column], int(_spans_width(spans)) + 2)
				else:
					row_spans.append([])
					row_align.append("left")
			cell_spans.append(row_spans)
			cell_align.append(row_align)

		available = width - indent - TABLE_GAP * (column_count - 1)
		widths = self._column_widths(natural, available)
		if widths is None or column_count > TABLE_MAX_COLUMNS:
			self._stacked_table(cell_spans, header_rows, width, lines, indent, bar_x)
			return

		x_positions: list[int] = []
		x = indent
		for column_width in widths:
			x_positions.append(x)
			x += column_width + TABLE_GAP

		header_count = len(header_rows)
		for row_index, row in enumerate(cell_spans):
			wrapped = [self._wrap(row[column], max(1, widths[column])) for column in range(column_count)]
			line_count = max(1, max(len(cell_lines) for cell_lines in wrapped))
			if row_index < header_count:
				wrapped = [[self._bold_spans(line) for line in cell_lines] for cell_lines in wrapped]
			for line_index in range(line_count):
				parts: list[TextPart] = []
				for column in range(column_count):
					if line_index < len(wrapped[column]):
						parts.append(TextPart(x_positions[column], widths[column], wrapped[column][line_index], cell_align[row_index][column]))
				if parts:
					lines.append(TextLine(parts, self._line_height, self._body_ascent, bar_x))
			if row_index + 1 == header_count:
				lines.append(RuleLine(height=LIST_GAP + 1 + LIST_GAP, y_offset=LIST_GAP, x1=0, x2=width))

	@staticmethod
	def _cell_alignment(cell: SyntaxTreeNode) -> str:
		style = str(cell.attrs.get("style") or "")
		if "right" in style:
			return "right"
		if "center" in style:
			return "center"
		return "left"

	def _column_widths(self, natural: Sequence[int], available: int) -> list[int] | None:
		if available < len(natural) * TABLE_MIN_WIDTH:
			return None
		total = sum(max(width, TABLE_MIN_WIDTH) for width in natural)
		if total <= available:
			extra = available - total
			widths = [max(width, TABLE_MIN_WIDTH) for width in natural]
			for index in range(len(widths)):
				widths[index] += int(extra * widths[index] / total)
			widths[-1] += available - sum(widths)
			return widths

		widths = [max(TABLE_MIN_WIDTH, int(available * width / total)) for width in natural]
		while sum(widths) > available:
			index = max(range(len(widths)), key=lambda candidate: widths[candidate])
			if widths[index] <= TABLE_MIN_WIDTH:
				return None
			widths[index] -= 1
		widths[-1] += available - sum(widths)
		return widths

	def _stacked_table(self, cell_spans: Sequence[Sequence[list[Span]]], header_rows: Sequence[list[SyntaxTreeNode]], width: int, lines: list[LayoutLine], indent: int, bar_x: int | None) -> None:
		header = cell_spans[0] if header_rows else None
		start = len(header_rows)

		if header is not None:
			header_line: list[Span] = []
			for spans in header:
				if not any(span.text for span in spans):
					continue
				if header_line:
					header_line.append(Span(" | ", self.style.regular))
				header_line.extend(self._bold_spans(spans))
			if header_line:
				self._paragraph(header_line, width, lines, indent, bar_x)
				lines.append(SpacerLine(LIST_GAP))

		for row_index in range(start, len(cell_spans)):
			row_line: list[Span] = []
			for spans in cell_spans[row_index]:
				if not any(span.text for span in spans):
					continue
				if row_line:
					row_line.append(Span(" | ", self.style.regular))
				row_line.extend(spans)
			if row_line:
				self._paragraph(row_line, width, lines, indent, bar_x)
			if row_index + 1 < len(cell_spans):
				lines.append(SpacerLine(LIST_GAP))

	# ------------------------------------------------------------------
	# Inline spans and wrapping
	# ------------------------------------------------------------------

	def _inline_spans(self, children: Sequence[SyntaxTreeNode], bold: bool = False, italic: bool = False, underline: bool = False, strike: bool = False) -> list[Span]:
		spans: list[Span] = []
		for child in children:
			node_type = child.type
			if node_type == "text":
				spans.append(Span(child.content, self._font(bold, italic), underline, strike))
			elif node_type == "code_inline":
				spans.append(Span(child.content, self.style.monospace, underline, strike))
			elif node_type == "strong":
				spans.extend(self._inline_spans(child.children, True, italic, underline, strike))
			elif node_type == "em":
				spans.extend(self._inline_spans(child.children, bold, True, underline, strike))
			elif node_type == "s":
				spans.extend(self._inline_spans(child.children, bold, italic, underline, True))
			elif node_type == "link":
				spans.extend(self._inline_spans(child.children, bold, italic, True, strike))
			elif node_type == "softbreak":
				spans.append(Span(" ", self._font(bold, italic), underline, strike))
			elif node_type == "hardbreak":
				spans.append(Span("", self._font(bold, italic), underline, strike, line_break=True))
			elif node_type == "image":
				alt = child.content or str(child.attrs.get("alt") or "")
				spans.append(Span(f"[image: {alt}]" if alt else "[image]", self.style.italic, underline, strike))
			elif node_type == "html_inline":
				if child.content:
					spans.append(Span(child.content, self._font(bold, italic), underline, strike))
			elif child.children:
				spans.extend(self._inline_spans(child.children, bold, italic, underline, strike))
			elif child.content:
				spans.append(Span(child.content, self._font(bold, italic), underline, strike))
		return spans

	def _font(self, bold: bool, italic: bool) -> ImageFont.FreeTypeFont:
		if bold and italic:
			return self.style.semibold_italic
		if bold:
			return self.style.semibold
		if italic:
			return self.style.italic
		return self.style.regular

	def _bold_spans(self, spans: Sequence[Span]) -> list[Span]:
		mapping = {
			self.style.regular: self.style.semibold,
			self.style.italic: self.style.semibold_italic,
		}
		return [replace(span, font=mapping.get(span.font, span.font)) for span in spans]

	def _wrap(self, spans: Sequence[Span], max_width: int) -> list[list[Span]]:
		words = self._words(spans)
		lines: list[list[Span]] = []
		line: list[Span] = []
		line_width = 0.0
		space_width = _text_width(" ", self.style.regular)

		for word in words:
			if any(span.line_break for span in word.spans):
				if line:
					lines.append(line)
					line = []
					line_width = 0.0
				continue

			word_width = _spans_width(word.spans)
			prefix = space_width if line and word.space_before else 0.0
			if line and line_width + prefix + word_width > max_width:
				lines.append(line)
				line = []
				line_width = 0.0
				prefix = 0.0

			if prefix:
				line.append(Span(" ", self.style.regular))
				line_width += prefix

			remaining = max_width - line_width
			if word_width <= remaining:
				line.extend(word.spans)
				line_width += word_width
				continue

			chunks = self._split_word(word.spans, max_width)
			for index, chunk in enumerate(chunks):
				chunk_width = _spans_width(chunk)
				if index == 0 and chunk_width <= remaining:
					line.extend(chunk)
					line_width += chunk_width
				else:
					if line:
						lines.append(line)
					line = list(chunk)
					line_width = chunk_width

		if line:
			lines.append(line)
		if not lines:
			lines.append([])
		return lines

	def _words(self, spans: Sequence[Span]) -> list[_Word]:
		words: list[_Word] = []
		current: list[Span] = []
		pending_space = False
		space_before = False

		for span in spans:
			if span.line_break:
				if current:
					words.append(_Word(current, space_before))
					current = []
					space_before = False
				words.append(_Word([span], False))
				pending_space = False
				continue

			for piece in _SPACE_RE.split(span.text):
				if not piece:
					continue
				if piece.isspace():
					if current:
						words.append(_Word(current, space_before))
						current = []
						space_before = False
					pending_space = True
				else:
					if not current:
						space_before = pending_space
						pending_space = False
					current.append(replace(span, text=piece))

		if current:
			words.append(_Word(current, space_before))
		return words

	def _split_word(self, spans: Sequence[Span], max_width: int) -> list[list[Span]]:
		chunks: list[list[Span]] = []
		current: list[Span] = []
		width = 0.0

		for span in spans:
			text = span.text
			while text:
				remaining = max_width - width
				if remaining <= 0:
					chunks.append(current)
					current = []
					width = 0.0
					continue

				cut = len(text)
				while cut > 0 and _text_width(text[:cut], span.font) > remaining:
					cut -= 1
				if cut == 0:
					if current:
						chunks.append(current)
						current = []
						width = 0.0
						continue
					cut = 1
				piece = text[:cut]
				current.append(replace(span, text=piece))
				width += _text_width(piece, span.font)
				text = text[cut:]
				if text:
					chunks.append(current)
					current = []
					width = 0.0

		if current:
			chunks.append(current)
		return chunks or [[]]


@dataclass
class _Word:
	spans: list[Span]
	space_before: bool
