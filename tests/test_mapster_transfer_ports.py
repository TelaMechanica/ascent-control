"""An excluded USB port must not prevent a verified dataset transfer."""
from errno import EADDRINUSE, EADDRNOTAVAIL, EACCES
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from ascent_core import mapster_status as maps

USB = SimpleNamespace(source_ip='192.168.3.103', host='192.168.3.102')


def reserved():
    error = PermissionError(EACCES, 'reserved')
    error.winerror = 10013
    return error


@pytest.mark.parametrize('errors, ports, assigned', [
    ([], [50141], 50141),
    ([reserved(), OSError(EADDRINUSE, 'busy')], [50141, 50142, 50143], 50143),
    ([reserved() for _ in range(8)], [*range(50141, 50149), 0], 55001),
])
def test_usb_port_selection(errors, ports, assigned):
    server = MagicMock(server_port=assigned)
    with patch.object(maps, 'ThreadingHTTPServer', side_effect=[*errors, server]) as bind:
        with maps._serve_dataset(USB, lambda: None, BytesIO(b'abc'), 3) as (port, name):
            assert port == assigned
            assert name.startswith('map-') and name.endswith('.sqlite')
        assert [call.args[0] for call in bind.call_args_list] == [(USB.source_ip, p) for p in ports]
        server.shutdown.assert_called_once()


@pytest.mark.parametrize('error', [PermissionError(EACCES, 'denied'), OSError(EADDRNOTAVAIL, 'gone')])
def test_unrelated_errors_are_not_retried(error):
    with patch.object(maps, 'ThreadingHTTPServer', side_effect=error) as bind:
        with pytest.raises(OSError) as caught, maps._serve_dataset(USB, lambda: None, BytesIO(), 0):
            pytest.fail('binding failed')
        assert caught.value is error
        bind.assert_called_once()


def test_excluded_ephemeral_port_fails_closed():
    with patch.object(maps, 'ThreadingHTTPServer', side_effect=reserved()) as bind:
        with pytest.raises(maps.AccessDenied, match='MAPSTER_TRANSFER_PORTS_BUSY'), maps._serve_dataset(
                USB, lambda: None, BytesIO(), 0):
            pytest.fail('no port available')
        assert bind.call_count == 9
