"""Command-line entry point for the DeepSeek peak-hours indicator."""

from __future__ import annotations

import logging

from .service import DeepSeekPeakHours

LOGGER = logging.getLogger(__name__)


def main() -> None:
	logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
	try:
		DeepSeekPeakHours().run()
	except RuntimeError as e:
		LOGGER.error("%s", e)
		raise SystemExit(1) from e


if __name__ == "__main__":
	main()
