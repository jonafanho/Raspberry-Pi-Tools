"""Drive a GPIO pin while DeepSeek peak hours are active in Hong Kong."""

from __future__ import annotations

import logging
import time
from collections.abc import Mapping
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import requests

from .._gpio import load_gpio

GPIO_PIN = 4
TIMEZONE = "Asia/Hong_Kong"
API_TIMEOUT_SECONDS = 10
PEAK_WINDOWS = ((9, 12), (14, 18))
HOLIDAY_API_URL = "https://holiday.ailcc.com/api/holiday/year/{year}/"
HOLIDAY_RETRY_SECONDS = 600

LOGGER = logging.getLogger(__name__)


def is_peak_time(now: datetime, holidays: Mapping[str, Any]) -> bool:
	"""Return whether ``now`` falls in a weekday peak window that is not a holiday."""
	if now.weekday() >= 5:
		return False

	if not any(start <= now.hour < end for start, end in PEAK_WINDOWS):
		return False

	day_info = holidays.get(now.strftime("%Y-%m-%d")) or holidays.get(now.strftime("%m-%d"))
	return not (isinstance(day_info, dict) and day_info.get("holiday") is True)


class DeepSeekPeakHours:
	def __init__(self, gpio: Any | None = None) -> None:
		self.gpio = gpio if gpio is not None else load_gpio()
		self.timezone = ZoneInfo(TIMEZONE)
		self.cached_year: int | None = None
		self.holiday_cache: dict[str, Any] = {}
		self.next_fetch_at = 0.0
		self.last_state: bool | None = None

		self.gpio.setwarnings(False)
		self.gpio.setmode(self.gpio.BCM)
		self.gpio.setup(GPIO_PIN, self.gpio.OUT)

	def fetch_holidays(self, year: int) -> Mapping[str, Any]:
		"""Fetch (and cache) the holiday calendar for ``year``.

		Failed requests are retried at most every ``HOLIDAY_RETRY_SECONDS`` so an
		unreachable API does not cause a request on every polling cycle.
		"""
		if self.cached_year == year:
			return self.holiday_cache

		if time.monotonic() < self.next_fetch_at:
			return self.holiday_cache

		self.holiday_cache = {}
		holidays = self._download_holidays(year)
		if holidays is None:
			self.next_fetch_at = time.monotonic() + HOLIDAY_RETRY_SECONDS
			return self.holiday_cache

		self.holiday_cache = holidays
		self.cached_year = year
		self.next_fetch_at = 0.0
		LOGGER.info("Loaded %s holidays for %s", len(holidays), year)
		return self.holiday_cache

	@staticmethod
	def _download_holidays(year: int) -> dict[str, Any] | None:
		url = HOLIDAY_API_URL.format(year=year)
		LOGGER.info("Fetching holiday data for %s", year)

		try:
			response = requests.get(url, timeout=API_TIMEOUT_SECONDS)
			response.raise_for_status()
			payload = response.json()
			if not isinstance(payload, dict) or payload.get("code") != 0:
				raise ValueError(f"unexpected holiday API response: {payload!r}")
			holidays = payload.get("holiday")
			if not isinstance(holidays, dict):
				raise ValueError(f"unexpected holiday API response: {payload!r}")
		except (requests.RequestException, ValueError) as e:
			LOGGER.warning("Failed to fetch holiday data for %s: %s", year, e)
			return None
		return holidays

	def check_is_peak(self) -> bool:
		now = datetime.now(self.timezone)
		return is_peak_time(now, self.fetch_holidays(now.year))

	def update_state(self) -> bool:
		is_peak = self.check_is_peak()
		self.gpio.output(GPIO_PIN, is_peak)

		if is_peak != self.last_state:
			LOGGER.info("Peak hours: %s", is_peak)
			self.last_state = is_peak

		return is_peak

	def run(self) -> None:
		try:
			while True:
				self.update_state()
				# Wake up on the next wall-clock minute instead of drifting.
				time.sleep(60 - (time.time() % 60))
		except KeyboardInterrupt:
			LOGGER.info("Stopping...")
		finally:
			self.gpio.cleanup()
