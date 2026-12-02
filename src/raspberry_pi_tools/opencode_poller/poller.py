"""Poll a local OpenCode server and publish state to a display."""

from __future__ import annotations

import os
import sys
import time
from collections import Counter
from typing import Any

import requests

from .display import ConsoleDisplay, Display, DisplayState

DEFAULT_BASE_URL = "http://localhost:4096"
DEFAULT_POLLING_INTERVAL = 1.0
DEFAULT_REQUEST_TIMEOUT = 5.0
DEFAULT_MESSAGE_LIMIT = 3
API_PREFIX = "/api"
MAX_MESSAGE_PAGES = 20


class OpenCodePoller:
	# noinspection bad-return
	def __init__(self, base_url: str = DEFAULT_BASE_URL, polling_interval: float = DEFAULT_POLLING_INTERVAL, request_timeout: float = DEFAULT_REQUEST_TIMEOUT, display: Display | None = None, message_limit: int = DEFAULT_MESSAGE_LIMIT) -> None:
		self.base_url = base_url.rstrip("/")
		self.polling_interval = polling_interval
		self.request_timeout = request_timeout
		self.display = display if display is not None else ConsoleDisplay()
		self.message_limit = max(0, message_limit)
		self.last_state: DisplayState | None = None
		self.session = requests.Session()

	@staticmethod
	def _get_authentication() -> tuple[str, str] | None:
		# Do not use USERNAME: that is a standard Windows environment variable and
		# would silently send the local account name as the API username.
		username = os.getenv("OPENCODE_USERNAME", "opencode")
		password = os.getenv("OPENCODE_PASSWORD") or os.getenv("PASSWORD")
		return (username, password) if password else None

	def fetch_first_session(self) -> tuple[str, str] | None:
		url = f"{self.base_url}{API_PREFIX}/session"
		try:
			response = self.session.get(url, auth=self._get_authentication(), timeout=self.request_timeout)
			response.raise_for_status()
			payload = response.json()

			sessions = payload.get("data", payload) if isinstance(payload, dict) else payload

			if isinstance(sessions, list) and sessions:
				first_session = sessions[0]
				if isinstance(first_session, dict):
					session_id = first_session.get("id")
					title = first_session.get("title") or session_id
					if session_id:
						return str(session_id), str(title)
		except requests.RequestException as e:
			print(f"Error fetching sessions: {e}", file=sys.stderr)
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
	def _extract_text(cls, message: dict[str, Any]) -> str | None:
		for part in reversed(cls._message_parts(message)):
			if isinstance(part, dict) and part.get("type") == "text":
				text = part.get("text")
				if isinstance(text, str) and text.strip():
					return text.strip()

		direct_text = message.get("text")
		if isinstance(direct_text, str) and direct_text.strip():
			return direct_text.strip()
		return None

	@classmethod
	def _tally_tools(cls, message: dict[str, Any], tool_counts: Counter[str]) -> None:
		for part in cls._message_parts(message):
			if not isinstance(part, dict):
				continue

			# Text/reasoning parts also have a "type"; only count actual tool parts.
			tool_name = part.get("tool") or part.get("name")
			if not tool_name and part.get("type") in {"tool", "tool_use", "tool_call"}:
				tool_name = part.get("type")
			if tool_name:
				tool_counts[str(tool_name).lower()] += 1

	@staticmethod
	def _next_cursor(payload: Any) -> str | None:
		"""Return the next page cursor from a message response, if there is one."""
		if not isinstance(payload, dict):
			return None

		cursor_object = payload.get("cursor")
		if isinstance(cursor_object, str):
			return cursor_object.strip() or None
		if isinstance(cursor_object, dict):
			next_cursor = cursor_object.get("next")
			return str(next_cursor) if next_cursor else None
		return None

	def fetch_state(self) -> DisplayState:
		"""Build a display snapshot with up to ``message_limit`` newest messages."""
		session_info = self.fetch_first_session()
		if not session_info:
			return DisplayState(title="No sessions found")

		session_id, title = session_info
		message_url = f"{self.base_url}{API_PREFIX}/session/{session_id}/message"

		tool_counts: Counter[str] = Counter()
		messages: list[str] = []
		cursor: str | None = None
		visited_cursors: set[str] = set()

		for _ in range(MAX_MESSAGE_PAGES):
			if len(messages) >= self.message_limit:
				break

			request_parameters: dict[str, str] = {"type": "assistant"}
			if cursor:
				request_parameters["cursor"] = cursor

			try:
				response = self.session.get(message_url, params=request_parameters, auth=self._get_authentication(), timeout=self.request_timeout)
				response.raise_for_status()
				payload = response.json()
			except requests.RequestException as e:
				print(f"Error fetching messages for session {session_id}: {e}", file=sys.stderr)
				break

			page_messages = payload.get("data", []) if isinstance(payload, dict) else payload
			if not isinstance(page_messages, list) or not page_messages:
				break

			for message in page_messages:
				if not isinstance(message, dict):
					continue

				role = str(message.get("role") or message.get("type") or "").lower()
				if role not in {"assistant", ""}:
					continue

				self._tally_tools(message, tool_counts)

				text = self._extract_text(message)
				if text is not None:
					messages.append(text)
					if len(messages) >= self.message_limit:
						break

			if len(messages) >= self.message_limit:
				break

			cursor = self._next_cursor(payload)
			if not cursor or cursor in visited_cursors:
				break
			visited_cursors.add(cursor)

		return DisplayState(title=title, messages=messages, tool_counts=dict(tool_counts))

	def poll_once(self) -> None:
		state = self.fetch_state()
		if state == self.last_state:
			return

		self.last_state = state
		self.display.update(state)

	def run(self) -> None:
		try:
			while True:
				try:
					self.poll_once()
				except Exception as e:
					print(f"Failed to poll OpenCode: {e}", file=sys.stderr)
				time.sleep(self.polling_interval)
		except KeyboardInterrupt:
			print("Stopping...", file=sys.stderr)
		finally:
			self.display.close()
