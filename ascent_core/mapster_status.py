"""Read-only renderer status for private AC+ Mapster."""
import json
import os
from time import monotonic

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


