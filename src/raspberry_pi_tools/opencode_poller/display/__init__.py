"""Display contract and built-in display implementations.

Hardware implementations are intentionally not imported here so that the
console display stays usable on machines without GPIO support. Import them
directly instead::

	from raspberry_pi_tools.opencode_poller.display.st7920 import ST7920Display
"""

from .base import Display, DisplayState
from .console import ConsoleDisplay

__all__ = ["ConsoleDisplay", "Display", "DisplayState"]
