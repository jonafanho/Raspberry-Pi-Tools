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


def test_extract_text_reads_content_parts() -> None:
	message = {
		"content": [
			{"type": "reasoning", "text": "ignore this"},
			{"type": "text", "text": "from content"},
		]
	}
	assert OpenCodePoller._extract_text(message) == "from content"


def test_extract_text_falls_back_to_direct_text() -> None:
	assert OpenCodePoller._extract_text({"text": " hello "}) == "hello"


def test_extract_reasoning_returns_newest_first() -> None:
	message = {
		"parts": [
			{"type": "reasoning", "text": "older"},
			{"type": "text", "text": "not reasoning"},
			{"type": "reasoning", "text": " newer "},
		]
	}
	assert OpenCodePoller._extract_reasoning(message) == ["newer", "older"]


def test_tally_tools_does_not_count_text_parts() -> None:
	counts: Counter[str] = Counter()
	OpenCodePoller._tally_tools({
		"parts": [
			{"type": "text", "name": "not_a_tool", "text": "hello"},
			{"type": "tool", "tool": "read_file"},
			{"type": "tool", "tool": "read_file"},
			{"type": "tool_use"},
		]
	}, counts)
	assert counts == Counter({"read_file": 2, "tool_use": 1})


class FakeResponse:
	def __init__(self, payload: dict) -> None:
		self.payload = payload

	def raise_for_status(self) -> None:
		pass

	def json(self) -> dict:
		return self.payload


class FakeSession:
	def __init__(self, payloads: list[dict]) -> None:
		self.payloads = payloads
		self.urls: list[str] = []
		self.request_parameters: list[dict] = []

	def get(self, url: str, **keyword_arguments: object) -> FakeResponse:
		self.urls.append(url)
		parameters = keyword_arguments.get("params")
		self.request_parameters.append(parameters if isinstance(parameters, dict) else {})
		return FakeResponse(self.payloads.pop(0))


class FakeDisplay(Display):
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
			"type": "assistant",
			"content": [
				{"type": "tool", "tool": "read_file"},
				{"type": "text", "text": "Done"},
			],
		}
	]
}


def assistant_message(text: str, tools: list[str] | None = None) -> dict:
	content = [{"type": "tool", "tool": tool} for tool in tools or []]
	content.append({"type": "text", "text": text})
	return {"type": "assistant", "content": content}


def test_default_message_limit_is_three() -> None:
	assert OpenCodePoller().message_limit == 3


def test_rejects_non_positive_timings() -> None:
	with pytest.raises(ValueError):
		OpenCodePoller(polling_interval=0)
	with pytest.raises(ValueError):
		OpenCodePoller(request_timeout=0)


def test_fetch_state_combines_messages_and_tool_counts() -> None:
	poller = OpenCodePoller()
	poller.session = FakeSession([SESSION_PAYLOAD, MESSAGE_PAYLOAD])

	assert poller.fetch_state() == DisplayState(title="Demo", update_messages=["Done"], tool_counts={"read_file": 1}, running=True)


def test_fetch_state_collects_messages_from_multiple_pages() -> None:
	poller = OpenCodePoller(message_limit=3)
	page_one = {
		"data": [assistant_message("First"), assistant_message("Second")],
		"cursor": {"next": "next-cursor"},
	}
	page_two = {"data": [assistant_message("Third"), assistant_message("Fourth")]}
	poller.session = FakeSession([SESSION_PAYLOAD, page_one, page_two])

	state = poller.fetch_state()

	assert state.update_messages == ["First", "Second", "Third"]
	assert len(poller.session.request_parameters) == 3
	assert poller.session.request_parameters[-1]["cursor"] == "next-cursor"


def test_fetch_state_reads_past_twenty_pages_until_a_user_event() -> None:
	poller = OpenCodePoller(message_limit=1)
	pages = [
		{
			"data": [assistant_message(f"Message {index}")],
			"cursor": {"next": f"cursor-{index}"},
		}
		for index in range(25)
	]
	pages.append({"data": [user_event(5000)]})
	poller.session = FakeSession([SESSION_PAYLOAD, *pages])

	state = poller.fetch_state()

	assert state.update_messages == ["Message 0"]
	assert state.last_user_timestamp == 5000
	assert len(poller.session.request_parameters) == 27


def test_fetch_state_stops_at_the_message_limit() -> None:
	poller = OpenCodePoller(message_limit=2)
	page = {
		"data": [
			assistant_message("First", tools=["read_file"]),
			assistant_message("Second", tools=["bash"]),
			assistant_message("Third", tools=["write"]),
		]
	}
	poller.session = FakeSession([SESSION_PAYLOAD, page])

	state = poller.fetch_state()

	assert state.update_messages == ["First", "Second"]
	# "Second" is older than the most recent update, so its tool is not counted.
	assert state.tool_counts == {"read_file": 1}


def reasoning_message(text: str) -> dict:
	return {"type": "assistant", "content": [{"type": "reasoning", "text": text}]}


def test_fetch_state_stops_tool_counts_and_reasoning_at_the_latest_update() -> None:
	poller = OpenCodePoller(message_limit=2)
	page = {
		"data": [
			assistant_message("", tools=["read"]),
			assistant_message("", tools=["edit"]),
			assistant_message("", tools=["shell"]),
			assistant_message("", tools=["edit"]),
			reasoning_message("r1"),
			assistant_message("", tools=["read"]),
			reasoning_message("r2"),
			reasoning_message("r3"),
			assistant_message("", tools=["shell"]),
			reasoning_message("r4"),
			assistant_message("", tools=["edit"]),
			assistant_message("u1"),
			assistant_message("", tools=["edit"]),
			assistant_message("", tools=["shell"]),
			reasoning_message("r5"),
			assistant_message("u2"),
			assistant_message("", tools=["edit"]),
			assistant_message("u3"),
		]
	}
	poller.session = FakeSession([SESSION_PAYLOAD, page])

	state = poller.fetch_state()

	assert state.update_messages == ["u1", "u2"]
	assert state.reasoning_messages == ["r1", "r2"]
	assert state.tool_counts == {"read": 2, "edit": 3, "shell": 2}


def idle_event() -> dict:
	return {"type": "idle", "outcome": "succeeded"}


def user_event(timestamp: int) -> dict:
	return {"type": "user", "time": {"created": timestamp}}


def test_fetch_state_stops_at_the_first_user_event() -> None:
	poller = OpenCodePoller()
	page = {
		"data": [
			assistant_message("Newest", tools=["read"]),
			user_event(1000),
			assistant_message("Older", tools=["edit"]),
		]
	}
	poller.session = FakeSession([SESSION_PAYLOAD, page])

	state = poller.fetch_state()

	assert state.update_messages == ["Newest"]
	assert state.tool_counts == {"read": 1}
	assert state.running is True
	assert state.last_user_timestamp == 1000


def test_fetch_state_returns_no_activity_when_the_first_event_is_user() -> None:
	poller = OpenCodePoller()
	page = {
		"data": [
			user_event(2000),
			assistant_message("Older", tools=["edit"]),
		]
	}
	poller.session = FakeSession([SESSION_PAYLOAD, page])

	state = poller.fetch_state()

	assert state.update_messages == []
	assert state.reasoning_messages == []
	assert state.tool_counts == {}
	assert state.running is True
	assert state.last_user_timestamp == 2000


def test_fetch_state_clears_reasoning_and_counts_when_the_first_event_is_idle() -> None:
	poller = OpenCodePoller()
	page = {
		"data": [
			idle_event(),
			reasoning_message("thinking"),
			assistant_message("Update", tools=["read"]),
			user_event(3000),
			assistant_message("Older", tools=["edit"]),
		]
	}
	poller.session = FakeSession([SESSION_PAYLOAD, page])

	state = poller.fetch_state()

	assert state.update_messages == ["Update"]
	assert state.reasoning_messages == []
	assert state.tool_counts == {}
	assert state.running is False
	assert state.last_user_timestamp == 3000


def test_fetch_state_skips_the_first_n_events() -> None:
	poller = OpenCodePoller(skip=1)
	page = {
		"data": [
			idle_event(),
			reasoning_message("thinking"),
			assistant_message("Newest", tools=["read"]),
			user_event(3500),
		]
	}
	poller.session = FakeSession([SESSION_PAYLOAD, page])

	state = poller.fetch_state()

	assert state.update_messages == ["Newest"]
	assert state.reasoning_messages == ["thinking"]
	assert state.tool_counts == {"read": 1}
	assert state.running is True
	assert state.last_user_timestamp == 3500


def test_fetch_state_skips_across_pages() -> None:
	poller = OpenCodePoller(skip=2)
	first_page = {"data": [idle_event()], "cursor": {"next": "next-cursor"}}
	second_page = {
		"data": [
			reasoning_message("thinking"),
			assistant_message("Newest", tools=["read"]),
			user_event(3500),
		]
	}
	poller.session = FakeSession([SESSION_PAYLOAD, first_page, second_page])

	state = poller.fetch_state()

	assert state.update_messages == ["Newest"]
	assert state.reasoning_messages == []
	assert state.tool_counts == {"read": 1}
	assert state.running is True
	assert state.last_user_timestamp == 3500


def test_fetch_state_respects_a_zero_message_limit() -> None:
	poller = OpenCodePoller(message_limit=0)
	poller.session = FakeSession([SESSION_PAYLOAD, {"data": [user_event(4000)]}])

	assert poller.fetch_state() == DisplayState(title="Demo", running=True, last_user_timestamp=4000)
	assert len(poller.session.urls) == 2


def test_fetch_state_stores_reasoning_messages_without_updates() -> None:
	poller = OpenCodePoller()
	page = {"data": [{"type": "assistant", "content": [{"type": "reasoning", "text": "thinking"}]}]}
	poller.session = FakeSession([SESSION_PAYLOAD, page])

	state = poller.fetch_state()

	assert state.update_messages == []
	assert state.reasoning_messages == ["thinking"]


def test_fetch_state_skips_user_messages() -> None:
	poller = OpenCodePoller()
	page = {
		"data": [
			{"role": "user", "content": [{"type": "text", "text": "Question"}]},
			assistant_message("Answer"),
		]
	}
	poller.session = FakeSession([SESSION_PAYLOAD, page])

	assert poller.fetch_state().update_messages == ["Answer"]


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

	assert display.states == [
		DisplayState(title="Demo", update_messages=["Done"], tool_counts={"read_file": 1}, running=True)
	]


class FlakyDisplay(FakeDisplay):
	def __init__(self) -> None:
		super().__init__()
		self.failures = 1

	def update(self, state: DisplayState) -> None:
		if self.failures:
			self.failures -= 1
			raise RuntimeError("display offline")
		super().update(state)


def test_publish_state_retries_after_a_display_failure() -> None:
	display = FlakyDisplay()
	poller = OpenCodePoller(display=display)
	state = DisplayState(title="Demo")

	with pytest.raises(RuntimeError):
		poller._publish_state(state)
	assert poller.last_state is None

	poller._publish_state(state)
	assert display.states == [state]
