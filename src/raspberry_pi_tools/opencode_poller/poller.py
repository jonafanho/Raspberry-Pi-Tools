"""Poll a local OpenCode server and publish state to a display."""

from __future__ import annotations

import os
import sys
import threading
import time
from collections import Counter
from collections.abc import Iterator
from typing import Any

import requests

from .display import ConsoleDisplay, Display, DisplayState

DEFAULT_BASE_URL = "http://localhost:4096"
DEFAULT_POLLING_INTERVAL = 1.0
DEFAULT_REQUEST_TIMEOUT = 5.0
DEFAULT_MESSAGE_LIMIT = 3
API_PREFIX = "/api"
DISPLAY_TICK_INTERVAL = 0.05
_TOOL_PART_TYPES = frozenset({"tool", "tool_use", "tool_call"})
_NON_TOOL_PART_TYPES = frozenset({"text", "reasoning"})


class OpenCodePoller:
	def __init__(self, base_url: str = DEFAULT_BASE_URL, polling_interval: float = DEFAULT_POLLING_INTERVAL, request_timeout: float = DEFAULT_REQUEST_TIMEOUT, display: Display | None = None, message_limit: int = DEFAULT_MESSAGE_LIMIT, skip: int = 0) -> None:
		if polling_interval <= 0:
			raise ValueError("polling_interval must be greater than zero")
		if request_timeout <= 0:
			raise ValueError("request_timeout must be greater than zero")

		self.base_url = base_url.rstrip("/")
		self.polling_interval = polling_interval
		self.request_timeout = request_timeout
		self.display = display if display is not None else ConsoleDisplay()
		self.message_limit = max(0, message_limit)
		self.skip = max(0, skip)
		self.last_state: DisplayState | None = None
		self.session = requests.Session()
		self.session.auth = self._get_authentication()
		self._lock = threading.Lock()
		self._pending_state: DisplayState | None = None
		self._poll_error: Exception | None = None

	@staticmethod
	def _get_authentication() -> tuple[str, str] | None:
		# Do not use USERNAME: that is a standard Windows environment variable and
		# would silently send the local account name as the API username.
		username = os.getenv("OPENCODE_USERNAME") or "opencode"
		password = os.getenv("OPENCODE_PASSWORD") or os.getenv("PASSWORD")
		return (username, password) if password else None

	def _get_json(self, path: str, **params: Any) -> Any:
		response = self.session.get(f"{self.base_url}{API_PREFIX}{path}", params=params or None, timeout=self.request_timeout)
		response.raise_for_status()
		return response.json()

	@staticmethod
	def _message_timestamp(message: dict[str, Any]) -> int | None:
		time_data = message.get("time")
		if isinstance(time_data, dict):
			created = time_data.get("created")
			if isinstance(created, (int, float)):
				return int(created)
		if isinstance(time_data, (int, float)):
			return int(time_data)
		created = message.get("created")
		if isinstance(created, (int, float)):
			return int(created)
		return None

	def fetch_first_session(self) -> tuple[str, str] | None:
		try:
			payload = self._get_json("/session")
		except requests.RequestException as e:
			print(f"Error fetching sessions: {e}", file=sys.stderr)
			return None

		sessions = payload.get("data", payload) if isinstance(payload, dict) else payload
		if not isinstance(sessions, list):
			return None

		for session in sessions:
			if isinstance(session, dict) and session.get("id"):
				session_id = str(session["id"])
				return session_id, str(session.get("title") or session_id)
		return None

	@staticmethod
	def _message_parts(message: dict[str, Any]) -> list[Any]:
		# OpenCode returns parts as "content"; older payloads used "parts".
		for key in ("content", "parts"):
			parts = message.get(key)
			if isinstance(parts, list):
				return parts
		return []

	@classmethod
	def _part_texts(cls, message: dict[str, Any], part_type: str) -> Iterator[str]:
		"""Yield the non-empty texts of ``part_type`` parts, newest first."""
		for part in reversed(cls._message_parts(message)):
			if not isinstance(part, dict) or part.get("type") != part_type:
				continue
			text = part.get("text")
			if isinstance(text, str) and text.strip():
				yield text.strip()

	@classmethod
	def _extract_text(cls, message: dict[str, Any]) -> str | None:
		text = next(cls._part_texts(message, "text"), None)
		if text is not None:
			return text

		direct_text = message.get("text")
		if isinstance(direct_text, str) and direct_text.strip():
			return direct_text.strip()
		return None

	@classmethod
	def _extract_reasoning(cls, message: dict[str, Any]) -> list[str]:
		return list(cls._part_texts(message, "reasoning"))

	@classmethod
	def _tally_tools(cls, message: dict[str, Any], tool_counts: Counter[str]) -> None:
		for part in cls._message_parts(message):
			if not isinstance(part, dict):
				continue

			# Text/reasoning parts also have a "type"; only count actual tool parts.
			part_type = part.get("type")
			if part_type in _NON_TOOL_PART_TYPES:
				continue

			tool_name = part.get("tool") or part.get("name")
			if not tool_name and part_type in _TOOL_PART_TYPES:
				tool_name = part_type
			if tool_name:
				tool_counts[str(tool_name).lower()] += 1

	@staticmethod
	def _next_cursor(payload: Any) -> str | None:
		"""Return the next page cursor from a message response, if there is one."""
		if not isinstance(payload, dict):
			return None

		cursor = payload.get("cursor")
		if isinstance(cursor, str):
			return cursor.strip() or None
		if isinstance(cursor, dict):
			next_cursor = cursor.get("next")
			return str(next_cursor) if next_cursor else None
		return None

	def fetch_state(self) -> DisplayState:
		"""Build a display snapshot for the most recent turn.

		Messages are accumulated until the next ``user`` event. Tool counts and
		reasoning messages only cover messages newer than the most recent update
		message, so an old update does not keep stale activity alive.
		"""
		session_info = self.fetch_first_session()
		if not session_info:
			return DisplayState(title="No sessions found")

		session_id, title = session_info
		tool_counts: Counter[str] = Counter()
		update_messages: list[str] = []
		reasoning_messages: list[str] = []
		cursor: str | None = None
		reached_latest_update = False
		first_event = True
		session_running = False
		last_user_timestamp: int | None = None
		skip_remaining = self.skip

		while True:
			params: dict[str, str] = {}
			if cursor:
				params["cursor"] = cursor

			try:
				payload = self._get_json(f"/session/{session_id}/message", **params)
			except requests.RequestException as e:
				print(f"Error fetching messages for session {session_id}: {e}", file=sys.stderr)
				break

			page = payload.get("data", []) if isinstance(payload, dict) else payload
			if not isinstance(page, list) or not page:
				break

			reached_user = False
			for message in page:
				if not isinstance(message, dict):
					first_event = False
					continue

				if skip_remaining > 0:
					skip_remaining -= 1
					continue

				message_type = str(message.get("type") or "").lower()
				if first_event:
					session_running = message_type != "idle"
					first_event = False

				if message_type == "user":
					last_user_timestamp = self._message_timestamp(message)
					reached_user = True
					break

				role = str(message.get("role") or message.get("type") or "").lower()
				if role not in {"assistant", ""}:
					continue

				if not reached_latest_update:
					self._tally_tools(message, tool_counts)
					for reasoning in self._extract_reasoning(message):
						if len(reasoning_messages) >= self.message_limit:
							break
						reasoning_messages.append(reasoning)

				update = self._extract_text(message)
				if update is not None:
					if len(update_messages) < self.message_limit:
						update_messages.append(update)
					reached_latest_update = True

			if reached_user:
				break

			next_cursor = self._next_cursor(payload)
			if not next_cursor or next_cursor == cursor:
				break
			cursor = next_cursor

		if not session_running:
			reasoning_messages = []
			tool_counts = Counter()

		return DisplayState(title=title, update_messages=update_messages, reasoning_messages=reasoning_messages, tool_counts=dict(tool_counts), running=session_running, last_user_timestamp=last_user_timestamp)

	def _publish_state(self, state: DisplayState) -> None:
		"""Send changed state to the display, keeping the old state on failure."""
		if state == self.last_state:
			return

		self.display.update(state)
		self.last_state = state

	def poll_once(self) -> None:
		self._publish_state(self.fetch_state())

	def _poll_loop(self, stop_event: threading.Event) -> None:
		while not stop_event.is_set():
			try:
				state = self.fetch_state()
				with self._lock:
					self._pending_state = state
			except Exception as e:
				with self._lock:
					self._poll_error = e
			stop_event.wait(self.polling_interval)

	def _consume_pending(self) -> None:
		with self._lock:
			state = self._pending_state
			error = self._poll_error
			self._pending_state = None
			self._poll_error = None

		if error is not None:
			print(f"Failed to poll OpenCode: {error}", file=sys.stderr)

		if state is None:
			return

		try:
			self._publish_state(state)
		except Exception as e:
			print(f"Failed to update display: {e}", file=sys.stderr)

	def run(self) -> None:
		stop_event = threading.Event()
		thread = threading.Thread(target=self._poll_loop, args=(stop_event,), name="opencode-poller", daemon=True)
		thread.start()
		try:
			next_tick = 0.0
			while True:
				self._consume_pending()

				now = time.monotonic()
				if now >= next_tick:
					try:
						self.display.tick(self.last_state)
					except Exception as e:
						print(f"Failed to refresh display: {e}", file=sys.stderr)
					next_tick = time.monotonic() + DISPLAY_TICK_INTERVAL

				time.sleep(max(0.0, next_tick - time.monotonic()))
		except KeyboardInterrupt:
			print("Stopping...", file=sys.stderr)
		finally:
			stop_event.set()
			thread.join(timeout=1.0)
			self.display.close()
