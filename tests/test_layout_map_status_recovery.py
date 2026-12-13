"""Map status remains bound to the selected receiver and never mutates it."""
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'runtime'))
import dev_harness as host


class Service:
    def __init__(self, bindings):
        self.bindings = iter(bindings)
        self.calls = []

    def capture_mapster_view(self):
        return next(self.bindings)

    def mapster_renderer_status(self, *, reviewed_target):
        self.calls.append(reviewed_target)
        return {'connected': True, 'map': 'fixture', 'zoom_min': 10, 'zoom_max': 17}

    def widget_manager_session(self, *, reviewed_target):
        return 'binding', {'boot_id': '01234567-0123-0123-0123-0123456789ab'}


def test_map_status_is_bound_to_same_receiver():
    service = Service([('binding', 'receiver-a'), ('binding', 'receiver-a')])
    with patch.object(host, '_receiver_service', return_value=service), \
         patch.dict(host.DEVICE_OPERATION_STATE, {'active': False}):
        result = host.widget_layout_map_status()
    assert result['vrx']['zoom_max'] == 17
    assert service.calls == [('binding', 'receiver-a')]


def test_map_status_refuses_stale_receiver_observation():
    service = Service([('binding', 'receiver-a'), ('binding', 'receiver-b')])
    with patch.object(host, '_receiver_service', return_value=service), \
         patch.dict(host.DEVICE_OPERATION_STATE, {'active': False}):
        assert host.widget_layout_map_status() == {'ok': False, 'error': 'RECEIVER_BINDING_CHANGED'}


def test_map_status_does_not_interrupt_device_operation():
    with patch.object(host, '_receiver_service') as service, \
         patch.dict(host.DEVICE_OPERATION_STATE, {'active': True}):
        assert host.widget_layout_map_status() == {'ok': False, 'error': 'DEVICE_BUSY'}
    service.assert_not_called()


def test_map_status_discarded_after_reboot():
    service = Service([('binding', 'receiver-a')] * 2)
    sessions = iter([('binding', {'boot_id': 'first'}), ('binding', {'boot_id': 'next'})])
    service.widget_manager_session = lambda **kw: next(sessions)
    with patch.object(host, '_receiver_service', return_value=service), \
         patch.dict(host.DEVICE_OPERATION_STATE, {'active': False}):
        assert host.widget_layout_map_status() == {'ok': False, 'error': 'RECEIVER_BINDING_CHANGED'}


def test_map_status_missing_boot_never_reads_renderer():
    service = Service([('binding', 'receiver-a')])
    service.widget_manager_session = lambda **kw: ('binding', {})
    with patch.object(host, '_receiver_service', return_value=service), \
         patch.dict(host.DEVICE_OPERATION_STATE, {'active': False}):
        assert host.widget_layout_map_status() == {'ok': False, 'error': 'WIDGET_BOOT_UNVERIFIED'}
    assert not service.calls
