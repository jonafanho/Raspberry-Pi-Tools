from collections import Counter

import pytest

from raspberry_pi_tools.opencode_poller import OpenCodePoller
from raspberry_pi_tools.opencode_poller.display import Display, DisplayState


@pytest.fixture(autouse=True)
def clear_open_code_environment(monkeypatch: pytest.MonkeyPatch) -> None:
	for name in ("OPENCODE_USERNAME", "OPENCODE_PASSWORD", "PASSWORD"):
		monkeypatch.delenv(name, raising=False)


def test_authentication_is_disabled_without_a_password(monkeypatch: pytest.MonkeyPatch) -> None:
	monkeypatch.setenv("OPENCODE_USERNAME", "alice")
	assert OpenCodePoller._get_authentication() is None


def test_authentication_uses_open_code_variables(monkeypatch: pytest.MonkeyPatch) -> None:
	monkeypatch.setenv("OPENCODE_USERNAME", "alice")
	monkeypatch.setenv("OPENCODE_PASSWORD", "secret")
	assert OpenCodePoller._get_authentication() == ("alice", "secret")


def test_authentication_ignores_the_windows_username_variable(monkeypatch: pytest.MonkeyPatch) -> None:
	monkeypatch.setenv("USERNAME", "windows-user")
	monkeypatch.setenv("OPENCODE_PASSWORD", "secret")
	assert OpenCodePoller._get_authentication() == ("opencode", "secret")


def test_extract_text_prefers_the_last_text_part() -> None:
	message = {
		"parts": [
			{"type": "text", "text": "old"},
			{"type": "tool", "tool": "bash"},
			{"type": "text", "text": " new "},
		]
	}
	assert OpenCodePoller._extract_text(message) == "new"


def test_extract_text_falls_back_to_direct_text() -> None:
	assert OpenCodePoller._extract_text({"text": " hello "}) == "hello"


def test_tally_tools_does_not_count_text_parts() -> None:
	counts: Counter[str] = Counter()
	OpenCodePoller._tally_tools({
		"parts": [
			{"type": "text", "text": "hello"},
			{"type": "tool", "tool": "read_file"},
			{"type": "tool", "tool": "read_file"},
			{"type": "tool_use"},
		]
	}, counts)
	assert counts == Counter({"read_file": 2, "tool_use": 1})


class FakeResponse:
	# noinspection bad-return
	def __init__(self, payload: dict) -> None:
		self.payload = payload

	def raise_for_status(self) -> None:
		pass

	def json(self) -> dict:
		return self.payload


class FakeSession:
	# noinspection bad-return
	def __init__(self, payloads: list[dict]) -> None:
		self.payloads = payloads
		self.urls: list[str] = []

	def get(self, url: str, **keyword_arguments: object) -> FakeResponse:
		self.urls.append(url)
		return FakeResponse(self.payloads.pop(0))


class FakeDisplay(Display):
	# noinspection bad-return
	def __init__(self) -> None:
		self.states: list[DisplayState] = []
		self.closed = False

	def update(self, state: DisplayState) -> None:
		self.states.append(state)

	def close(self) -> None:
		self.closed = True


SESSION_PAYLOAD = {"data": [{"id": "ses_1", "title": "Demo"}]}
MESSAGE_PAYLOAD = {
	"data": [
		{
			"role": "assistant",
			"parts": [
				{"type": "tool", "tool": "read_file"},
				{"type": "text", "text": "Done"},
			],
		}
	]
}


def test_fetch_state_combines_text_and_tool_counts() -> None:
	poller = OpenCodePoller()
	poller.session = FakeSession([SESSION_PAYLOAD, MESSAGE_PAYLOAD])

	assert poller.fetch_state() == DisplayState(title="Demo", text="Done", tool_counts={"read_file": 1})


def test_fetch_state_without_sessions() -> None:
	poller = OpenCodePoller()
	poller.session = FakeSession([{"data": []}])

	assert poller.fetch_state() == DisplayState(title="No sessions found")


def test_poll_once_publishes_to_the_display_only_when_state_changes() -> None:
	display = FakeDisplay()
	poller = OpenCodePoller(display=display)
	poller.session = FakeSession([SESSION_PAYLOAD, MESSAGE_PAYLOAD, SESSION_PAYLOAD, MESSAGE_PAYLOAD])

	poller.poll_once()
	poller.poll_once()

	assert display.states == [DisplayState(title="Demo", text="Done", tool_counts={"read_file": 1})]
