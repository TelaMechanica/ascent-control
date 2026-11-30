"""Read-only renderer status for private AC+ Mapster."""
import json
import os
import re
from time import monotonic, sleep

from .service_access import AccessDenied
from .service_channel import windows_source_socket

_BRIDGE_PORT = 50140
_BRIDGE_REPLY_LIMIT = 8192


def _bridge_request(target, check, request, *, timeout, connect=None):
    if connect is None:
        if os.name != 'nt':
            raise AccessDenied('WINDOWS_RECEIVER_TRANSPORT_REQUIRED')
        connect = windows_source_socket
    stream = connect(target, check, port=_BRIDGE_PORT)
    try:
        check()
        stream.sendall(json.dumps(request, separators=(',', ':')).encode('ascii') + b'\n')
        response = bytearray()
        deadline = monotonic() + timeout
        while b'\n' not in response:
            check()
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise TimeoutError('Mapster bridge reply deadline exceeded')
            stream.settimeout(min(remaining, 1))
            try:
                chunk = stream.recv(min(4096, _BRIDGE_REPLY_LIMIT + 1 - len(response)))
            except TimeoutError:
                continue
            if not chunk or len(response) + len(chunk) > _BRIDGE_REPLY_LIMIT:
                raise AccessDenied('MAPSTER_BRIDGE_REPLY_INVALID')
            response.extend(chunk)
        check()
    finally:
        stream.close()
    try:
        reply = json.loads(response.partition(b'\n')[0])
    except (ValueError, RecursionError):
        raise AccessDenied('MAPSTER_BRIDGE_REPLY_INVALID') from None
    if (request['cmd'] == 'get_map_status' and isinstance(reply, dict)
            and reply.get('ok') is False and reply.get('error') == 'MAP_STATUS_UNAVAILABLE'):
        raise AccessDenied('MAP_STATUS_UNAVAILABLE')
    if (not isinstance(reply, dict) or reply.get('ok') is not True
            or (request['cmd'] != 'list_maps' and reply.get('cmd') != request['cmd'])):
        raise AccessDenied('MAPSTER_BRIDGE_REPLY_INVALID')
    return reply


def read_mapster_renderer(target, check, *, connect=None):
    """Read renderer state over the selected receiver's fixed bridge port."""
    reply = _bridge_request(target, check, {'cmd': 'get_map_status'}, timeout=4, connect=connect)
    if not isinstance(reply.get('renderer'), str):
        raise AccessDenied('MAPSTER_BRIDGE_REPLY_INVALID')
    return reply


def read_mapster_catalog(target, check, *, connect=None):
    catalog = _bridge_request(target, check, {'cmd': 'list_maps'}, timeout=4, connect=connect)
    if (type(catalog.get('catalog_schema')) is not int or catalog['catalog_schema'] != 1
            or not isinstance(catalog.get('maps'), list) or len(catalog['maps']) > 4
            or not isinstance(catalog.get('stores'), list)
            or any(not isinstance(row, dict) for row in (*catalog['maps'], *catalog['stores']))):
        raise AccessDenied('MAP_CATALOG_UNAVAILABLE')
    return catalog


def _wait_for_dataset(target, check, *, name, projection, generation, failures, timeout, connect=None):
    deadline = monotonic() + timeout
    observed = False
    while monotonic() < deadline:
        check()
        try:
            status = read_mapster_renderer(target, check, connect=connect)
        except AccessDenied as error:
            if str(error) not in ('MAPSTER_BRIDGE_REPLY_INVALID', 'MAP_STATUS_UNAVAILABLE'):
                raise
            sleep(1)
            continue
        except OSError:
            sleep(1)
            continue
        observed = True
        if type(status.get('dataset_failures')) is int and status['dataset_failures'] > failures:
            raise AccessDenied('MAPSTER_DATASET_REJECTED')
        current = status.get('dataset_generation')
        if (type(current) is int and current > generation
                and status.get('active_map_name') == name and status.get('active_projection') == projection
                and status.get('renderer') == 'ACTIVE' and not status.get('last_dataset_error')):
            return status
        sleep(1)
    raise AccessDenied('MAPSTER_DATASET_ACTIVATION_TIMEOUT' if observed else 'MAPSTER_DATASET_ACTIVATION_UNOBSERVED')


def select_mapster_dataset(target, check, *, slot_id, token, connect=None):
    if (slot_id not in ('0', '1', '2', '3') or not isinstance(token, str)
            or not re.fullmatch(r'[0-9-]{1,191}', token)):
        raise AccessDenied('MAP_SELECTION_INVALID')
    before = read_mapster_renderer(target, check, connect=connect)
    generation, failures = before.get('dataset_generation'), before.get('dataset_failures')
    if type(generation) is not int or type(failures) is not int:
        raise AccessDenied('MAPSTER_DATASET_STATUS_UNKNOWN')
    catalog = read_mapster_catalog(target, check, connect=connect)
    matches = [row for row in catalog['maps'] if row.get('id') == slot_id and row.get('token') == token]
    if len(matches) != 1 or matches[0].get('selectable') is not True:
        raise AccessDenied('MAP_CHANGED_OR_UNREADABLE')
    row = matches[0]
    path, projection = row.get('path'), row.get('projection')
    if not isinstance(path, str) or not path or projection not in ('EPSG:3857', 'EPSG:4326'):
        raise AccessDenied('MAP_CATALOG_UNAVAILABLE')
    current = (before.get('active_map_path') == path and before.get('renderer') == 'ACTIVE'
               and before.get('active_projection') == projection and not before.get('map_file_missing')
               and not before.get('last_dataset_error'))
    if current:
        return {'ok': True, 'source': 'stored', 'name': before.get('active_map_name'),
                'renderer': 'ACTIVE', 'already_active': True, 'dataset_generation': generation}
    selected = _bridge_request(target, check, {'cmd': 'select_map', 'id': slot_id, 'token': token},
                               timeout=10, connect=connect)
    name = selected.get('name')
    if (selected.get('selected_path') != path or selected.get('projection') != projection
            or not isinstance(name, str) or not name):
        raise AccessDenied('MAP_ACTIVATION_MISMATCH')
    status = _wait_for_dataset(target, check, name=name, projection=projection,
                               generation=generation, failures=failures, timeout=60, connect=connect)
    if status.get('active_map_path') != path or status.get('map_file_missing'):
        raise AccessDenied('MAP_ACTIVATION_MISMATCH')
    return {'ok': True, 'source': 'stored', 'name': name, 'renderer': 'ACTIVE',
            'projection': projection, 'dataset_generation': status['dataset_generation']}


_CLASSIC_OVERLAY_PROBE = """
set -eu
umask 077
root=/usrdata/ascent/native-widgets-v1
status=/tmp/ascent_native_overlay_bridge_status
lease=/tmp/ascent_native_widgets.enable
field() { awk -F= -v key="$1" '$1==key {print $2}' "$status"; }
active_ui() {
    [ -f "$lease" ] && [ ! -L "$lease" ] &&
    [ -f "$status" ] && [ ! -L "$status" ] || return 1
    pid=$(field pid)
    tick=$(field native_overlay_ms)
    case "$pid" in ''|*[!0-9]*) return 1;; esac
    case "$tick" in ''|*[!0-9]*) return 1;; esac
    now=$(awk '{printf "%.0f", $1*1000}' /proc/uptime)
    [ "$tick" -le "$now" ] && [ "$((now-tick))" -le 3000 ] || return 1
    executable=$(sha256sum "/proc/$pid/exe") || return 1
    [ "${executable%% *}" = 4da6a97374139187246fd7b0869720ccafb5c8cf531951d72a5c1c03b5022b06 ] &&
    grep -qF "$root/libascent_native_qt_overlay.so" "/proc/$pid/maps"
}
"""


CLASSIC_OVERLAY_STATUS_COMMAND = _CLASSIC_OVERLAY_PROBE + """
marker=/usrdata/ascent/widget_state/mapster.unloaded
if [ ! -e "$marker" ] && [ ! -L "$marker" ] &&
    [ -f "$root/.enabled" ] && [ ! -L "$root/.enabled" ] &&
    active_ui && [ "$(field attached)" = 1 ] && [ "$(field map_hidden)" = 0 ]; then
    echo MAPSTER_OVERLAY_ATTACHED
else
    echo MAPSTER_OVERLAY_UNVERIFIED
fi
"""
