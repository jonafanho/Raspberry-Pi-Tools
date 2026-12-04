"""Display contract shared by all output implementations."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass, field


@dataclass(frozen=True)
class DisplayState:
	"""Everything a display needs in order to render the current poll result."""

	title: str
	update_messages: list[str] = field(default_factory=list)
	reasoning_messages: list[str] = field(default_factory=list)
	tool_counts: Mapping[str, int] = field(default_factory=dict)
	running: bool = False
	last_user_timestamp: int | None = None


def format_counts(tool_counts: Mapping[str, int]) -> str:
	"""Format the non-zero tool counts as a one-line summary."""
	return " ".join(f"({key.replace('_', ' ').title()} x{value})" for key, value in tool_counts.items() if value > 0)


class Display(ABC):
	"""Abstract output device.

	Implementations live in sibling modules (for example ``console`` or
	``st7305``) and decide both how to talk to the hardware and how to lay out
	the text. The poller only calls :meth:`update` when the state changes.
	"""

	@abstractmethod
	def update(self, state: DisplayState) -> None:
		"""Render ``state`` to the device."""

	def tick(self, state: DisplayState | None) -> None:
		"""Refresh time-based output without requiring a new poll result."""
		return None

	def close(self) -> None:
		"""Release hardware resources. The default implementation does nothing."""
		return None
