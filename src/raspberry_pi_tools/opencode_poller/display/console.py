"""Console implementation of the display contract."""

from __future__ import annotations

import os
from collections.abc import Mapping

from .base import Display, DisplayState


class ConsoleDisplay(Display):
	def update(self, state: DisplayState) -> None:
		self._clear_console()
		print(f"{state.title}\n")
		for message in state.messages:
			print(f"{message}\n")
		summary = self._format_counts(state.tool_counts)
		if summary:
			print(f"{summary}\n")

	@staticmethod
	def _clear_console() -> None:
		os.system("cls" if os.name == "nt" else "clear")

	@staticmethod
	def _format_counts(tool_counts: Mapping[str, int]) -> str:
		return " ".join(f"({key.replace('_', ' ').title()} x{value})" for key, value in tool_counts.items() if value > 0)
