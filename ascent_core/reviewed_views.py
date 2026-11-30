"""Host-only loopback views admitted by exact public-source archive digests."""

from dataclasses import dataclass, replace
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
from queue import Empty, Queue
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Lock, Thread
from zipfile import ZipFile

from .widget_catalog_io import open_folder


@dataclass(frozen=True)
class Review:
    widget: str
    revision: str
    digest: str
    files: tuple[str, ...]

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

REVIEWS = {
    f'ascent-{entry.widget}-bench-{entry.build}.zip': entry
    for entry in (_PICKER, _NETRUNNER, _MAPSTER, CURRENT_MAPSTER)
}
MAX_VIEW_BYTES = 256 * 1024
_INHERITED_ENV = frozenset({'SYSTEMROOT', 'WINDIR', 'TEMP', 'TMP', 'TMPDIR'})


def verify_view(data, review):
    if sha256(data).hexdigest() != review.digest:
        raise ValueError('Reviewed desktop archive digest differs')


class RunningView:
    def __init__(self, data, review, config_root, *, parent_origin=None):
        self.process = None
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
                bootstrap += _MAPSTER_HOST_ONLY
            else:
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
        if self.process is not None:
            self.process.stdin.close()
            try:
                self.process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
            self.process.stdout.close()
        self.directory.cleanup()


class ReviewedViews:
    """Own only runtimes in REVIEWS and stop them with the desktop host."""

    def __init__(self):
        self._lock = Lock()
        self._running = {}
        self._closed = False

    def status(self):
        with self._lock:
            return [{'id': REVIEWS[name].widget, 'name': name, 'build': REVIEWS[name].build,
                     'url': view.url} for name, view in self._running.items()
                    if view.process.poll() is None]

    def load(self, library, config_root, name, *, parent_origin=None):
        review = REVIEWS.get(name)
        if review is None:
            raise ValueError('Unknown reviewed desktop view')
        with open_folder(library) as folder:
            data = folder.read(name, folder.stat(name), MAX_VIEW_BYTES)
        verify_view(data, review)
        with self._lock:
            if self._closed:
                raise OSError('Desktop widget host is closed')
            current = self._running.get(name)
            if current is not None and current.process.poll() is None:
                return
            if current is not None:
                self._running.pop(name).close()
            self._running[name] = RunningView(data, review, config_root, parent_origin=parent_origin)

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
