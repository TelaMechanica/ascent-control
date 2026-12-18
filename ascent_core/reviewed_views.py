"""Host-only loopback views admitted by exact public-source archive digests."""

from dataclasses import dataclass, replace
from hashlib import sha256
from hmac import compare_digest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
import json
import os
from pathlib import Path
from queue import Empty, Queue
import re
from secrets import token_hex
import subprocess
import sys
from tempfile import NamedTemporaryFile, TemporaryDirectory
from threading import Event, Lock, Thread
from zipfile import ZipFile

from .service_access import AccessDenied
from .service_credentials import CredentialError
from .widget_catalog_io import open_folder


@dataclass(frozen=True)
class Review:
    widget: str
    revision: str
    digest: str
    files: tuple[str, ...]
    receiver_page: bool = False

    @property
    def build(self):
        return self.revision[:7]


_SERVER = 'host/widget_server.py'
_COMMON = (_SERVER, 'host/local_settings.py', 'widget/index.html')
_PICKER = Review(
    'picker', 'e37f654dbacb2ad2076068d9a7492f241e762cb6',
    'aee5ee56aa12af98dbdd6efac29a1eb4938df330bbb86c58837bfa4c87bd358c',
    _COMMON + ('cells_projection.py', 'picker_projection.py', 'widget/picker.css',
               'widget/picker.js', 'widget/picker_status.js') +
    tuple('host/' + name + '.py' for name in (
        'caddx_picker', 'caddx_picker_device', 'caddx_picker_link',
        'caddx_picker_runtime', 'caddx_relay_qos', 'picker_app', 'picker_backend',
        'picker_claim', 'picker_claim_op', 'picker_deploy', 'picker_store',
        'widget_picker_maintenance')),
)
_NETRUNNER = Review(
    'netrunner', 'ebd26a00890a6528a4f153f839ddd63594395a4a',
    '09c92367b8b03ce41c228bc7540475c3651e4966334bb914d842584cdfffca98',
    _COMMON + ('widget/netrunner.css', 'widget/netrunner.js') +
    tuple('host/' + name + '.py' for name in (
        'netrunner', 'netrunner_channels', 'netrunner_handoff', 'netrunner_host',
        'netrunner_observation', 'netrunner_persist', 'netrunner_pro')),
)
_MAPSTER = Review(
    'mapster', '16e669e0b15c971cca68a38e9de5709dc6dd82de',
    '3e1fdf2952d8b18fc0b7ed685dfe59fc9552b1510612b15d4eabffaed8a4c495',
    (
        'host/caddx_cot.py',
        'host/caddx_kmz.py',
        'host/caddx_map_composite.py',
        'host/caddx_map_feed.py',
        'host/caddx_map_tiles.py',
        'host/caddx_mgrs.py',
        'host/caddx_rc_actions.py',
        'host/caddx_tile_image.py',
        'host/caddx_vrx_runtime.py',
        'host/map_rc_control.py',
        'host/map_rc_source.py',
        'host/map_service.py',
        'host/mapster_storage.py',
        'host/native_rc_observer.py',
        'host/runtime_readiness.py',
        'host/stored_map_names.py',
        'host/widget_server.py',
        'host/device_tools/map_compositor.cs',
        'host/device_tools/map_compositor.ps1',
        'widget/index.html',
        'widget/mapster.css',
        'widget/mapster.js',
        'widget/vendor/leaflet/leaflet.css',
        'widget/vendor/leaflet/leaflet.js',
        'host/map_sources/BLM/blm_land_ownership_sma.xml',
        'host/map_sources/BLM/blm_satellite_land_ownership.xml',
        'host/map_sources/Bing/Bing_Hybrid.xml',
        'host/map_sources/Bing/Bing_Maps.xml',
        'host/map_sources/Bing/Bing_Satellite.xml',
        'host/map_sources/ESRI/esri_clarity.xml',
        'host/map_sources/ESRI/esri_nat_geo_world.xml',
        'host/map_sources/ESRI/esri_usa_topo_maps.xml',
        'host/map_sources/ESRI/esri_world_topo.xml',
        'host/map_sources/GRG/grg_FEMA_NFHL_Flood_Hazard_Zones.xml',
        'host/map_sources/GRG/grg_bc_wildfire_perimeters_current.xml',
        'host/map_sources/GRG/grg_blm_public_lands_overlay.xml',
        'host/map_sources/GRG/grg_google_road_only_overlay.xml',
        'host/map_sources/GRG/grg_google_terrain_shading_overlay.xml',
        'host/map_sources/GRG/grg_waymarkedtrails_cycle_routes_overlay.xml',
        'host/map_sources/Google/google_hybrid.xml',
        'host/map_sources/Google/google_roadmap_alt.xml',
        'host/map_sources/Google/google_roadmap_no_poi.xml',
        'host/map_sources/Google/google_roadmap_standard.xml',
        'host/map_sources/Google/google_satellite_only.xml',
        'host/map_sources/Google/google_terrain.xml',
        'host/map_sources/NAIP/NAIP_USDA_ConusPrime.xml',
        'host/map_sources/NaturalResourcesCanada/naturalresourcescanada_cbmt.xml',
        'host/map_sources/NaturalResourcesCanada/naturalresourcescanada_toporama.xml',
        'host/map_sources/OrdnanceSurvey/os_light_3857.xml',
        'host/map_sources/OrdnanceSurvey/os_outdoor_3857.xml',
        'host/map_sources/OrdnanceSurvey/os_road_3857.xml',
        'host/map_sources/Poland/PL_Geoportal_Ortofoto_Standard_EPSG3857.xml',
        'host/map_sources/basemapDE/basemapde_raster_farbe.xml',
        'host/map_sources/basemapDE/basemapde_raster_grau.xml',
        'host/map_sources/cycleosm/cycleosm_osm_cycle.xml',
        'host/map_sources/michelin/michelin_osm_michelin.xml',
        'host/map_sources/mtbmapcz/mtbmapcz_mtb_map_europe.xml',
        'host/map_sources/openseamap/openseamap_base_chart.xml',
        'host/map_sources/openseamap/openseamap_seamarks.xml',
        'host/map_sources/opentopo/opentopo_opentopomap.xml',
        'host/map_sources/usgs/usgs_usgsbasemap.xml',
        'host/map_sources/usgs/usgs_usgsimageryonly.xml',
        'host/map_sources/usgs/usgs_usgsimagerytopo.xml',
        'host/map_sources/usgs/usgs_usgsshadedrelief.xml',
    ),
)
# Private Mapster admits host-local map work only. Even an explicit request
# cannot make this process serve on the LAN or communicate with a receiver.
_MAPSTER_HOST_ONLY = """
import json
import map_service
from base64 import b64encode
from map_rc_control import AIRCRAFT, encode
from secrets import token_hex
from map_service import ReceiverRequired
from time import monotonic
from urllib.request import ProxyHandler, Request, build_opener

status_url = os.environ.pop('ASCENT_NETRUNNER_NETWORK_URL', '')
binding_url = os.environ.pop('ASCENT_MAPSTER_BINDING_URL', '')
session_url = os.environ.pop('ASCENT_MAPSTER_SESSION_URL', '')
catalog_url = os.environ.pop('ASCENT_MAPSTER_CATALOG_URL', '')
select_url = os.environ.pop('ASCENT_MAPSTER_SELECT_URL', '')
deploy_url = os.environ.pop('ASCENT_MAPSTER_DEPLOY_URL', '')
show_url = os.environ.pop('ASCENT_MAPSTER_SHOW_URL', '')
hide_url = os.environ.pop('ASCENT_MAPSTER_HIDE_URL', '')
rc_url = os.environ.pop('ASCENT_MAPSTER_RC_URL', '')
ownship_url = os.environ.pop('ASCENT_MAPSTER_OWNSHIP_URL', '')
clear_markers_url = os.environ.pop('ASCENT_MAPSTER_CLEAR_MARKERS_URL', '')
cot_forward_url = os.environ.pop('ASCENT_MAPSTER_COT_FORWARD_URL', '')
cot_binding_url = os.environ.pop('ASCENT_MAPSTER_COT_BINDING_URL', '')
status_token = os.environ.pop('ASCENT_NETRUNNER_NETWORK_TOKEN', '')

cached_status = None
status_client = build_opener(ProxyHandler({}))

def receiver_bound():
    global cached_status
    if binding_url:
        request = Request(binding_url, headers={'X-Ascent-Widget-Read': status_token})
        try:
            with status_client.open(request, timeout=1) as response:
                if response.status == 200:
                    return True
        except OSError:
            pass
    cached_status = None
    return False

def cot_forward_bound():
    if not cot_forward_url:
        return False
    if not cot_binding_url:
        return receiver_bound()
    request = Request(cot_binding_url, headers={'X-Ascent-Widget-Read': status_token})
    try:
        with status_client.open(request, timeout=1) as response:
            return response.status == 200
    except OSError:
        return False

def status_snapshot():
    if cached_status is not None and monotonic() < cached_status[0]:
        return cached_status[1]
    return {'connected': False, 'widget_active': False, 'map': None,
            'reason': 'Press Check VRX to read the selected receiver.'}

def check_vrx(body):
    global cached_status
    cached_status = None
    if body or not status_url or not receiver_bound():
        raise ReceiverRequired('Open Mapster with a supported receiver selected.', code='RECEIVER_REQUIRED')
    request = Request(status_url, headers={'X-Ascent-Widget-Read': status_token})
    try:
        with status_client.open(request, timeout=12) as response:
            status = json.loads(response.read(8193))
    except (OSError, ValueError):
        raise ReceiverRequired('Could not read the selected receiver.', code='MAPSTER_BRIDGE_UNAVAILABLE') from None
    if not receiver_bound():
        raise ReceiverRequired('The selected receiver changed. Open Mapster again.', code='RECEIVER_REQUIRED')
    cached_status = (monotonic() + 5, status)
    return {'ok': True, 'vrx': status}

def mapster_capabilities(bound):
    session = None
    if bound and session_url:
        request = Request(session_url, headers={'X-Ascent-Widget-Read': status_token})
        try:
            with status_client.open(request, timeout=8) as response:
                session = json.loads(response.read(4097))
            if not isinstance(session, dict):
                session = None
        except (OSError, ValueError):
            pass
    return capability_document(session, {
        'mapster.status': operation(status_url),
        'mapster.storage': operation(catalog_url),
        'mapster.deploy': operation(deploy_url),
        'mapster.visibility': operation(show_url and hide_url),
        'mapster.rc-zoom': operation(rc_url),
    })

def map_document(query):
    bound = receiver_bound()
    report = map_service.maps_document(host_only=not bound or query.get('host_only') == ['1'])
    report['runtime_capabilities'] = mapster_capabilities(bound and query.get('host_only') != ['1'])
    if bound and query.get('host_only') != ['1']:
        bound = bool(report['runtime_capabilities'].get('receiver_session'))
    report['receiver_bound'] = bound
    report['embedded_receiver_actions'] = [
        name for name, available in (
            ('status', status_url), ('storage', catalog_url), ('deploy', deploy_url),
            ('visibility', show_url and hide_url), ('rc-zoom', rc_url),
        ) if bound and available
    ]
    if cot_forward_bound():
        report['embedded_receiver_actions'].append('cot_forward')
    return report

widget_server.GET_HANDLERS['/api/maps'] = map_document


def runtime_document(_query):
    bound = receiver_bound()
    return {'ok': True, 'connected': bound, 'adapter': 'AC+ host binding' if bound else 'none',
            'reason': None if bound else 'Open Mapster with a verified receiver selected.'}


widget_server.GET_HANDLERS['/api/vrx-runtime'] = runtime_document

if catalog_url:
    def stored_maps(_query):
        if receiver_bound():
            request = Request(catalog_url, headers={'X-Ascent-Widget-Read': status_token})
            try:
                with status_client.open(request, timeout=12) as response:
                    catalog = json.loads(response.read(16385))
                if receiver_bound():
                    rows = [{**row, 'selectable': bool(select_url) and row.get('selectable') is True}
                            for row in catalog['maps']]
                    return {'ok': True, 'reachable': True, 'stores': catalog['stores'],
                            'catalog': {**catalog, 'maps': rows}, 'catalog_expected_target': 'selected-view'}
            except (OSError, ValueError, KeyError, TypeError):
                pass
        return {'ok': False, 'reachable': False, 'catalog_error': 'Could not read stored maps from the selected receiver.'}

    widget_server.GET_HANDLERS['/api/maps/storage'] = stored_maps

def select_stored(body):
    if (set(body) != {'id', 'token', 'expected_target'} or body['expected_target'] != 'selected-view'
            or not isinstance(body['id'], str) or not isinstance(body['token'], str) or not receiver_bound()):
        raise map_service.maptiles.MapTileError('MAP_SELECTION_INVALID', 'Refresh stored maps.')
    return map_service.MAP_DEPLOY.start({'name': 'Stored map',
            'stored_map': {'slot_id': body['id'], 'token': body['token']}})

def mapster_deploy_job(body, name):
    if 'stored_map' in body:
        return request_map_delivery(select_url, body['stored_map'], timeout=80)
    path = map_service.map_package_path(name)
    build = map_service.MAP_BUILD.state()
    if build.get('running') and map_service._same_package(build.get('target'), name):
        raise map_service.maptiles.MapTileError('PACKAGE_STILL_BUILDING', 'Wait for the map build.')
    verified = map_service.maptiles.verify_package(path)
    if not verified.get('ok'):
        raise map_service.maptiles.MapTileError('PACKAGE_UNVERIFIED', 'The dataset did not verify.')
    metadata = verified.get('metadata') or {}
    operation = {
        'filename': path.name, 'digest': verified['sha256'],
        'projection': map_service.maptiles.package_projection(metadata),
        'tile_count': int(verified.get('tiles') or 0),
        'centre': map_service._centre(metadata),
    }
    map_service.MAP_DEPLOY._stage('transferring')
    return request_map_delivery(deploy_url, operation, timeout=800)

def request_map_delivery(url, body, timeout):
    request = Request(url, data=json.dumps(body).encode(),
                      headers={'X-Ascent-Widget-Read': status_token, 'Content-Type': 'application/json'})
    try:
        with status_client.open(request, timeout=timeout) as response:
            result = json.loads(response.read(8193))
    except (OSError, ValueError):
        result = {}
    if not isinstance(result, dict):
        result = {}
    if result.get('ok') is True:
        return result
    messages = {
        'CONNECT_TIMED_OUT': 'The receiver could not connect back to the PC map server. Check Windows Firewall for the receiver network.',
        'MAP_SD_REQUIRED': 'Insert an SD card to deploy a map this large.',
        'MAP_SPACE_UNKNOWN': 'Could not verify free space on the receiver SD card.',
        'MAP_SPACE_INSUFFICIENT': 'The receiver SD card does not have enough free space for this map.',
        'MAP_TRANSFER_UPDATE_REQUIRED': 'The installed receiver Mapster runtime does not support a map this large.',
        'MAP_CHANGED_OR_UNREADABLE': 'The stored map changed or cannot be read. Refresh stored maps.',
        'MAPSTER_DATASET_DIGEST_CHANGED': 'The local map changed after verification. Verify the package again.',
        'MAPSTER_DATASET_REJECTED': 'The receiver renderer rejected the new dataset.',
        'RECEIVER_BINDING_CHANGED': 'The selected receiver changed. Open Mapster again.',
        'DEVICE_BUSY': 'Another receiver operation is in progress.',
    }
    code = result.get('error')
    if not isinstance(code, str) or not re.fullmatch('[A-Z][A-Z0-9_]{2,63}', code):
        code = 'MAPSTER_DATASET_ACTIVATION_UNOBSERVED'
    message = messages.get(code, 'The selected receiver did not confirm map activation.')
    raise map_service.maptiles.MapTileError(code, message)


local_actions = {
    '/api/maps/estimate', '/api/maps/build', '/api/maps/delete',
    '/api/maps/resolve-point', '/api/maps/verify', '/api/maps/import',
    '/api/maps/import/browse', '/api/maps/import-overlay',
    '/api/maps/import-overlay/browse', '/api/maps/import-legacy', '/api/maps/grg/preview',
    '/api/maps/grg/flatten', '/api/maps/cancel', '/api/cot/start', '/api/cot/stop',
}
def unavailable(body):
    raise ReceiverRequired('This action is unavailable in the local Mapster view.',
                           code='MAPSTER_HOST_LOCAL_ONLY')
for path in widget_server.POST_HANDLERS:
    if path not in local_actions:
        widget_server.POST_HANDLERS[path] = unavailable
if cot_forward_url:
    def forward_cot(data):
        # Only datagrams accepted by Mapster's CoT parser reach this callback.
        # The host owns target selection and interface binding; the child never
        # chooses a receiver address or receives its credentials.
        listener = map_service.COT_LISTENER
        try:
            if not isinstance(data, bytes) or not 0 < len(data) <= 32768:
                raise ValueError('Invalid CoT datagram size')
            request = Request(cot_forward_url,
                data=json.dumps({'payload': b64encode(data).decode('ascii')}).encode('ascii'),
                headers={'X-Ascent-Widget-Read': status_token, 'Content-Type': 'application/json'})
            with status_client.open(request, timeout=2) as response:
                result = json.loads(response.read(1025))
            if result.get('ok') is not True or result.get('sent') != len(data):
                raise OSError('Receiver forwarding was not confirmed')
            listener._forwarded += 1
        except Exception as exc:
            listener._forward_errors += 1
            listener._forward_error = type(exc).__name__
    map_service.COT_LISTENER._forward = forward_cot

original_cot_state = map_service.cot_state
def bound_cot_state(body=None):
    result = original_cot_state(body)
    result['forward_target'] = (('Selected Ethernet endpoint (receiver identity unverified) on UDP 4242'
                                 if cot_binding_url else 'Selected receiver on UDP 4242') if cot_forward_bound()
                                else 'No receiver forwarding available')
    return result
map_service.cot_state = bound_cot_state
if status_url:
    map_service.maps_vrx_status = status_snapshot
    widget_server.POST_HANDLERS['/api/maps/vrx-status'] = check_vrx
    # The explicit CoT refresh must fetch a fresh bound observation, not the
    # cached map snapshot which may be expired or belong to a closed view.
    widget_server.GET_HANDLERS['/api/cot/receiver'] = lambda _query: check_vrx({})

if clear_markers_url:
    def clear_markers(body):
        if not isinstance(body, dict) or set(body) != {'scope'} or body['scope'] not in ('markers', 'all') or not receiver_bound():
            raise map_service.maptiles.MapTileError('MAPSTER_REQUEST_INVALID', 'Select the receiver and choose a valid clear action.')
        request = Request(clear_markers_url, data=json.dumps(body).encode(), headers={
            'X-Ascent-Widget-Read': status_token, 'Content-Type': 'application/json'})
        try:
            with status_client.open(request, timeout=10) as response:
                result = json.loads(response.read(8193))
        except (OSError, ValueError):
            result = {}
        if result.get('ok') is True and receiver_bound():
            return result
        raise map_service.maptiles.MapTileError('MAPSTER_MARKER_CLEAR_UNCONFIRMED',
                                                'The receiver did not confirm the marker clear request.')
    widget_server.POST_HANDLERS['/api/maps/clear-cot'] = clear_markers

if ownship_url:
    def ownship_request(body=None):
        if not receiver_bound():
            raise ReceiverRequired('Open Mapster for the selected receiver again.', code='RECEIVER_REQUIRED')
        data = None if body is None else json.dumps(body).encode()
        request = Request(ownship_url, data=data, headers={
            'X-Ascent-Widget-Read': status_token, 'Content-Type': 'application/json'})
        try:
            with status_client.open(request, timeout=20) as response:
                result = json.loads(response.read(8193))
        except (OSError, ValueError):
            raise ReceiverRequired('Could not verify Ownship on the receiver.', code='OWNSHIP_UNAVAILABLE') from None
        if not receiver_bound():
            raise ReceiverRequired('The selected receiver changed. Open Mapster again.', code='RECEIVER_REQUIRED')
        return result
    widget_server.GET_HANDLERS['/api/maps/ownship'] = lambda _query: ownship_request()
    widget_server.POST_HANDLERS['/api/maps/ownship'] = ownship_request

if rc_url:
    class ReceiverZoom:
        class Guard:
            target = {'device_id': token_hex(16)}

            def check(self):
                if not receiver_bound():
                    raise map_service.rcact.RcActionError('RC_TARGET_CHANGED', 'Open Mapster for the selected receiver again.')

        readiness_guard = Guard()

        def get_map_rc_control(self):
            self.readiness_guard.check()
            request = Request(rc_url, headers={'X-Ascent-Widget-Read': status_token})
            with status_client.open(request, timeout=8) as response:
                result = json.loads(response.read(8193))
            self.readiness_guard.check()
            return result

        def configure_map_rc(self, action, revision, fields):
            if action != 'apply':
                raise map_service.rcact.RcActionError('MAP_RC_BAD_ACTION', 'Use Apply to save aircraft RC zoom.')
            self.readiness_guard.check()
            body = {'revision': revision, 'values': [fields[f'field_{i}'] for i in range(2, 37)]}
            request = Request(rc_url, data=json.dumps(body).encode(), headers={
                'X-Ascent-Widget-Read': status_token, 'Content-Type': 'application/json'})
            try:
                with status_client.open(request, timeout=15) as response:
                    state = json.loads(response.read(8193))
            except (OSError, ValueError):
                raise map_service.rcact.RcActionError('MAP_RC_OUTCOME_UNKNOWN', 'Could not verify receiver RC zoom settings.') from None
            self.readiness_guard.check()
            if state.get('ok') is False:
                code = state.get('error', 'MAP_RC_OUTCOME_UNKNOWN')
                message = ('Receiver settings changed. Reload the RC Zoom panel before applying.'
                           if code == 'MAP_RC_STALE' else 'Could not verify receiver RC zoom settings.')
                raise map_service.rcact.RcActionError(code, message)
            return {'revision': state['config'][1]}

    zoom = ReceiverZoom()
    map_service.RC_ZOOM.adapter = lambda: zoom

    def receiver_zoom_state(_query=None):
        zoom.readiness_guard.check()
        state = map_service.rc_zoom_state()
        if state.get('target'):
            config = state['bridge_result']['reply']['config']
            state['target'] = [zoom.readiness_guard.target['device_id'], config[1] if config else 0]
        return state

    def apply_receiver_zoom(body):
        error = map_service.rcact.RcActionError
        if set(body) != {'action', 'binding', 'expected_target'} or body['action'] != 'apply':
            raise error('MAP_RC_BAD_ACTION', 'Use Apply to save aircraft RC zoom.')
        target = body['expected_target']
        if (not isinstance(target, list) or len(target) != 2
                or target[0] != zoom.readiness_guard.target['device_id'] or type(target[1]) is not int):
            raise error('RC_TARGET_CHANGED', 'Read settings for the selected receiver before applying.')
        binding = body['binding']
        if not isinstance(binding, dict) or type(binding.get('enabled')) is not bool:
            raise error('RC_ENABLED_REQUIRED', 'Choose whether RC zoom is enabled before applying.')
        binding = map_service.rcact.ZoomBinding.from_dict(binding)
        if binding.source not in AIRCRAFT:
            raise error('MAP_RC_AIRCRAFT_REQUIRED', 'Choose an aircraft RC source.')
        fields = encode(binding)
        fields['field_2'] = int(binding.enabled)
        zoom.configure_map_rc('apply', target[1], fields)
        return receiver_zoom_state()

    widget_server.GET_HANDLERS['/api/rc-zoom'] = receiver_zoom_state
    widget_server.POST_HANDLERS['/api/rc-zoom'] = apply_receiver_zoom
if select_url:
    widget_server.POST_HANDLERS['/api/maps/select-stored'] = select_stored
if select_url or deploy_url:
    map_service.MAP_DEPLOY._deploy = mapster_deploy_job

if deploy_url:
    def deploy_local_package(body):
        if not receiver_bound() or set(body) != {'name'} or not isinstance(body['name'], str):
            raise ReceiverRequired('Select a receiver and a local map package.', code='RECEIVER_REQUIRED')
        return map_service.MAP_DEPLOY.start(body)
    widget_server.POST_HANDLERS['/api/maps/deploy'] = deploy_local_package

def overlay_visibility(body, visible):
    global cached_status
    cached_status = None
    url = show_url if visible else hide_url
    if body != {} or not receiver_bound():
        raise ReceiverRequired('Select the receiver before changing map visibility.', code='RECEIVER_REQUIRED')
    request = Request(url, data=b'{}',
                      headers={'X-Ascent-Widget-Read': status_token, 'Content-Type': 'application/json'})
    try:
        with status_client.open(request, timeout=75 if visible else 20) as response:
            result = json.loads(response.read(8193))
        if result.get('ok') is True and receiver_bound():
            return result
    except (OSError, ValueError, TypeError):
        result = {}
    raise map_service.maptiles.MapTileError(
        result.get('error', 'MAPSTER_VISIBILITY_UNCONFIRMED'), 'The receiver did not confirm the map visibility change.')

if show_url and hide_url:
    widget_server.POST_HANDLERS['/api/maps/show-overlay'] = lambda body: overlay_visibility(body, True)
    widget_server.POST_HANDLERS['/api/maps/hide-overlay'] = lambda body: overlay_visibility(body, False)
widget_server.main()
"""

_MAPSTER_LOCAL_ONLY = """
from map_service import ReceiverRequired
local_actions = {
    '/api/maps/estimate', '/api/maps/build', '/api/maps/delete',
    '/api/maps/resolve-point', '/api/maps/verify', '/api/maps/import',
    '/api/maps/import/browse', '/api/maps/import-overlay',
    '/api/maps/import-overlay/browse', '/api/maps/grg/preview',
    '/api/maps/grg/flatten', '/api/maps/cancel',
}
def unavailable(body):
    raise ReceiverRequired('This action is unavailable in the local Mapster view.',
                           code='MAPSTER_HOST_LOCAL_ONLY')
for path in widget_server.POST_HANDLERS:
    if path not in local_actions:
        widget_server.POST_HANDLERS[path] = unavailable
widget_server.main()
"""

# A reviewed widget may be framed only by this instance of the desktop host.
_EMBEDDED_WIDGET_BOOTSTRAP = """
import os
from pathlib import Path
import re
import sys
sys.argv.pop(0)
sys.path.insert(0, str(Path(sys.argv[0]).parent))
import widget_server
parent_origin = os.environ.pop('ASCENT_WIDGET_PARENT_ORIGIN', '')
if re.fullmatch(r'http://127[.]0[.]0[.]1:[0-9]{1,5}', parent_origin):
    handler = widget_server.HANDLER_NAME
    original_send_header = handler.send_header
    def send_embeddable_header(self, name, value):
        if name == 'Content-Security-Policy':
            value = value.replace("frame-ancestors 'none'", 'frame-ancestors ' + parent_origin)
        return original_send_header(self, name, value)
    handler.send_header = send_embeddable_header
"""
_EMBEDDED_HANDLERS = {'mapster': 'MapsterHandler', 'netrunner': 'NetrunnerHandler', 'picker': 'PickerHandler'}

CURRENT_MAPSTER = replace(
    _MAPSTER, revision='2671451f8ef26736e7898f9e92f5fc6fce2a132c',
    digest='ece1aa644ab4e5b2e75e65e02620221c23e0bfb5ae214f1bb62b6a70bbe18139',
    files=_MAPSTER.files + ('host/caddx_display_profiles.py', 'host/caddx_widget_config.py',
                            'host/mapster_lifecycle.py'),
)

CURRENT_PICKER = replace(
    _PICKER, revision='94ba4e39f68258027a4e6cdb1de0987c6c816ea5',
    digest='a57a57d6cf6ae718ef6722bfcf66cf1fce3cb1367ac6cdc591ded1a654ba4b69',
    files=_PICKER.files + ('host/picker_receiver.py',),
)

LIVE_PICKER = replace(
    CURRENT_PICKER, revision='3f2ca295658a034f7d2db989c84c087e9c83bc54',
    digest='8724a6f30e570682cb663ad8378f49986555f5d67f0badfa81afedbc2fd050e0',
)
CAPABILITIES_PICKER = replace(LIVE_PICKER, revision='2f9a278462fa53351b284e2c0ff2596151702cc6',
    digest='075f3e5ee752c479580da9fa8354cbbf52008e81e13eab56b9c7caa9efab3587')

PROFILE_PICKER = replace(CAPABILITIES_PICKER, revision='66b98509e2d1aa7b36fd8d1392659a746c48fab6',
    digest='80fb0e80c856dd683f2511d443070a5cc882ac2721575980628fda860b993246')
SHARED_PICKER = replace(PROFILE_PICKER, revision='cc430a4bf24b0ba56c36cda629d1eecbcdf67653',
    digest='abf8508f12cd4a49458e9d641fa83aa466dcd1982c90e992e0440b03b5912f9d')
PORTABLE_PICKER = replace(SHARED_PICKER, revision='c92487b73f5f337dd4ccd0ace0f62a7fa455c2a0',
    digest='f91dee4131dbb85046faf602ae99fc586efbb530e8e42383dafcd4d9979b8daf')
VRX_PICKER = replace(PORTABLE_PICKER, revision='160ebda0fdcfdd55449faacd1a5f3e1f9c9a8cb7',
    digest='e2a3a3c9239f99d238c342b0eaf66b938c26570176259ebc5c9d0a26f8d1a2b0')
CONNECTED_PICKER = replace(VRX_PICKER, revision='7b8ab1f5e8f01c7dabd44ffcfda158f6acb7f7e3',
    digest='0e7fd0d3559cc2720f40ffd36c6a5408c6b3faa704e66977ac6942363073510e')
OBSERVER_PICKER = replace(CONNECTED_PICKER, revision='0a901ecadabb2f33712f7760e3f3732212788ca2',
    digest='b9faa066e2b43b3ab7fd6479291b6c5d8b25a0c4d2bd41854749d270547dbfb3')
DISPLAY_PICKER = replace(OBSERVER_PICKER, revision='d1eb173aca0f65616dca828706b7d3e6dea4d67c',
    digest='93aeeac28a9ef3ea97b1ed1286e3cdc77acb8724e10677c4b803d6fd078f868a')
RACK_PICKER = replace(DISPLAY_PICKER, revision='f42db905fdf9be4998c3153eef223a0a87394a02',
    digest='ff5ef33975f54f947d9c72bc23257958b2b5dfc031a40422058fdcb5d75f1ca7')
SPARSE_PICKER = replace(RACK_PICKER, revision='649f35060ac320abff88524954a0fc8af46132a3',
    digest='663d06682f9f1e35f398fa64f5ce01ccac9e6de5328857891f3302841fb917a5')
VISIBILITY_PICKER = replace(SPARSE_PICKER, revision='fada315fdacf074e3ff3f24c6a4a4dd7e3924080',
    digest='99d976beccc28a1c414037c889001bf3f5a142e361c19cacd8346b0042208ec7')
APPLY_PROGRESS_PICKER = replace(VISIBILITY_PICKER, revision='00540acccd35d9b8a6cea670fc239ec28d583018',
    digest='351558ae99faa4424dcf92fb37df9c71ba8652a05c8c4004d6a3ccf53a7fcfa1')
LIVE_OSD_PICKER = replace(APPLY_PROGRESS_PICKER, revision='ac428675ed9092ef3012ebd95415f52ae1902c8c',
    digest='de5c188e64eb99752b063076e6bd215cbc533084c06f9e8e0a4b1993dd030e3e')
HIDDEN_RACK_PICKER = replace(LIVE_OSD_PICKER, revision='561a97e35bb304e1eca6805445ccb86ba0ce0b97',
    digest='4434d3d7642f91c1cf6c33995af8131b081cc13a166d3913c36a93189f72b898')
RUNTIME_PICKERS = (HIDDEN_RACK_PICKER, LIVE_OSD_PICKER, APPLY_PROGRESS_PICKER, VISIBILITY_PICKER, SPARSE_PICKER, RACK_PICKER, DISPLAY_PICKER, OBSERVER_PICKER, CONNECTED_PICKER, VRX_PICKER, PORTABLE_PICKER, SHARED_PICKER, CURRENT_PICKER, LIVE_PICKER, CAPABILITIES_PICKER, PROFILE_PICKER)

CURRENT_NETRUNNER = replace(
    _NETRUNNER, revision='d6cee1a96da706308dc2eb40963ccf5a70a44337',
    digest='0971318348ee7e4d983726611bcada1cae6da11a61b03e9012edde221e92e1bc',
    files=_NETRUNNER.files + ('host/widget_versions.py',),
)

SETUP_NETRUNNER = replace(CURRENT_NETRUNNER, revision='78d4839185256f6fe6ffb259eaebf8f5a157b611',
    digest='7440d2f4806c51a86f084231073e53ba1e4ba0237e09db5c846ab6c70630c5f5')

AP_DEFAULTS_NETRUNNER = replace(SETUP_NETRUNNER, revision='f853ee4452c1c16fabb949142cf49ea68747a463',
    digest='a63142814f1b9f479e796508822c19da21f09af9fb37520845e54d51f4853e8c')
CAPABILITIES_NETRUNNER = replace(AP_DEFAULTS_NETRUNNER, revision='af7f6063c7bb91b4b1d4aa7d11bdc05cb9b0ac55',
    digest='a5816302acc89e3311541c008b46dae71fa86f2053355a7189fe5dede9302876')

CLIENT_LINK_NETRUNNER = replace(CAPABILITIES_NETRUNNER,
    revision='b61dd8ef72f7bc14cc880548e2dfc3289bacb75e',
    digest='f773cc8798dc7ce7d74650f900433eb81c1625a5a81dbca40a6bb08994566422')

PROFILE_NETRUNNER = replace(CLIENT_LINK_NETRUNNER,
    revision='c31757469fc75046908bb56ba0cbf82164a4b0cd',
    digest='54c8f7125931d294c383b9a228b044f41ee379c87bd8e1feb77c2ba492ba9ed3')

OBSERVED_AP_NETRUNNER = replace(PROFILE_NETRUNNER,
    revision='81c0dcce08af08032ed20957270cedd5b842b4f6',
    digest='2e901fab94713717b3e8c26e003949f9e9eef2eede8f3e017e6c2edae580a09c')
USB_POLICY_NETRUNNER = replace(OBSERVED_AP_NETRUNNER,
    revision='7ea5857b14c20449590cfa59db963ea8d823751b',
    digest='3df5268f29b011db3a6657494d0884a801bd002b73a9d4f7cae5595c8e535227')
VRX_WIFI_SETUP_NETRUNNER = replace(USB_POLICY_NETRUNNER,
    revision='ea5bb600b0f21268f296cdf4cc4b3c8892fec911',
    digest='0c415fefb5ac8f684386bb0d251fce755e3e10272f77629ce988aefeba8e0f8b')
VRX_CLIENT_NETRUNNER = replace(VRX_WIFI_SETUP_NETRUNNER,
    revision='f520ae9819612f2e27b44ae34beccfc854329791',
    digest='60a8c15978056e1b23f0ac60f72b71a87874becbbcb526c8254b7147c7cfcaf7')
AP_DEFAULT_NETRUNNER = replace(VRX_CLIENT_NETRUNNER, revision='84570b8e8d60c4813e6794e75f996a54d92f73f0',
    digest='15b56cf23049ee0f90a1d7de9838ec1d895ea8891bd4a548fb83d191a4c011a4')
EMBEDDED_SAVE_NETRUNNER = replace(AP_DEFAULT_NETRUNNER, revision='ae12a431a91ef4c2374304a4681c50a2d30abb09',
    digest='04a93e2c14942cf6b0ccc73671d2439ada1d812bccf149863354448a4a2bd5bf')
STARTUP_RESULT_NETRUNNER = replace(EMBEDDED_SAVE_NETRUNNER, revision='73a31512c9b22697231fb169050541ecd5fb0415',
    digest='c500ed44f16239da992d9ac7d384a9523c0b33b4e0068f28ad9f44f4a4adc283')
STREAM_NETRUNNER = replace(STARTUP_RESULT_NETRUNNER, revision='5640d7dff4efae240d34c235da481563abc524d9',
    digest='b9386cc41da1b8f8c1e95c2e00981f083b30988690bdfee8914160abcf638062')
USB_HELD_NETRUNNER = replace(STREAM_NETRUNNER, revision='f85206e7b51e2d80b583787a9d117b3804ea9312',
    digest='b4f53d58df12ca369cf30792c6db54d8caafbf4546ed1bf91b4ee7825243f39f')
PROFILE_NETRUNNERS = (USB_HELD_NETRUNNER, STREAM_NETRUNNER, STARTUP_RESULT_NETRUNNER, EMBEDDED_SAVE_NETRUNNER, AP_DEFAULT_NETRUNNER, VRX_CLIENT_NETRUNNER, VRX_WIFI_SETUP_NETRUNNER, USB_POLICY_NETRUNNER, OBSERVED_AP_NETRUNNER, PROFILE_NETRUNNER)
RUNTIME_NETRUNNERS = (CURRENT_NETRUNNER, SETUP_NETRUNNER, AP_DEFAULTS_NETRUNNER,
                      CAPABILITIES_NETRUNNER, CLIENT_LINK_NETRUNNER, *PROFILE_NETRUNNERS)

_RUNTIME_CAPABILITIES = """
def operation(connected, eligible=True, reason='receiver_state_required'):
    if not connected:
        return {'available': False, 'reason': 'host_binding_unavailable'}
    return {'available': bool(eligible), 'reason': None if eligible else reason}

def capability_document(session, operations, profile=None, hardware=None):
    if not session or not session.get('boot_id'):
        operations = {name: {'available': False, 'reason': 'receiver_boot_unverified'}
                      for name in operations}
    document = {'schema': 'ascent.widget.runtime-capabilities.v1', 'receiver_session': session,
                'operations': operations}
    if profile is not None and session and session.get('receiver_id') and session.get('boot_id'):
        document['receiver_profile'] = profile
        if (isinstance(hardware, dict) and isinstance(profile, dict) and profile.get('status') == 'matched'
                and hardware.get('schema') == 'ascent.receiver-hardware.v1'
                and hardware.get('definition_id') == profile.get('definition_id')
                and hardware.get('definition_revision') == profile.get('definition_revision')):
            document['receiver_hardware'] = hardware
    return document

"""

_PICKER_RUNTIME = """
import json
import caddx_picker_runtime
import picker_app
from urllib.request import ProxyHandler, Request, build_opener

runtime_url = os.environ.pop('ASCENT_NETRUNNER_NETWORK_URL')
aliases_url = os.environ.pop('ASCENT_PICKER_ALIASES_URL', '')
runtime_enabled = os.environ.pop('ASCENT_PICKER_RUNTIME_ENABLED', '') == '1'
fleet_url = os.environ.pop('ASCENT_PICKER_FLEET_URL', '')
config_url = os.environ.pop('ASCENT_PICKER_CONFIG_URL', '')
config_apply_url = os.environ.pop('ASCENT_PICKER_CONFIG_APPLY_URL', '')
select_url = os.environ.pop('ASCENT_PICKER_SELECT_URL', '')
runtime_token = os.environ.pop('ASCENT_NETRUNNER_NETWORK_TOKEN')
opener = build_opener(ProxyHandler({}))

def read_picker(url):
    request = Request(url, headers={'X-Ascent-Widget-Read': runtime_token})
    with opener.open(request, timeout=15) as response:
        return json.loads(response.read(16385))

class PickerRuntimeView:
    def __init__(self, visibility=None):
        self.visibility = visibility

    def read_t2(self):
        try:
            return read_picker(fleet_url)
        except (OSError, ValueError):
            return {'ok': False, 'reason': 'Could not read the selected receiver fleet.'}

    def picker_status(self):
        try:
            report = read_picker(runtime_url)
            status = caddx_picker_runtime.parse(report['runtime_text'])
            if status.get('result') != 'status':
                raise ValueError('Unexpected Picker reply')
            status['runtime_capabilities'] = picker_capabilities(
                report.get('receiver_session'), status, report.get('receiver_profile'),
                report.get('receiver_hardware'))
            return status
        except (OSError, ValueError, KeyError):
            raise OSError('Could not read Picker runtime on the selected receiver.') from None

    def picker_config_digest(self):
        if not config_url:
            raise OSError('Receiver configuration is unavailable in this view.')
        try:
            return read_picker(config_url)['digest']
        except (OSError, ValueError, KeyError):
            raise OSError('Could not verify the receiver Picker configuration.') from None

    def request(self, target):
        from types import SimpleNamespace
        if not select_url:
            raise caddx_picker_runtime.PickerRequestError(
                'PICKER_SELECT_UNAVAILABLE', 'Manual selection is unavailable.', effects='NONE')
        request = Request(select_url, data=json.dumps({'target': target, 'target_powered': True}).encode(),
                          headers={'X-Ascent-Widget-Read': runtime_token, 'Content-Type': 'application/json'})
        try:
            with opener.open(request, timeout=55) as response:
                result = json.loads(response.read(8193))
        except (OSError, ValueError):
            result = {}
        if result.get('ok') is not True:
            code = result.get('error')
            reasons = {
                'PICKER_FLEET_CHANGED': 'The aircraft is no longer in the receiver fleet. Rescan to check.',
                'PICKER_SELECT_INVALID': 'The requested aircraft identity could not be validated.',
                'RECEIVER_BINDING_CHANGED': 'The selected receiver changed. Reopen Picker to use the new receiver.',
                'DEVICE_BUSY': 'Another receiver operation is in progress.',
            }
            if result.get('effects') == 'NONE':
                raise caddx_picker_runtime.PickerRequestError(
                    code, reasons.get(code, 'Receiver prerequisites could not be verified.'), effects='NONE')
            raise caddx_picker_runtime.PickerRequestError(
                'PICKER_OUTCOME_UNKNOWN', 'The receiver did not confirm the Picker selection.')
        # The desktop service sends the reviewed command. Reuse the existing
        # receipt parser in this widget without forwarding any generated command.
        transport = SimpleNamespace(run=lambda _command, **_: {'stdout': result['runtime_text'], 'exit': 0})
        return caddx_picker_runtime.request(SimpleNamespace(transport=transport), target)

    def compare_and_swap(self, text, expected_digest):
        from types import SimpleNamespace
        change = {'configuration': text, 'expected_digest': expected_digest}
        if self.visibility is not None:
            change['visible'] = self.visibility
        request = Request(config_apply_url, data=json.dumps(change).encode(), headers={'X-Ascent-Widget-Read': runtime_token, 'Content-Type': 'application/json'})
        try:
            with opener.open(request, timeout=45) as response:
                result = json.loads(response.read(8193))
        except (OSError, ValueError):
            raise OSError('Receiver configuration was not confirmed.') from None
        if result.get('ok') is not True:
            reasons = {
                'PICKER_CONFIG_CONFLICT': 'Receiver configuration changed. Refresh and apply again.',
                'PICKER_FLEET_CHANGED': 'Receiver fleet changed. Refresh before applying.',
                'DEVICE_BUSY': 'Another receiver operation is in progress.',
            }
            raise OSError(reasons.get(result.get('error'), 'Receiver configuration was not confirmed.'))
        return SimpleNamespace(**result)

def fleet_aliases():
    try:
        aliases = read_picker(aliases_url)
        return aliases['entries'] if isinstance(aliases.get('entries'), list) else []
    except (OSError, ValueError, TypeError, AttributeError):
        return []

if aliases_url:
    picker_app.fleet_entries = fleet_aliases

def picker_capabilities(session, runtime, profile=None, hardware=None):
    ready = runtime is not None and not runtime.get('busy') and not runtime.get('faulted')
    return capability_document(session, {
        'picker.select': operation(select_url, ready, 'picker_runtime_not_ready'),
        'picker.config.apply': operation(config_apply_url, ready, 'picker_runtime_not_ready'),
    }, profile, hardware)

def picker_document(host_only=False, *, status_only=False):
    report = (picker_app.runtime_status(runtime_view) if status_only else
              picker_app.document(runtime_view, host_only=host_only))
    return picker_attach_capabilities(report)

def picker_attach_capabilities(report):
    runtime = report.get('runtime')
    report['runtime_capabilities'] = (runtime.pop('runtime_capabilities', None) if runtime else None) or picker_capabilities(None, None)
    return report

runtime_view = PickerRuntimeView()
if config_apply_url:
    def apply_picker(body, _receiver):
        if (set(body) - {'visible'} != {'expected_digest', 'target_powered'}
                or body['target_powered'] is not True
                or ('visible' in body and type(body['visible']) is not bool)):
            raise ValueError('Confirm the selected receiver before applying Picker configuration.')
        try:
            return picker_app.config_apply(body, PickerRuntimeView(body.get('visible')))
        except OSError as error:
            return {'ok': False, 'reason': str(error)}

    widget_server.POST_ROUTES['/api/picker/config/apply'] = apply_picker
if select_url:
    widget_server.POST_ROUTES['/api/picker/select'] = lambda body, _rx: picker_app.select(body, runtime_view)
if runtime_enabled:
    widget_server.GET_ROUTES['/api/picker'] = lambda _rx, host: picker_document(host)
    widget_server.GET_ROUTES['/api/picker/runtime'] = lambda _rx, _host: picker_document(status_only=True)
    widget_server.GET_ROUTES['/api/picker/rc'] = lambda _rx, _host: picker_app.rc_status(runtime_view)
    if '/api/picker/ack' in widget_server.POST_ROUTES:
        widget_server.POST_ROUTES['/api/picker/ack'] = lambda body, _rx: picker_attach_capabilities(picker_app.ack(body, runtime_view))
    widget_server.POST_ROUTES['/api/picker/save'] = lambda body, _rx: picker_attach_capabilities(picker_app.save(body, runtime_view))
if fleet_url:
    widget_server.GET_ROUTES['/api/picker/discover'] = lambda _rx, _host: picker_app.discover(runtime_view)
    widget_server.GET_ROUTES['/api/picker/projection'] = lambda _rx, _host: picker_app.projection(runtime_view)

"""

_NETRUNNER_NETWORK = """
import json
import netrunner
from netrunner_host import NetrunnerHost
from urllib.request import ProxyHandler, Request, build_opener
network_url = os.environ.pop('ASCENT_NETRUNNER_NETWORK_URL')
network_token = os.environ.pop('ASCENT_NETRUNNER_NETWORK_TOKEN')
disconnect_url = os.environ.pop('ASCENT_NETRUNNER_CLIENT_DISCONNECT_URL', '')
reconnect_url = os.environ.pop('ASCENT_NETRUNNER_CLIENT_RECONNECT_URL', '')
join_url = os.environ.pop('ASCENT_NETRUNNER_CLIENT_JOIN_URL', '')
scan_url = os.environ.pop('ASCENT_NETRUNNER_SCAN_URL', '')
prepare_url = os.environ.pop('ASCENT_NETRUNNER_PREPARE_URL', '')
startup_url = os.environ.pop('ASCENT_NETRUNNER_STARTUP_READ_URL', '')
startup_save_url = os.environ.pop('ASCENT_NETRUNNER_STARTUP_SAVE_URL', '')
ap_channels_url = os.environ.pop('ASCENT_NETRUNNER_AP_CHANNELS_URL', '')
ap_start_url = os.environ.pop('ASCENT_NETRUNNER_AP_START_URL', '')
ap_stop_url = os.environ.pop('ASCENT_NETRUNNER_AP_STOP_URL', '')
ap_update_url = os.environ.pop('ASCENT_NETRUNNER_AP_UPDATE_URL', '')
startup_install_url = os.environ.pop('ASCENT_NETRUNNER_STARTUP_INSTALL_URL', '')
rtsp_url = os.environ.pop('ASCENT_NETRUNNER_RTSP_SETTINGS_URL', '')
rtsp_save_url = os.environ.pop('ASCENT_NETRUNNER_RTSP_SAVE_URL', '')
rtsp_restore_url = os.environ.pop('ASCENT_NETRUNNER_RTSP_RESTORE_URL', '')
network_opener = build_opener(ProxyHandler({}))
offline_document = NetrunnerHost.document
netrunner_release = json.loads(os.environ.pop('ASCENT_NETRUNNER_RELEASE', '{}'))

def wifi_capabilities(network):
    mode = network.get('observed_wifi_mode')
    wifi = network.get('observed_wifi') or {}
    pending = wifi.get('ap_cleanup_pending') is True
    session = network.get('receiver_session')
    operations = {
        'wifi.client.prepare': operation(prepare_url, mode != 'AP' and not pending, 'access_point_active'),
        'wifi.client.scan': operation(scan_url, mode == 'CLIENT', 'client_mode_required'),
        'wifi.client.disconnect': operation(disconnect_url, mode == 'CLIENT' and wifi.get('associated') is not False,
                                            'active_client_required'),
        'wifi.client.reconnect': operation(reconnect_url, mode == 'CLIENT' and wifi.get('associated') is False,
                                           'idle_client_required'),
        'wifi.client.join': operation(join_url, mode == 'CLIENT' and wifi.get('associated') is False,
                                      'idle_client_required'),
        'wifi.ap.prepare': operation(prepare_url, wifi.get('associated') is not True and not pending,
                                      'wifi_session_active'),
        'wifi.ap.channels': operation(ap_channels_url),
        'wifi.ap.start': operation(ap_start_url, mode != 'AP' and not pending and
                                    wifi.get('associated') is not True, 'wifi_session_active'),
        'wifi.ap.update': operation(ap_update_url, mode == 'AP' and wifi.get('ap_owned') is True,
                                     'owned_access_point_required'),
        'wifi.ap.stop': operation(ap_stop_url, pending, 'owned_access_point_required'),
    }
    policy = (network.get('classic_phone_handoff') or {}).get('automatic_wifi')
    if policy is not None:
        operations['wifi.usb.policy'] = operation(startup_save_url, policy.get('available') is True)
        if policy.get('client_supported') is True:
            operations['wifi.client.startup'] = operation(startup_save_url, policy.get('available') is True)
    return capability_document(session, operations, network.get('receiver_profile'),
                               network.get('receiver_hardware'))

def network_document(self, body=None):
    document = offline_document(self, body)
    if netrunner_release:
        document.update(netrunner_release, provider_control_version=document.get('control_version'),
                        control_version=netrunner_release['release_version'])
    request = Request(network_url, headers={'X-Ascent-Widget-Read': network_token})
    try:
        with network_opener.open(request, timeout=20) as response:
            network = json.loads(response.read(16385))
        observed = netrunner.observe(interfaces_text=network['interfaces_text'])
    except (OSError, ValueError, KeyError):
        return dict(document, runtime_capabilities=wifi_capabilities({}),
                    reason='Could not read the selected receiver network.')
    session = network.get('receiver_session') or {}
    if (session.get('receiver_id') and session.get('boot_id') and network.get('observed_wifi_mode') in (None, 'AP')
            and network.get('observed_access_point') == {'state': 'enabled', 'interface': 'wlan0'}):
        document['observed_access_point'] = network['observed_access_point']
    return dict(document, reachable=True, reason=None, observed=observed,
                runtime_capabilities=wifi_capabilities(network),
                device_name=network['device_name'], serial_number=network.get('serial_number'),
                network_read_only=True, mode_change_available=False,
                wifi_prepare_available=bool(prepare_url),
                client_disconnect_available=bool(disconnect_url and network.get('observed_wifi_mode') == 'CLIENT'
                                                 and (network.get('observed_wifi') or {}).get('associated') is not False),
                client_reconnect_available=bool(reconnect_url and network.get('observed_wifi_mode') == 'CLIENT'
                                                 and (network.get('observed_wifi') or {}).get('associated') is False),
                client_join_available=bool(join_url and network.get('observed_wifi_mode') == 'CLIENT'
                                                 and (network.get('observed_wifi') or {}).get('associated') is False),
                scan_available=bool(scan_url and network.get('observed_wifi_mode') == 'CLIENT'),
                ap_start_available=bool(ap_start_url and network.get('observed_wifi_mode') != 'AP'
                                        and (network.get('observed_wifi') or {}).get('ap_cleanup_pending') is not True
                                        and (network.get('observed_wifi') or {}).get('associated') is not True),
                ap_update_available=bool(ap_update_url and network.get('observed_wifi_mode') == 'AP'
                                         and (network.get('observed_wifi') or {}).get('ap_owned') is True),
                ap_stop_available=bool(ap_stop_url and (network.get('observed_wifi') or {}).get('ap_cleanup_pending') is True),
                startup_policy_available=bool(startup_url),
                startup_policy_save_available=bool(startup_save_url),
                ap_channel_read_available=bool(ap_channels_url),
                startup_policy_install_available=bool(startup_install_url),
                rtsp_settings_available=bool(rtsp_url), rtsp_save_available=bool(rtsp_save_url),
                rtsp_restore_available=bool(rtsp_restore_url),
                classic_phone_handoff=network.get('classic_phone_handoff'),
                observed_wifi_mode=network.get('observed_wifi_mode'),
                observed_wifi=network.get('observed_wifi') or {})

def network_scan(self, body=None):
    if body not in (None, {}):
        return {'ok': False, 'message': 'Invalid Wi-Fi scan request.'}
    request = Request(scan_url, data=b'{}', headers={
        'X-Ascent-Widget-Read': network_token, 'Content-Type': 'application/json',
    })
    try:
        with network_opener.open(request, timeout=45) as response:
            result = json.loads(response.read(65537))
        return {'ok': True, 'networks': netrunner.parse_scan(result['scan_text'])}
    except (OSError, ValueError, KeyError):
        return {'ok': False, 'message': 'Could not scan using the selected receiver’s Wi-Fi client.'}

if scan_url:
    NetrunnerHost.scan = network_scan

def disconnect_client(self, body):
    if body != {}:
        return {'ok': False, 'message': 'Invalid Wi-Fi disconnect request.'}
    return submit_settings(disconnect_url, body, 'Could not confirm Wi-Fi client disconnection.')

if disconnect_url:
    NetrunnerHost.disconnect_client_session = disconnect_client
    widget_server.POST_ROUTES['client/disconnect-session'] = 'disconnect_client_session'

def reconnect_client(self, body):
    if body != {}:
        return {'ok': False, 'message': 'Invalid Wi-Fi reconnect request.'}
    return submit_settings(reconnect_url, body, 'Could not confirm Wi-Fi client reconnection.')

if reconnect_url:
    NetrunnerHost.reconnect_client_session = reconnect_client
    widget_server.POST_ROUTES['client/reconnect-session'] = 'reconnect_client_session'

def join_client(self, body):
    return submit_settings(join_url, self.client_join_parameters(body),
                           'Could not confirm the network joined. Refresh Network to check.', timeout=120)

if join_url:
    NetrunnerHost.join_wifi_client = join_client
    widget_server.POST_ROUTES['client/join-session'] = 'join_wifi_client'

def read_settings(url, body, message):
    if body != {}:
        return {'ok': False, 'message': 'Invalid settings request.'}
    request = Request(url, headers={'X-Ascent-Widget-Read': network_token})
    try:
        with network_opener.open(request, timeout=25) as response:
            return json.loads(response.read(4097))
    except (OSError, ValueError):
        return {'ok': False, 'message': message}

def submit_settings(url, body, message='Save was not confirmed. Read Settings before trying again.', *, timeout=65):
    from urllib.error import HTTPError
    request = Request(url, data=json.dumps(body).encode(), headers={
        'X-Ascent-Widget-Read': network_token, 'Content-Type': 'application/json',
    })
    try:
        with network_opener.open(request, timeout=timeout) as response:
            return json.loads(response.read(4097))
    except HTTPError as error:
        if error.code == 423 and url == startup_save_url:
            return {'ok': False, 'message': 'Save refused. Receiver busy. Refresh Network when the current operation finishes.'}
        return {'ok': False, 'message': message}
    except (OSError, ValueError):
        return {'ok': False, 'message': message}

if prepare_url:
    def prepare_wifi(self, body):
        if not isinstance(body, dict) or set(body) != {'mode'} or body['mode'] not in ('CLIENT', 'AP'):
            return {'ok': False, 'message': 'Choose Client or Access Point.'}
        return submit_settings(prepare_url, body, 'Could not prepare the receiver Wi-Fi. Check the USB connection.')

    NetrunnerHost.prepare_wifi = prepare_wifi
    widget_server.POST_ROUTES['wifi/prepare'] = 'prepare_wifi'

if rtsp_save_url:
    NetrunnerHost.save_rtsp_settings = lambda self, body: submit_settings(rtsp_save_url, body)
    widget_server.POST_ROUTES['rtsp-encoding/save'] = 'save_rtsp_settings'

if rtsp_restore_url:
    NetrunnerHost.restore_rtsp_settings = lambda self, body: submit_settings(rtsp_restore_url, body)
    widget_server.UNAVAILABLE_ROUTES.discard('rtsp-encoding/default')
    widget_server.POST_ROUTES['rtsp-encoding/default'] = 'restore_rtsp_settings'

def read_startup_policy(self, body):
    report = read_settings(startup_url, body, 'Could not read saved Wi-Fi settings.')
    channel_digest = report.pop('startup_channel_digest', None)
    report['install_ready'] = bool(startup_install_url) and isinstance(channel_digest, str)
    return report

def install_startup_policy(self, body):
    from netrunner_persist import build_boot_script
    status = read_settings(startup_url, body, 'Could not read saved Wi-Fi settings.')
    channel_digest = status.get('startup_channel_digest')
    if body != {} or status.get('state') != 'absent' or not isinstance(channel_digest, str):
        return {'ok': False, 'message': 'Startup setup is unavailable for this receiver.'}
    payload = build_boot_script(channel_digest=channel_digest)
    request = Request(startup_install_url, data=json.dumps({'script': payload}).encode(), headers={
        'X-Ascent-Widget-Read': network_token, 'Content-Type': 'application/json',
    })
    try:
        with network_opener.open(request, timeout=55) as response:
            return json.loads(response.read(4097))
    except (OSError, ValueError):
        return {'ok': False, 'message': 'Could not confirm startup setup. Read Startup Policy to check.'}

if startup_url:
    NetrunnerHost.read_startup_policy = read_startup_policy
    widget_server.POST_ROUTES['startup/read-policy'] = 'read_startup_policy'

if startup_url and startup_install_url:
    NetrunnerHost.install_startup_policy = install_startup_policy
    widget_server.POST_ROUTES['startup/install-policy'] = 'install_startup_policy'

if startup_save_url and not startup_url:
    def usb_policy(self, body):
        if type(body.get('enabled')) is not bool or not isinstance(body.get('expected_boot_id'), str):
            return {'ok':False,'message':'Refresh Network to verify the receiver.'}
        data = {'enabled':body['enabled'],'expected_boot_id':body['expected_boot_id']}
        if data['enabled']:
            if 'rtsp_enabled' in body:
                if type(body['rtsp_enabled']) is not bool:
                    return {'ok':False,'message':'Check the RTSP startup choice.'}
                data['rtsp_enabled'] = body['rtsp_enabled']
            if body.get('mode') == 'CLIENT':
                if set(body) != set(data) | {'ssid','passphrase','hidden','mode','usb_timeout_seconds'}:
                    return {'ok':False,'message':'Check the client settings.'}
                request = {k:body[k] for k in ('ssid','passphrase','hidden')}
                data.update(self.client_join_parameters(dict(request,security='wpa2')),
                            mode='CLIENT',usb_timeout_seconds=body['usb_timeout_seconds'])
            else:
                if set(body) != set(data) | {'ssid','passphrase','channel','usb_timeout_seconds'}:
                    return {'ok':False,'message':'Check the Wi-Fi settings.'}
                data.update(self.embedded_ap_parameters({k:body[k] for k in ('ssid','passphrase','channel')}),
                            usb_timeout_seconds=body['usb_timeout_seconds'])
        elif set(body) != set(data):
            return {'ok':False,'message':'Invalid disable request.'}
        return submit_settings(startup_save_url, data, 'Save unconfirmed. Refresh Network before retrying.', timeout=120)
    NetrunnerHost.save_usb_policy = usb_policy
    widget_server.POST_ROUTES['startup/usb-policy'] = 'save_usb_policy'
elif startup_save_url:
    NetrunnerHost.save_startup_policy = lambda self, body: submit_settings(
        startup_save_url, self.startup_policy_parameters(body),
        'Could not confirm startup settings were saved. Read Startup Policy to check.')
    widget_server.POST_ROUTES['startup/save-policy'] = 'save_startup_policy'

if ap_start_url:
    NetrunnerHost.start_access_point = lambda self, body: submit_settings(
        ap_start_url, self.embedded_ap_parameters(body), 'Could not confirm access point startup.')
    widget_server.POST_ROUTES['ap/configure-session'] = 'start_access_point'

if ap_update_url:
    NetrunnerHost.update_access_point = lambda self, body: submit_settings(
        ap_update_url, self.embedded_ap_parameters(body), 'Could not confirm the access point update.')
    widget_server.POST_ROUTES['ap/update-session'] = 'update_access_point'

if ap_stop_url:
    NetrunnerHost.stop_access_point = lambda self, body: submit_settings(
        ap_stop_url, body, 'Could not confirm access point shutdown.')
    widget_server.POST_ROUTES['ap/stop-session'] = 'stop_access_point'

if ap_channels_url:
    NetrunnerHost.read_ap_channels = lambda self, body: read_settings(
        ap_channels_url, body, 'Could not read receiver Wi-Fi channels.')
    widget_server.POST_ROUTES['ap/read-channels'] = 'read_ap_channels'

if rtsp_url:
    NetrunnerHost.rtsp_settings = lambda self, body: read_settings(
        rtsp_url, body, 'Could not read saved encoder settings.')
    widget_server.POST_ROUTES['rtsp-encoding/read'] = 'rtsp_settings'

NetrunnerHost.document = network_document
"""

LIBRARY_ACTIONS_MAPSTER = replace(CURRENT_MAPSTER, receiver_page=True, revision='aa382a8408039dfbe7a930cb150f71ebf23bee87',
    digest='80ff5239e3b138c66664274f691924e823556e5d8d00d7ef0bca6540de3c1012')

SETTINGS_MAPSTER = replace(LIBRARY_ACTIONS_MAPSTER,
    revision='b622635f9016be68616035873a1cff95a4707db9',
    digest='7f3b48eb266e973517d37c88b0be0d4ed93c6550efc20f3104eeb5edd05d9b72')
VRX_MAPSTER = replace(SETTINGS_MAPSTER,
    revision='545bc904ea732eed678e8e58d2ad72b93a6da080',
    digest='0ab5883c523ab710d7ab5e22798e90cf26b81fc5185ea519668a8487c7540140')
INDUSTRIAL_MAPSTER = replace(VRX_MAPSTER,
    revision='6aad8ce49294e7bda5146794a28b3ec60d940095',
    digest='3ebeac84f631958afe5178e1115d3d8a73323b9fed0dbc89609484f48a40c791')
SHARED_MAPSTER = replace(INDUSTRIAL_MAPSTER, revision='a0f44c10f027170e5a7cec660260dc265d9f1bf9',
    digest='98a1d4fcc384e00ce02fd7298b0a20223e3f21dc3319ebf675d1ce44365de8a5')
STATUS_MAPSTER = replace(SHARED_MAPSTER, revision='23af23fc559f4562bdfd9149f663a95aec639004',
    digest='7b2ac2046334d0553612e054188fd61e7f4a91c29bbea997e156ca12ade7a78a')
PANEL_MAPSTER = replace(STATUS_MAPSTER, revision='e56042bdee66fe463365327849b4d9da0db4fd00',
    digest='769f0cda03b99852bd6dd7f0ffc69ca49b71e141b934502f06ab0252309920e8')
MAPSTER_PROVIDERS = (PANEL_MAPSTER, STATUS_MAPSTER, SHARED_MAPSTER, INDUSTRIAL_MAPSTER, VRX_MAPSTER, SETTINGS_MAPSTER, LIBRARY_ACTIONS_MAPSTER)

REVIEWS = {
    f'ascent-{entry.widget}-bench-{entry.build}.zip': entry
    for entry in (_PICKER, *RUNTIME_PICKERS, _NETRUNNER, *RUNTIME_NETRUNNERS, _MAPSTER, CURRENT_MAPSTER, *MAPSTER_PROVIDERS)
}
MAX_VIEW_BYTES = 256 * 1024
_INHERITED_ENV = frozenset({'SYSTEMROOT', 'WINDIR', 'TEMP', 'TMP', 'TMPDIR'})


def verify_view(data, review):
    if sha256(data).hexdigest() != review.digest:
        raise ValueError('Reviewed desktop archive digest differs')


class _NetRunnerNetwork:
    """Expose receiver operations to the reviewed loopback child."""

    def __init__(self, read, read_rtsp=None, update_rtsp=None, read_startup=None, install_startup=None, save_startup=None, read_channels=None, scan=None, disconnect=None, reconnect=None, join=None, start_ap=None, stop_ap=None, update_ap=None, picker_fleet=None, picker_aliases=None, picker_config=None, prepare_wifi=None, picker_select=None, mapster_status=None, mapster_binding=None, mapster_session=None, mapster_catalog=None, mapster_select=None, mapster_visibility=None, mapster_deploy=None, mapster_rc_read=None, mapster_rc_apply=None, mapster_clear_markers=None, mapster_cot_forward=None, mapster_cot_binding=None, mapster_ownship=None):
        token = token_hex(32)
        closed = self.closed = Event()
        guard = Lock()
        writer = Lock()
        startup_pending = Event()

        def check_view():
            if closed.is_set():
                raise AccessDenied('WIDGET_VIEW_CLOSED')

        writes = {}
        if update_rtsp is not None:
            writes['/rtsp-save'] = lambda body: update_rtsp(body, check_view, restore=False)
            writes['/rtsp-restore'] = lambda body: update_rtsp(body, check_view, restore=True)
        if install_startup is not None:
            writes['/startup-install'] = lambda body: install_startup(body, check_view)

        if save_startup is not None:
            writes['/startup-save'] = lambda body: save_startup(body, check_view)

        if prepare_wifi is not None:
            writes['/prepare'] = lambda body: prepare_wifi(body, check_view)

        if scan is not None:
            writes['/scan'] = lambda body: scan(body, check_view)

        if disconnect is not None:
            writes['/disconnect'] = lambda body: disconnect(body, check_view)
        if reconnect is not None:
            writes['/reconnect'] = lambda body: reconnect(body, check_view)
        if join is not None:
            writes['/join'] = lambda body: join(body, check_view)

        if start_ap is not None:
            writes['/ap-start'] = lambda body: start_ap(body, check_view)
        if stop_ap is not None:
            writes['/ap-stop'] = lambda body: stop_ap(body, check_view)
        if update_ap is not None:
            writes['/ap-update'] = lambda body: update_ap(body, check_view)

        if picker_config is not None:
            writes['/picker-config-apply'] = picker_config
        if picker_select is not None:
            writes['/picker-select'] = lambda body: picker_select(body, check_view)

        if mapster_select is not None:
            writes['/mapster-select'] = lambda body: mapster_select(body, check_view)
        if mapster_visibility is not None:
            writes['/mapster-show'] = lambda body: mapster_visibility(body, check_view, visible=True)
            writes['/mapster-hide'] = lambda body: mapster_visibility(body, check_view, visible=False)
        if mapster_deploy is not None:
            def deliver_map(body):
                try:
                    return mapster_deploy(body, check_view)
                except AccessDenied as exc:
                    # Only forward known public transfer codes. A generic HTTP
                    # conflict here hides the actual failure from the widget.
                    if str(exc) not in (
                        'CONNECT_TIMED_OUT', 'MAP_SD_REQUIRED', 'MAP_SPACE_UNKNOWN',
                        'MAP_SPACE_INSUFFICIENT', 'MAP_TRANSFER_UPDATE_REQUIRED',
                        'MAP_CHANGED_OR_UNREADABLE', 'MAPSTER_DATASET_DIGEST_CHANGED',
                        'MAPSTER_DATASET_REJECTED', 'RECEIVER_BINDING_CHANGED', 'DEVICE_BUSY',
                    ):
                        raise
                    return {'ok': False, 'error': str(exc)}

            writes['/mapster-deploy'] = deliver_map
        if mapster_rc_apply is not None:
            writes['/mapster-rc'] = lambda body: mapster_rc_apply(body, check_view)
        if mapster_clear_markers is not None:
            writes['/mapster-clear-markers'] = lambda body: mapster_clear_markers(body, check_view)
        if mapster_ownship is not None:
            writes['/mapster-ownship'] = lambda body: mapster_ownship(body, check_view)
        if mapster_cot_forward is not None:
            writes['/mapster-cot-forward'] = lambda body: mapster_cot_forward(body, check_view)
        routes = {'/network': read}
        if mapster_ownship is not None:
            routes['/mapster-ownship'] = lambda: mapster_ownship(None, check_view)
        if mapster_cot_binding is not None:
            routes['/mapster-cot-binding'] = mapster_cot_binding
        if mapster_rc_read is not None:
            routes['/mapster-rc'] = lambda: mapster_rc_read(check_view)
        if mapster_binding is not None:
            routes['/mapster-binding'] = mapster_binding
        if mapster_session is not None:
            routes['/mapster-session'] = mapster_session
        if mapster_catalog is not None:
            routes['/mapster-catalog'] = mapster_catalog
        if picker_config is not None:
            routes['/picker-config'] = lambda: picker_config(None)
        if picker_fleet is not None:
            routes['/picker-fleet'] = picker_fleet
        if picker_aliases is not None:
            routes['/picker-aliases'] = picker_aliases
        if read_channels is not None:
            routes['/ap-channels'] = lambda: read_channels(check_view)
        if read_startup is not None:
            routes['/startup'] = lambda: read_startup(check_view)
        if read_rtsp is not None:
            routes['/rtsp'] = lambda: read_rtsp(check_view)

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.serve_widget_request()

            def do_POST(self):
                self.serve_widget_request()

            def serve_widget_request(self):
                lengths = self.headers.get_all('Content-Length', [])
                read_request = self.command == 'GET' and self.path in routes
                write_request = self.command == 'POST' and self.path in writes
                limit = {'/startup-install': 16384, '/picker-config-apply': 8192}.get(self.path, 1024)
                tokens = self.headers.get_all('X-Ascent-Widget-Read', [])
                if (not (read_request or write_request) or closed.is_set()
                        or self.headers.get_all('Host') != [self.server.authority]
                        or self.headers.get('Origin') is not None
                        or self.headers.get('Transfer-Encoding') is not None
                        or (read_request and lengths not in ([], ['0']))
                        or (write_request and (len(lengths) != 1 or not re.fullmatch('[0-9]{1,5}', lengths[0])
                                               or not 0 < int(lengths[0]) <= limit
                                               or self.headers.get_all('Content-Type') != ['application/json']))
                        or len(tokens) != 1 or not compare_digest(tokens[0].encode('latin1'), token.encode('ascii'))):
                    self.send_error(403)
                    return
                if read_request and startup_pending.is_set():
                    self.send_error(409)
                    return
                # A startup save can follow an in-flight background read. Reserve
                # the only writer before waiting, so duplicate saves never queue.
                if write_request and not writer.acquire(blocking=False):
                    self.send_error(423 if self.path == '/startup-save' else 409)
                    return
                startup = write_request and self.path == '/startup-save'
                if startup:
                    startup_pending.set()
                try:
                    self.dispatch_request(read_request, write_request, lengths, guard)
                finally:
                    if startup:
                        startup_pending.clear()
                    if write_request:
                        writer.release()

            def dispatch_request(self, read_request, write_request, lengths, guard):
                picker_observation = picker_fleet is not None and read_request and self.path in (
                    '/network', '/picker-fleet', '/picker-config', '/picker-aliases',
                )
                # The Mapster child probes its binding just before and after
                # reading a catalog. Response headers can reach the child
                # before the previous handler has released this lock.
                # Mapster status uses the common /network route after its binding read.
                if write_request and self.path == '/startup-save':
                    locked = guard.acquire(timeout=20)
                elif read_request and (self.path.startswith('/mapster-')
                                     or (mapster_binding is not None and self.path == '/network')):
                    locked = guard.acquire(timeout=0.5)
                else:
                    locked = guard.acquire(timeout=5) if picker_observation else guard.acquire(blocking=False)
                if not locked:
                    self.send_error(423 if self.path == '/startup-save' else 409)
                    return
                try:
                    check_view()
                    # Lock wake order is unspecified. A new poll that wins
                    # the guard must yield before it starts receiver I/O.
                    if read_request and startup_pending.is_set():
                        self.send_error(409)
                        return
                    if write_request:
                        self.connection.settimeout(5)
                        try:
                            body = json.loads(self.rfile.read(int(lengths[0])))
                        except (ValueError, RecursionError):
                            self.send_error(400)
                            return
                        if not isinstance(body, dict):
                            self.send_error(400)
                            return
                        check_view()
                        result = writes[self.path](body)
                    else:
                        result = routes[self.path]()
                    payload = json.dumps(result).encode('utf-8')
                    if closed.is_set() or len(payload) > 16384:
                        self.send_error(409)
                        return
                    self.send_response(200)
                    self.send_header('Content-Type', 'application/json')
                    self.send_header('Cache-Control', 'no-store')
                    self.send_header('Content-Length', str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                except (AccessDenied, CredentialError, OSError, subprocess.TimeoutExpired):
                    self.send_error(409)
                finally:
                    guard.release()

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.server.authority = f'127.0.0.1:{self.server.server_port}'
        self.thread = Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.env = {'ASCENT_NETRUNNER_NETWORK_URL': f'http://{self.server.authority}/network',
                    'ASCENT_NETRUNNER_NETWORK_TOKEN': token}
        if picker_fleet is not None:
            self.env['ASCENT_PICKER_FLEET_URL'] = f'http://{self.server.authority}/picker-fleet'
        if mapster_binding is not None:
            self.env['ASCENT_MAPSTER_BINDING_URL'] = f'http://{self.server.authority}/mapster-binding'
        if mapster_session is not None:
            self.env['ASCENT_MAPSTER_SESSION_URL'] = f'http://{self.server.authority}/mapster-session'
        if mapster_catalog is not None:
            self.env['ASCENT_MAPSTER_CATALOG_URL'] = f'http://{self.server.authority}/mapster-catalog'
        if mapster_rc_read is not None and mapster_rc_apply is not None:
            self.env['ASCENT_MAPSTER_RC_URL'] = f'http://{self.server.authority}/mapster-rc'
        if mapster_clear_markers is not None:
            self.env['ASCENT_MAPSTER_CLEAR_MARKERS_URL'] = f'http://{self.server.authority}/mapster-clear-markers'
        if mapster_ownship is not None:
            self.env['ASCENT_MAPSTER_OWNSHIP_URL'] = f'http://{self.server.authority}/mapster-ownship'
        if mapster_cot_forward is not None:
            self.env['ASCENT_MAPSTER_COT_FORWARD_URL'] = f'http://{self.server.authority}/mapster-cot-forward'
        if mapster_cot_binding is not None:
            self.env['ASCENT_MAPSTER_COT_BINDING_URL'] = f'http://{self.server.authority}/mapster-cot-binding'
        if mapster_select is not None:
            self.env['ASCENT_MAPSTER_SELECT_URL'] = f'http://{self.server.authority}/mapster-select'
        if mapster_deploy is not None:
            self.env['ASCENT_MAPSTER_DEPLOY_URL'] = f'http://{self.server.authority}/mapster-deploy'
        if mapster_visibility is not None:
            self.env['ASCENT_MAPSTER_SHOW_URL'] = f'http://{self.server.authority}/mapster-show'
            self.env['ASCENT_MAPSTER_HIDE_URL'] = f'http://{self.server.authority}/mapster-hide'
        if picker_aliases is not None:
            self.env['ASCENT_PICKER_ALIASES_URL'] = f'http://{self.server.authority}/picker-aliases'
        if picker_config is not None:
            self.env['ASCENT_PICKER_CONFIG_URL'] = f'http://{self.server.authority}/picker-config'
            self.env['ASCENT_PICKER_CONFIG_APPLY_URL'] = f'http://{self.server.authority}/picker-config-apply'
        if picker_select is not None:
            self.env['ASCENT_PICKER_SELECT_URL'] = f'http://{self.server.authority}/picker-select'
        if read_startup is not None:
            self.env['ASCENT_NETRUNNER_STARTUP_READ_URL'] = f'http://{self.server.authority}/startup'
        if install_startup is not None:
            self.env['ASCENT_NETRUNNER_STARTUP_INSTALL_URL'] = f'http://{self.server.authority}/startup-install'
        if save_startup is not None:
            self.env['ASCENT_NETRUNNER_STARTUP_SAVE_URL'] = f'http://{self.server.authority}/startup-save'
        if read_channels is not None:
            self.env['ASCENT_NETRUNNER_AP_CHANNELS_URL'] = f'http://{self.server.authority}/ap-channels'
        if prepare_wifi is not None:
            self.env['ASCENT_NETRUNNER_PREPARE_URL'] = f'http://{self.server.authority}/prepare'
        if scan is not None:
            self.env['ASCENT_NETRUNNER_SCAN_URL'] = f'http://{self.server.authority}/scan'
        if disconnect is not None:
            self.env['ASCENT_NETRUNNER_CLIENT_DISCONNECT_URL'] = f'http://{self.server.authority}/disconnect'
        if reconnect is not None:
            self.env['ASCENT_NETRUNNER_CLIENT_RECONNECT_URL'] = f'http://{self.server.authority}/reconnect'
        if join is not None:
            self.env['ASCENT_NETRUNNER_CLIENT_JOIN_URL'] = f'http://{self.server.authority}/join'
        if start_ap is not None:
            self.env['ASCENT_NETRUNNER_AP_START_URL'] = f'http://{self.server.authority}/ap-start'
        if stop_ap is not None:
            self.env['ASCENT_NETRUNNER_AP_STOP_URL'] = f'http://{self.server.authority}/ap-stop'
        if update_ap is not None:
            self.env['ASCENT_NETRUNNER_AP_UPDATE_URL'] = f'http://{self.server.authority}/ap-update'
        if read_rtsp is not None:
            self.env['ASCENT_NETRUNNER_RTSP_SETTINGS_URL'] = f'http://{self.server.authority}/rtsp'
        if update_rtsp is not None:
            self.env['ASCENT_NETRUNNER_RTSP_SAVE_URL'] = f'http://{self.server.authority}/rtsp-save'
            self.env['ASCENT_NETRUNNER_RTSP_RESTORE_URL'] = f'http://{self.server.authority}/rtsp-restore'

    def close(self):
        self.closed.set()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()


def migrate_picker_preferences(config_root):
    """Copy the Industrial Picker store into its isolated directory once."""
    config_root = Path(config_root)
    source = config_root.parent / 'ascent_picker.json'
    target = config_root / 'Ascent Control' / source.name
    if target.exists():
        return
    try:
        with source.open('rb') as stream:
            payload = stream.read(65537)
        if len(payload) > 65536:
            return
        document = json.loads(payload)
        if (not isinstance(document, dict) or document.get('schema') != 'ascent.picker.v1'
                or not isinstance(document.get('config'), dict)):
            return
    except (OSError, ValueError):
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=target.parent, delete=False) as stream:
        temporary = Path(stream.name)
        stream.write(payload)
    try:
        os.link(temporary, target)
    except FileExistsError:
        pass
    finally:
        temporary.unlink(missing_ok=True)


class RunningView:
    def __init__(self, data, review, config_root, *, release=None, parent_origin=None, binding=None, netrunner_network=None, netrunner_rtsp=None, netrunner_rtsp_update=None, netrunner_startup=None, netrunner_startup_install=None, netrunner_startup_save=None, netrunner_ap_channels=None, netrunner_scan=None, netrunner_prepare_wifi=None, netrunner_disconnect=None, netrunner_reconnect=None, netrunner_join=None, netrunner_ap_start=None, netrunner_ap_stop=None, netrunner_ap_update=None, picker_runtime=None, picker_fleet=None, picker_aliases=None, picker_config=None, picker_select=None, mapster_cot_binding=None, mapster_cot_forward=None, mapster_reads=None, mapster_operations=None):
        self.process = None
        self.network = None
        self.release = release
        self.binding = binding
        self.directory = TemporaryDirectory(prefix='ascent-reviewed-view-')
        try:
            root = Path(self.directory.name).resolve()
            with ZipFile(BytesIO(data)) as bundle:
                for name in review.files:
                    target = root / name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(bundle.read(name))
            # No receiver, SSH settings or desktop secrets cross this boundary.
            env = {key: value for key, value in os.environ.items() if key.upper() in _INHERITED_ENV}
            env['LOCALAPPDATA'] = str(config_root.absolute())
            if parent_origin is not None:
                env['ASCENT_WIDGET_PARENT_ORIGIN'] = parent_origin
            bootstrap = _EMBEDDED_WIDGET_BOOTSTRAP.replace('HANDLER_NAME', _EMBEDDED_HANDLERS[review.widget])
            launch = [sys.executable, '-I', '-B']
            if review.widget == 'mapster':
                private_data = str(config_root.absolute() / 'Mapster')
                env.update(MAPSTER_GROUND_IP='', MAPSTER_DATA_DIR=private_data,
                           HOME=private_data, USERPROFILE=private_data)
                if mapster_reads is not None and binding is not None and review in MAPSTER_PROVIDERS:
                    current, session, status = mapster_reads
                    self.network = _NetRunnerNetwork(status, mapster_binding=current, mapster_session=session, **(mapster_operations or {}),
                                                     mapster_cot_binding=mapster_cot_binding,
                                                     mapster_cot_forward=mapster_cot_forward)
                    env.update(self.network.env)
                    bootstrap += _RUNTIME_CAPABILITIES + _MAPSTER_HOST_ONLY
                elif mapster_cot_binding is not None and mapster_cot_forward is not None:
                    self.network = _NetRunnerNetwork(lambda: {}, mapster_cot_forward=mapster_cot_forward,
                                                     mapster_cot_binding=mapster_cot_binding)
                    env.update(self.network.env)
                    bootstrap += _RUNTIME_CAPABILITIES + _MAPSTER_HOST_ONLY
                else:
                    bootstrap += _MAPSTER_LOCAL_ONLY
            else:
                if release:
                    env['ASCENT_NETRUNNER_RELEASE'] = json.dumps(release)
                if review in RUNTIME_NETRUNNERS and binding is not None and netrunner_network is not None:
                    self.network = _NetRunnerNetwork(netrunner_network, netrunner_rtsp, netrunner_rtsp_update,
                                                    netrunner_startup, netrunner_startup_install,
                                                    netrunner_startup_save, netrunner_ap_channels, netrunner_scan,
                                                    netrunner_disconnect, netrunner_reconnect, netrunner_join,
                                                    netrunner_ap_start, netrunner_ap_stop, netrunner_ap_update,
                                                    prepare_wifi=netrunner_prepare_wifi)
                    env.update(self.network.env)
                    bootstrap += _RUNTIME_CAPABILITIES + _NETRUNNER_NETWORK
                if review in RUNTIME_PICKERS and (picker_aliases is not None or
                                                   (binding is not None and picker_runtime is not None)):
                    runtime_enabled = binding is not None and picker_runtime is not None
                    self.network = _NetRunnerNetwork(
                        picker_runtime if runtime_enabled else dict,
                        picker_fleet=picker_fleet if runtime_enabled else None, picker_aliases=picker_aliases,
                        picker_config=picker_config if runtime_enabled else None,
                        picker_select=picker_select if runtime_enabled else None)
                    env.update(self.network.env)
                    if runtime_enabled:
                        env['ASCENT_PICKER_RUNTIME_ENABLED'] = '1'
                    bootstrap += _RUNTIME_CAPABILITIES + _PICKER_RUNTIME
                bootstrap += '\nwidget_server.main()'
            launch += ['-c', bootstrap]
            self.process = subprocess.Popen(
                launch + [str(root / _SERVER), '--parent-pipe'],
                cwd=root, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            line = Queue(maxsize=1)

            def read_announcement():
                try:
                    line.put(self.process.stdout.readline(128))
                except (OSError, ValueError, AttributeError):
                    line.put(b'')

            Thread(target=read_announcement, daemon=True).start()
            try:
                match = re.fullmatch(rb'http://127\.0\.0\.1:(\d{1,5})/\r?\n', line.get(timeout=6))
            except Empty:
                match = None
            if not match or not 0 < int(match[1]) <= 65535 or self.process.poll() is not None:
                raise OSError('Reviewed desktop view did not announce a loopback address')
            self.url = f'http://127.0.0.1:{int(match[1])}/'
        except Exception:
            self.close()
            raise

    def close(self):
        if self.network is not None:
            self.network.close()
            self.network = None
        if self.process is not None:
            self.process.stdin.close()
            try:
                self.process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
            self.process.stdout.close()
        self.directory.cleanup()


def read_view(library, name, release_sha256=None):
    """Check the selected package before receiver access and again on launch."""
    review = REVIEWS.get(name)
    if review is None:
        raise ValueError('Unknown reviewed desktop view')
    release = None
    with open_folder(library) as folder:
        data = folder.read(name, folder.stat(name), MAX_VIEW_BYTES)
        verify_view(data, review)
        if review in MAPSTER_PROVIDERS and review not in (SETTINGS_MAPSTER, LIBRARY_ACTIONS_MAPSTER):
            from .mapster_lifecycle import version_for_digest
            from .tracker_bench import verify_provider_import
            verify_provider_import(folder, 'mapster', version_for_digest(review.digest), data)
        if review in RUNTIME_PICKERS:
            from .picker_unload import provider_release, EXTRA_RELEASES
            from .tracker_bench import verify_provider_import
            selected = provider_release(review.digest)
            if selected and selected.version in EXTRA_RELEASES:
                verify_provider_import(folder, 'picker', selected.version, data)
        if review in PROFILE_NETRUNNERS:
            from .tracker_bench import netrunner_view_release
            release = netrunner_view_release(folder, review, data)
    if release_sha256 is not None and (not release or release['release_sha256'] != release_sha256):
        raise ValueError('NetRunner package changed after discovery')
    return data, review, release


class ReviewedViews:
    """Own only runtimes in REVIEWS and stop them with the desktop host."""

    def __init__(self):
        self._lock = Lock()
        self._running = {}
        self._closed = False

    def status(self):
        with self._lock:
            return [{'id': REVIEWS[name].widget, 'name': name, 'build': REVIEWS[name].build,
                     'url': view.url, **(view.release or {}),
                     **({'receiver': view.binding[1]} if view.binding else {}),
                     **({'receiver_boot_id': view.binding[2],
                         'selection_epoch': view.binding[0].selection_epoch}
                        if REVIEWS[name].receiver_page and view.binding and len(view.binding) == 3 else {})}
                    for name, view in self._running.items()
                    if view.process.poll() is None]

    def load(self, library, config_root, name, *, release_sha256=None, parent_origin=None, binding=None, netrunner_network=None, netrunner_rtsp=None, netrunner_rtsp_update=None, netrunner_startup=None, netrunner_startup_install=None, netrunner_startup_save=None, netrunner_ap_channels=None, netrunner_scan=None, netrunner_prepare_wifi=None, netrunner_disconnect=None, netrunner_reconnect=None, netrunner_join=None, netrunner_ap_start=None, netrunner_ap_stop=None, netrunner_ap_update=None, picker_runtime=None, picker_fleet=None, picker_aliases=None, picker_config=None, picker_select=None, mapster_cot_binding=None, mapster_cot_forward=None, mapster_reads=None, mapster_operations=None):
        data, review, release = read_view(library, name, release_sha256)
        with self._lock:
            if self._closed:
                raise OSError('Desktop widget host is closed')
            current = self._running.get(name)
            if (current is not None and current.process.poll() is None
                    and current.binding == binding and current.release == release):
                return
            if current is not None:
                self._running.pop(name).close()
            self._running[name] = RunningView(data, review, config_root, release=release, parent_origin=parent_origin,
                                               binding=binding, netrunner_network=netrunner_network,
                                               netrunner_rtsp=netrunner_rtsp, netrunner_rtsp_update=netrunner_rtsp_update,
                                               netrunner_startup=netrunner_startup,
                                               netrunner_startup_install=netrunner_startup_install,
                                               netrunner_startup_save=netrunner_startup_save,
                                               netrunner_ap_channels=netrunner_ap_channels, netrunner_scan=netrunner_scan,
                                               netrunner_prepare_wifi=netrunner_prepare_wifi,
                                               netrunner_disconnect=netrunner_disconnect,
                                               netrunner_reconnect=netrunner_reconnect,
                                               netrunner_join=netrunner_join, netrunner_ap_start=netrunner_ap_start,
                                               netrunner_ap_stop=netrunner_ap_stop, netrunner_ap_update=netrunner_ap_update,
                                               picker_runtime=picker_runtime, picker_fleet=picker_fleet,
                                               picker_aliases=picker_aliases, picker_config=picker_config, picker_select=picker_select,
                                               mapster_cot_binding=mapster_cot_binding, mapster_cot_forward=mapster_cot_forward,
                                               mapster_reads=mapster_reads, mapster_operations=mapster_operations)
            if review.widget == 'netrunner':
                # Retire the previous provider only after the replacement starts.
                for old in tuple(self._running):
                    if old != name and REVIEWS[old].widget == 'netrunner':
                        self._running.pop(old).close()

    def unload(self, name):
        with self._lock:
            view = self._running.pop(name, None)
            if view is not None:
                view.close()

    def close(self):
        with self._lock:
            self._closed = True
            views, self._running = self._running, {}
            for view in views.values():
                view.close()
