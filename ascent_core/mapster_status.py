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


_RUNTIME_PROBE = """
mapster_running() {
    test ! -e /usrdata/ascent/widget_state/mapster.unloaded &&
    test ! -L /usrdata/ascent/widget_state/mapster.unloaded || return 1
    engine=no
    bridge=no
    for pid in $(pidof ascent_map_engine); do
        case "$pid" in ''|*[!0-9]*) return 1;; esac
        if [ "$(readlink "/proc/$pid/exe")" = /opt/ascent/bin/ascent_map_engine ]; then engine=yes; fi
    done
    for pid in $(pidof ascent_runtime_bridge); do
        case "$pid" in ''|*[!0-9]*) return 1;; esac
        case "$(readlink "/proc/$pid/exe")" in
            /opt/ascent/bin/ascent_runtime_bridge|/usrdata/ascent/runtime/ascent_runtime_bridge) bridge=yes;;
        esac
    done
    [ "$engine" = yes ] && [ "$bridge" = yes ]
}
"""

_OVERLAY_VISIBILITY_WRITE = r"""
write_visibility() {
    state=$1
    requested=$2
    visible=/tmp/ascent_overlay_visible
    test "$(readlink -f "$state")" = "$state" || return 1
    for path in "$state/ascent_overlay_visible" "$visible"; do
        test ! -L "$path" || return 1
        if [ -e "$path" ]; then test -f "$path" || return 1; fi
    done
    saved=$(mktemp "$state/.ascent_overlay_visible.XXXXXX") || return 1
    live=$(mktemp /tmp/.ascent_overlay_visible.XXXXXX) || return 1
    printf '%s\n' "$requested" > "$saved" || return 1
    printf '%s\n' "$requested" > "$live" || return 1
    mv -f "$saved" "$state/ascent_overlay_visible" || return 1
    mv -f "$live" "$visible" || return 1
    grep -qx "$requested" "$state/ascent_overlay_visible" &&
        grep -qx "$requested" "$visible"
}
"""


CLASSIC_SHOW_OVERLAY_COMMAND = _CLASSIC_OVERLAY_PROBE + _OVERLAY_VISIBILITY_WRITE + """
set -e
lock="$root/.mapster-classic-unload"
[ -d "$root" ] && [ "$(readlink -f "$root")" = "$root" ]
mkdir "$lock" || { echo MAPSTER_RECEIVER_LOCK_HELD; exit 0; }
saved=''
live=''
cleanup() {
    if [ -n "$saved" ]; then rm -f "$saved"; fi
    if [ -n "$live" ]; then rm -f "$live"; fi
    rmdir "$lock"
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM
[ -f "$root/.enabled" ] && [ ! -L "$root/.enabled" ]
marker=/usrdata/ascent/widget_state/mapster.unloaded
[ ! -e "$marker" ] && [ ! -L "$marker" ]
active_ui || { echo MAPSTER_RUNTIME_UNAVAILABLE; exit 0; }
write_visibility "$root/layout" show
for attempt in 1 2 3 4 5; do
    if active_ui && [ "$(field attached)" = 1 ] && [ "$(field map_hidden)" = 0 ]; then
        echo MAPSTER_OVERLAY_ATTACHED
        exit 0
    fi
    sleep 1
done
exit 1
"""


def _hide_overlay_command(probe, guard, state, check):
    return probe + _OVERLAY_VISIBILITY_WRITE + f"""
set -e
guard={guard}
state={state}
test "$(readlink -f "$(dirname "$guard")")" = "$(dirname "$guard")"
mkdir "$guard" || {{ echo MAPSTER_RECEIVER_LOCK_HELD; exit 0; }}
saved=''
live=''
cleanup() {{
    if [ -n "$saved" ]; then rm -f "$saved"; fi
    if [ -n "$live" ]; then rm -f "$live"; fi
    rmdir "$guard"
}}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM
{check} || {{ echo MAPSTER_RUNTIME_UNAVAILABLE; exit 0; }}
write_visibility "$state" hide
echo MAPSTER_VISIBILITY_HIDDEN
"""


HIDE_OVERLAY_COMMAND = _hide_overlay_command(
    _RUNTIME_PROBE, '/opt/ascent/.mapster-unload-lock',
    '/usrdata/ascent/widget_state', 'mapster_running',
)
CLASSIC_HIDE_OVERLAY_COMMAND = _hide_overlay_command(
    _CLASSIC_OVERLAY_PROBE, '"$root/.mapster-classic-unload"', '"$root/layout"',
    '[ -f "$root/.enabled" ] && [ ! -L "$root/.enabled" ] && '
    '[ ! -e /usrdata/ascent/widget_state/mapster.unloaded ] && '
    '[ ! -L /usrdata/ascent/widget_state/mapster.unloaded ] && active_ui',
)


SHOW_OVERLAY_COMMAND = _RUNTIME_PROBE + _OVERLAY_VISIBILITY_WRITE + """
set -e
root=/opt/ascent
starter=$root/ascent-start.sh
overlay=$root/bin/libascent_frame_overlay.so
flag=$root/var/show_map
guard=$root/.mapster-unload-lock
if ! mkdir "$guard"; then echo MAPSTER_RECEIVER_LOCK_HELD; exit 0; fi
created=no
attached=no
saved=''
live=''
cleanup() {
    code=$?
    trap - 0 HUP INT TERM
    if [ -n "$saved" ]; then rm -f "$saved" || exit 74; fi
    if [ -n "$live" ]; then rm -f "$live" || exit 74; fi
    if [ "$created" = yes ] && [ "$attached" = no ]; then rm -f "$flag" || exit 74; fi
    rmdir "$guard" || exit 74
    exit "$code"
}
trap cleanup 0
trap 'exit 73' HUP INT TERM
mapster_running || { echo MAPSTER_RUNTIME_UNAVAILABLE; exit 0; }
test "$(readlink -f "$root/var")" = "$root/var"
test ! -L "$starter"
test ! -L "$overlay"
test "$(sha256sum "$starter" | cut -d ' ' -f1)" = ebf36e97c09b1ac0ef8aff57b25b4adea03b33b2a5baec81686da87cfe89535c
test "$(sha256sum "$overlay" | cut -d ' ' -f1)" = b9a0ee64bd7213f94b9f366a2754a0c184fee8e1704d4930fa7e931931306128
test ! -L "$flag"
if [ ! -e "$flag" ]; then
    (set -C; : > "$flag")
    created=yes
else
    test -f "$flag"
fi
"$starter" >/dev/null 2>&1
inode=$(ls -i "$overlay" | awk '{print $1}')
test -n "$inode"
for pid in $(pidof GlassesUI); do
    case "$pid" in ''|*[!0-9]*) exit 1;; esac
    if awk -v inode="$inode" -v path="$overlay" '
        ("i" $5) == ("i" inode) && $6 == path && NF == 6 {found=1}
        END {exit !found}
    ' "/proc/$pid/maps"; then
        write_visibility /usrdata/ascent/widget_state show
        attached=yes
        echo MAPSTER_OVERLAY_ATTACHED
        exit 0
    fi
done
exit 1
"""
