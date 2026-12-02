import builtins

import pytest

from raspberry_pi_tools._gpio import SimulatedGPIO, load_gpio
from raspberry_pi_tools.deepseek_peak_hours.service import DeepSeekPeakHours


def block_raspberry_pi_import(monkeypatch: pytest.MonkeyPatch, error: Exception) -> None:
	real_import = builtins.__import__

	def fake_import(name: str, *positional: object, **keyword: object) -> object:
		if name == "RPi.GPIO":
			raise error
		return real_import(name, *positional, **keyword)

	monkeypatch.setattr(builtins, "__import__", fake_import)


@pytest.mark.parametrize(
	"error",
	[ImportError("RPi.GPIO is not installed"), RuntimeError("unsupported platform")],
)
def test_load_gpio_falls_back_when_raspberry_pi_module_is_unavailable(
	monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
	block_raspberry_pi_import(monkeypatch, error)

	assert isinstance(load_gpio(), SimulatedGPIO)


def test_simulated_gpio_ignores_hardware_calls() -> None:
	gpio = SimulatedGPIO()
	gpio.setwarnings(False)
	gpio.setmode(gpio.BCM)
	gpio.setup(4, gpio.OUT)

	assert gpio.output(4, True) is None
	assert gpio.cleanup([4]) is None


def test_deepseek_service_initializes_without_raspberry_pi_gpio(monkeypatch: pytest.MonkeyPatch) -> None:
	block_raspberry_pi_import(monkeypatch, ImportError("RPi.GPIO is not installed"))

	service = DeepSeekPeakHours()

	assert isinstance(service.gpio, SimulatedGPIO)
