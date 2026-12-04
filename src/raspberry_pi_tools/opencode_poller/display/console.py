"""Console implementation of the display contract."""

from __future__ import annotations

from .base import Display, DisplayState, format_counts


class ConsoleDisplay(Display):
	def update(self, state: DisplayState) -> None:
		self._clear_console()
		print(f"{state.title}*" if state.running else state.title)

		sections: list[list[str]] = []
		if state.update_messages:
			sections.append(state.update_messages)
		if state.reasoning_messages:
			sections.append(state.reasoning_messages)
		summary = format_counts(state.tool_counts)
		if summary:
			sections.append([summary])

		for section in sections:
			print("-----")
			for line in section:
				print(line)

	@staticmethod
	def _clear_console() -> None:
		# ANSI clear-screen + cursor-home avoids spawning a subprocess per update.
		print("\033[2J\033[H", end="", flush=True)
