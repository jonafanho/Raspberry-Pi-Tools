from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
import requests

from raspberry_pi_tools.deepseek_peak_hours.service import DeepSeekPeakHours, is_peak_time

TIMEZONE = ZoneInfo("Asia/Hong_Kong")
WEDNESDAY = (2026, 12, 2)
SATURDAY = (2026, 12, 5)
SUNDAY = (2026, 12, 6)


def at(day: tuple[int, int, int], hour: int, minute: int = 0) -> datetime:
	return datetime(*day, hour, minute, tzinfo=TIMEZONE)


@pytest.mark.parametrize(
	("hour", "minute", "expected"),
	[
		(8, 59, False),
		(9, 0, True),
		(11, 59, True),
		(12, 0, False),
		(13, 59, False),
		(14, 0, True),
		(17, 59, True),
		(18, 0, False),
		(23, 0, False),
	],
)
def test_peak_windows_on_a_weekday(hour: int, minute: int, expected: bool) -> None:
	assert is_peak_time(at(WEDNESDAY, hour, minute), {}) is expected


@pytest.mark.parametrize("day", [SATURDAY, SUNDAY])
def test_weekends_are_off_peak(day: tuple[int, int, int]) -> None:
	assert is_peak_time(at(day, 10), {}) is False


def test_full_date_holiday_is_off_peak() -> None:
	assert is_peak_time(at(WEDNESDAY, 10), {"2026-12-02": {"holiday": True}}) is False


def test_month_day_holiday_is_off_peak() -> None:
	assert is_peak_time(at(WEDNESDAY, 10), {"12-02": {"holiday": True}}) is False


def test_non_holiday_remains_peak() -> None:
	assert is_peak_time(at(WEDNESDAY, 10), {"2026-12-02": {"holiday": False}}) is True


def test_unexpected_holiday_payload_is_ignored() -> None:
	assert is_peak_time(at(WEDNESDAY, 10), {"2026-12-02": "not-a-dict"}) is True


class FakeGPIO:
	BCM = "BCM"
	OUT = "OUT"

	# noinspection bad-return
	def __init__(self) -> None:
		self.outputs: list[tuple[int, bool]] = []
		self.cleaned_up = False

	def setwarnings(self, enabled: bool) -> None:
		pass

	def setmode(self, mode: str) -> None:
		pass

	def setup(self, pin: int, mode: str) -> None:
		pass

	def output(self, pin: int, value: bool) -> None:
		self.outputs.append((pin, value))

	def cleanup(self) -> None:
		self.cleaned_up = True


class FakeResponse:
	# noinspection bad-return
	def __init__(self, payload: object) -> None:
		self.payload = payload

	def raise_for_status(self) -> None:
		pass

	def json(self) -> object:
		return self.payload


def test_holidays_are_fetched_once_per_year(monkeypatch: pytest.MonkeyPatch) -> None:
	requests_made = 0

	def fake_get(url: str, timeout: float) -> FakeResponse:
		nonlocal requests_made
		requests_made += 1
		return FakeResponse({"code": 0, "holiday": {"2026-12-02": {"holiday": True}}})

	monkeypatch.setattr(requests, "get", fake_get)
	tool = DeepSeekPeakHours(gpio=FakeGPIO())

	assert tool.fetch_holidays(2026) == {"2026-12-02": {"holiday": True}}
	assert tool.fetch_holidays(2026) == {"2026-12-02": {"holiday": True}}
	assert requests_made == 1


def test_failed_holiday_fetch_is_retried_later(monkeypatch: pytest.MonkeyPatch) -> None:
	requests_made = 0

	def fake_get(url: str, timeout: float) -> FakeResponse:
		nonlocal requests_made
		requests_made += 1
		raise requests.ConnectionError("offline")

	monkeypatch.setattr(requests, "get", fake_get)
	tool = DeepSeekPeakHours(gpio=FakeGPIO())

	assert tool.fetch_holidays(2026) == {}
	assert tool.fetch_holidays(2026) == {}
	assert requests_made == 1


def test_unexpected_holiday_response_is_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
	monkeypatch.setattr(requests, "get", lambda url, timeout: FakeResponse(["not", "a", "mapping"]))
	tool = DeepSeekPeakHours(gpio=FakeGPIO())

	assert tool.fetch_holidays(2026) == {}
