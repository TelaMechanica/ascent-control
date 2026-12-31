"""Settings client for a supervised launch. No receiver transport.

The caller supplies an already bound, authenticated exchange.
Only the trusted host chooses the eligible package, selector and limits.
"""

from dataclasses import dataclass
import re


def _require(ok):
    if not ok:
        raise ValueError("Unverified launch preferences")


def _number(value, low, high):
    _require(type(value) is int and low <= value <= high)


def _text(value, pattern):
    _require(type(value) is str and re.fullmatch(pattern, value, re.ASCII))


@dataclass(frozen=True)
class Binding:
    widget: str
    profile: str
    version: str
    worker: str
    revision: int
    channel: int

    def __post_init__(self):
        _text(self.widget, r'[a-z][a-z0-9-]{2,31}')
        _require(type(self.profile) is str and self.profile in ('vrx.max.wf', 'vrx.max.hf'))
        _text(self.version, r'(?:0|[1-9]\d{0,8})(?:\.(?:0|[1-9]\d{0,8})){2}')
        _text(self.worker, r'[0-9a-f]{64}')
        _number(self.revision, 1, 2147483647)
        _number(self.channel, 5, 16)


@dataclass(frozen=True)
class Reading:
    binding: Binding
    nonce: int
    axes: int
    weight: int

    def __post_init__(self):
        _require(type(self.binding) is Binding)
        _number(self.nonce, 1, 2**64 - 1)
        _number(self.axes, 0, 3)
        _number(self.weight, 0, 100)


def _parse(binding, raw):
    _require(type(raw) is bytes and 0 < len(raw) < 384)
    fields = raw.decode('ascii').split()
    _require(len(fields) == 9 and raw == (' '.join(fields) + '\n').encode('ascii'))
    _require(fields[:6] == ['choices-v1', binding.widget, binding.profile,
                            binding.worker, str(binding.revision), str(binding.channel)])
    for text in fields[6:]:
        _text(text, r'0|[1-9]\d{0,19}')
    return Reading(binding, *map(int, fields[6:]))


def read(exchange, binding):
    return _read(exchange, binding, 'sim-read')


def read_managed(exchange, binding):
    """Read one active launch using the trusted host management path."""
    return _read(exchange, binding, 'input-read')


def _read(exchange, binding, action):
    _require(type(binding) is Binding)
    return _parse(binding, exchange((binding.widget, binding.profile, action, binding.version)))


def apply(exchange, expected, *, roll, yaw, weight):
    return _apply(exchange, expected, roll, yaw, weight, read, 'sim-choose')


def apply_managed(exchange, expected, *, roll, yaw, weight):
    return _apply(exchange, expected, roll, yaw, weight, read_managed, 'input-set')


def _apply(exchange, expected, roll, yaw, weight, inspect, action):
    """Check the launch before a single change and verify it independently.

    An exception leaves the result unknown. Never repeat a write on a lost
    response. Read again through the original trusted host.
    """
    _require(type(expected) is Reading and type(roll) is bool and type(yaw) is bool)
    _number(weight, 0, 100)
    binding = expected.binding
    axes = int(roll) | (int(yaw) << 1)
    _require(inspect(exchange, binding) == expected)
    request = (binding.widget, binding.profile, action, binding.version,
               str(binding.revision), str(binding.channel), str(expected.nonce),
               str(axes), str(weight))
    returned = _parse(binding, exchange(request))
    _require(returned.nonce != expected.nonce and returned.axes == axes and returned.weight == weight)
    _require(inspect(exchange, binding) == returned)
    return returned
