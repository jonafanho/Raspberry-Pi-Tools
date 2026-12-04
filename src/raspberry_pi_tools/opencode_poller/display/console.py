"""Console implementation of the display contract."""

from __future__ import annotations

import os

from .base import Display, DisplayState, format_counts


class ConsoleDisplay(Display):
	def update(self, state: DisplayState) -> None:
		self._clear_console()
		print(f"{state.title}\n")
		for message in state.messages:
			print(f"{message}\n")
		summary = format_counts(state.tool_counts)
		if summary:
			print(f"{summary}\n")

	@staticmethod
	def _clear_console() -> None:
		os.system("cls" if os.name == "nt" else "clear")
