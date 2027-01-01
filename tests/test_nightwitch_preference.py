"""Exercise the host preference through the desktop HTTP entry point."""
import http.client
import json
import sys
import threading
from contextlib import contextmanager
import pytest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "runtime"))
import dev_harness as desktop


@contextmanager
def desktop_server():
    with desktop.AscentHTTPServer(("127.0.0.1", 0), desktop.Handler) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            worker.join()


def request(port, method, path, data=None, token=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        headers = {"Content-Type": "application/json"}
        if token is not None:
            headers["X-Ascent-Host-Token"] = token
        conn.request(method, path, json.dumps(data) if data is not None else None, headers)
        response = conn.getresponse()
        return response.status, json.load(response)
    finally:
        conn.close()


def test_boot_preference_survives_restart_and_base_edition(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(desktop, "APP_EDITION", desktop.EDITION_ACPLUS)
    endpoint = "/api/settings/nightwitch"
    desktop.local_settings.set_auto_connect(True)
    with desktop_server() as port:
        assert request(port, "GET", "/api/app")[1]["nightwitch_enabled"] is True
        assert request(port, "POST", endpoint, {"enabled": False}) == (
            200, {"ok": True, "nightwitch_enabled": False})
        for invalid in ({"enabled": "false"}, {"enabled": 0}, {}, []):
            assert request(port, "POST", endpoint, invalid)[0] == 400
    with desktop_server() as port:
        assert request(port, "GET", "/api/app")[1]["nightwitch_enabled"] is False
        monkeypatch.setattr(desktop, "APP_EDITION", desktop.EDITION_AC)
        assert request(port, "GET", "/api/app")[1]["nightwitch_enabled"] is False
        assert request(port, "POST", endpoint, {"enabled": True})[0] == 200
        assert desktop.local_settings.nightwitch_enabled() is True
        monkeypatch.setattr(desktop, "APP_EDITION", desktop.EDITION_ACPLUS)
        assert request(port, "POST", endpoint, {"enabled": True})[0] == 200
        assert request(port, "GET", "/api/app")[1]["nightwitch_enabled"] is True
    assert desktop.local_settings.auto_connect() is True


def test_panel_assignments_by_mode(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(desktop, "APP_EDITION", desktop.EDITION_ACPLUS)
    endpoint = "/api/settings/panel-assignment"
    edit = {"mode": "default", "button": "center", "action": "wifi"}
    with desktop_server() as port:
        assert request(port, "POST", endpoint, edit)[0] == 200
        for invalid in (dict(edit, action="start"), dict(edit, mode=[]), dict(edit, button="middle"), []):
            assert request(port, "POST", endpoint, invalid)[0] == 400
    with desktop_server() as port:
        profiles = request(port, "GET", "/api/app")[1]["front_panel_profiles"]
        assert profiles["default"]["bindings"]["center"] == "wifi"
        assert profiles["tracker"]["bindings"]["center"] == "elevation"
        desktop.local_settings.set_nightwitch_enabled(False)
        assert request(port, "POST", endpoint, edit)[0] == 403
        desktop.local_settings.set_nightwitch_enabled(True)
        monkeypatch.setattr(desktop, "APP_EDITION", desktop.EDITION_AC)
        assert request(port, "POST", endpoint, edit)[0] == 403


def test_tracker_startup_inventory_uses_the_enabled_hook(tmp_path):
    import subprocess
    from ascent_core.service_receiver import _TRACKER_BOOT_INVENTORY

    root = tmp_path / "usrdata/ascent/widgets/tracker"
    hook = tmp_path / "etc/init.d/S99ztracker"
    hook.parent.mkdir(parents=True)
    (tmp_path / "usrdata").mkdir()
    probe = _TRACKER_BOOT_INVENTORY.replace("/etc/init.d", str(hook.parent)).replace(
        "/usrdata", str(tmp_path / "usrdata"))

    def observe():
        result = subprocess.run(["sh", "-c", probe], capture_output=True, text=True)
        return result.stdout.strip() if result.returncode == 0 else None

    assert observe() == "absent"
    root.mkdir(parents=True)
    assert observe() is None
    for name in ("S99ztracker", "tracker-ingress", "python/bin/python3.11", "uart-session", "host/receiver_ingress.py"):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch(mode=0o755)
    assert observe() == "installed"
    hook.symlink_to(root / "S99ztracker")
    assert observe() == "startup"
    saved = hook.with_name('.acplus-tracker-paused')
    hook.rename(saved)
    assert observe() == "paused"
    saved.rename(hook)
    hook.unlink()
    hook.symlink_to(root / "unknown")
    assert observe() is None


def test_auto_build_rechecks_selected_receiver_and_boot(tmp_path, monkeypatch):
    import front_panel_firmware
    token = "7" * 64
    monkeypatch.setattr(desktop, "_HOST_SESSION_TOKEN", token)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(desktop, "APP_EDITION", desktop.EDITION_ACPLUS)
    report = {"ok": True, "receiver": {"device_id": "WF"}, "receiver_session": {"boot_id": "A"},
              "tracker_boot": {"startup": True}}
    monkeypatch.setattr(desktop, "netrunner_widget_status", lambda: report)
    monkeypatch.setattr(front_panel_firmware, "build", lambda mode: {"mode": mode})
    body = {"mode": "automatic", "receiver": {"device_id": "WF"}, "session": {"boot_id": "A"}}
    with desktop_server() as port:
        assert request(port, "POST", "/api/front-panel/build", body)[0] == 403
        def build():
            return request(port, "POST", "/api/front-panel/build", body, token=token)
        preview = {"mode": "preview", "costume": "C01", "bindings": {}}
        monkeypatch.setattr(front_panel_firmware, "preview_shared", lambda costume, bindings: preview)
        assert request(port, "POST", "/api/front-panel/build", preview, token=token) == (200, preview)
        assert request(port, "POST", "/api/front-panel/build", dict(preview, path="x"), token=token)[0] == 400
        assert build() == (200, {"mode": "tracker"})
        body["expected_mode"] = "tracker"
        report["tracker_boot"]["startup"] = False
        assert build()[0] == 409
        body["expected_mode"] = "default"
        assert build() == (200, {"mode": "default"})
        report["receiver_session"]["boot_id"] = "B"
        assert build()[0] == 409
        report["receiver_session"]["boot_id"] = "A"
        report["receiver"]["device_id"] = "HF"
        assert build()[0] == 409
        report["receiver"]["device_id"] = "WF"
        report["tracker_boot"] = None
        assert build()[0] == 409


def test_panel_updater_probe_is_read_only(tmp_path):
    import hashlib
    import os
    import subprocess
    from ascent_core.service_receiver import _PANEL_UPDATER_INVENTORY

    stage = tmp_path / "fw"
    stage.mkdir()
    wrapper = tmp_path / "esp_upgrade.sh"
    wrapper.write_text("exit 1\n")
    for name, script in (("esp_upgrade", "touch called"), ("GlassesUI", "touch called"),
                         ("pidof", "exit 1")):
        path = tmp_path / name
        path.write_text("#!/bin/sh\n" + script)
        path.chmod(0o755)
    probe = _PANEL_UPDATER_INVENTORY.replace("/ar8030soc/", str(tmp_path) + "/").replace(
        "/tmp/esp/lock", str(tmp_path / "lock")).replace("/dev/ttyS0", "/dev/null")

    def observe():
        result = subprocess.run(["sh", "-c", probe], cwd=tmp_path, capture_output=True, text=True,
                                env={**os.environ, "PATH": str(tmp_path) + ":" + os.environ["PATH"]})
        return result.stdout.strip() if result.returncode == 0 else None

    assert observe() == "present " + hashlib.sha256(wrapper.read_bytes()).hexdigest()
    image = stage / "esp_fw_1_2_3.bin"
    image.write_bytes(b"existing image")
    assert observe() == "staged"
    lock = tmp_path / "lock"
    lock.touch()
    assert observe() == "busy"
    assert lock.exists() and image.read_bytes() == b"existing image"
    import socket
    sockpath = tmp_path / "panel-reply.sock"
    probe = probe.replace("/tmp/ascent-tracker/panel-reply.sock", str(sockpath))
    lock.write_text("tracker:123\n")
    assert observe() == "busy"
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as bridge:
        bridge.bind(str(sockpath))
        assert observe() == "tracker"
    lock.unlink()
    image.unlink()
    wrapper.unlink()
    assert observe() is None
    assert not (tmp_path / "called").exists()


def test_aat_console_queries_only_identity_and_saved_peer():
    from tracker_pairing import read_console

    class Console:
        commands = []
        replies = {b'mac\n': b'other traffic\n' + bytes([2, 3, 4, 5, 6, 7]).hex(':').upper().encode('ascii') + b'\r\n',
                   b'peer?\n': b'peer ' + bytes([2, 3, 4, 5, 6, 8]).hex(':').upper().encode('ascii') + b'\r\n'}

        def write(self, command):
            self.commands.append(command)
            self.pending = iter(self.replies[command])

        def read_some(self, count):
            return bytes([next(self.pending)])

    console = Console()
    assert read_console(console) == {'local': bytes([2, 3, 4, 5, 6, 7]).hex(':').upper(), 'saved': bytes([2, 3, 4, 5, 6, 8]).hex(':').upper()}
    assert console.commands == [b'mac\n', b'peer?\n']
    console.replies[b'peer?\n'] = b'peer none\n'
    assert read_console(console)['saved'] == 'none'
    console.replies[b'peer?\n'] = b'peer unavailable\n'
    assert read_console(console)['saved'] == 'unavailable'


def test_aat_read_requires_acplus_host_session(monkeypatch):
    import tracker_pairing
    token = "3" * 64
    monkeypatch.setattr(desktop, "_HOST_SESSION_TOKEN", token)
    monkeypatch.setattr(desktop, "APP_EDITION", desktop.EDITION_ACPLUS)
    monkeypatch.setattr(tracker_pairing, "usb_ports", lambda: [])
    endpoint = "/api/tracker/aat-read"
    with desktop_server() as port:
        assert request(port, "POST", endpoint, {"action": "list"})[0] == 403
        assert request(port, "POST", endpoint, {"action": "list"}, token=token) == (200, {"ok": True, "ports": []})
        assert request(port, "POST", endpoint, {"action": "read", "port": "COM10"}, token=token)[0] == 409
        monkeypatch.setattr(desktop, "APP_EDITION", desktop.EDITION_AC)
        assert request(port, "POST", endpoint, {"action": "list"}, token=token)[0] == 403


def test_panel_recovery_bound_to_selected_max():
    from types import SimpleNamespace
    import pytest
    from ascent_core.service_access import AccessDenied
    from ascent_core.service_receiver import ReceiverService

    target = SimpleNamespace(device_name='Ascent_VRX_MAX_WF')
    selected = {'device_id': 'fixture'}
    calls = []
    reply = {'rc': 0}

    def read(lease, command, timeout):
        assert 'panel_station.read_recovery()' in command
        calls.append(command)
        return reply

    @contextmanager
    def enrolled(device, key_type):
        assert device is target
        yield SimpleNamespace(check=lambda: calls.append('checked'))

    service = SimpleNamespace(_require=lambda: None, _selector=SimpleNamespace(capture=lambda: target),
        _widget_target_document=lambda device: selected, enrolled=enrolled,
        _transport=SimpleNamespace(_run_reviewed_widget_command=read))
    probe = ReceiverService.panel_recovery_inventory
    with pytest.raises(AccessDenied, match='RECEIVER_BINDING_CHANGED'):
        probe(service, reviewed_target={})
    target.device_name = 'Ascent_VRX_Pro'
    assert probe(service, reviewed_target=selected) is None
    assert not calls
    for model in ['HF', 'WF']:
        target.device_name = 'Ascent_VRX_MAX_' + model
        for mode, stock in [('default', '1.18.4'), ('tracker', '1.18.5'), ('tracker', None)]:
            data = dict(mode=mode, stock=stock)
            reply['stdout'] = json.dumps(data)
            assert probe(service, reviewed_target=selected) == data
            assert calls[-1] == 'checked'
    for bad in ['{}', 'broken', '{"stock":"1.18.6","mode":"default"}',
                '{"stock":null,"mode":"stock"}', 'x' * 129]:
        reply['stdout'] = bad
        assert probe(service, reviewed_target=selected) is None
    reply.update(rc=1, stdout=json.dumps(data))
    assert probe(service, reviewed_target=selected) is None


def test_factory_transition_requires_confirmed_current_receiver_and_free_uart(tmp_path, monkeypatch):
    from types import SimpleNamespace
    token = '5' * 64
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    monkeypatch.setattr(desktop, '_HOST_SESSION_TOKEN', token)
    monkeypatch.setattr(desktop, 'APP_EDITION', desktop.EDITION_ACPLUS)
    calls = []
    session = {'boot_id': '12345678-1234-1234-1234-123456789abc'}
    updater = {'state': 'present'}
    startup = {'startup': False}
    def change(**kwargs):
        calls.append(kwargs)
        return {'ok': True, 'factory_version': '1.18.4'}
    service = SimpleNamespace(widget_manager_session=lambda **kw: (None, session),
        panel_updater_inventory=lambda **kw: updater, tracker_boot_inventory=lambda **kw: startup,
        restore_factory_panel=change, probe_factory_panel=lambda **kw: dict(ok=True, factory_version="1.18.5"))
    monkeypatch.setattr(desktop, '_receiver_service', lambda: service)
    with desktop_server() as port:
        body = dict(receiver={'device_id': 'WF'}, confirmed=True, boot_id=session['boot_id'])
        def post(data=body, auth=token):
            return request(port, 'POST', '/api/front-panel/factory', data, token=auth)
        def probe(data=body, auth=token):
            return request(port, 'POST', '/api/front-panel/probe', data, token=auth)
        assert probe(auth=None)[0] == 403
        assert probe(dict(body, boot_id='stale'))[0] == 409
        assert probe(dict(body, confirmed=False))[0] == 400
        updater['state'] = 'tracker_legacy'
        assert probe()[0] == 409
        updater['state'] = 'present'
        assert probe() == (200, {'ok': True, 'factory_version': '1.18.5'})
        from ascent_core.service_access import AccessDenied
        def release_failure(**kwargs):
            raise AccessDenied('PANEL_UART_RELEASE_UNVERIFIED')
        service.probe_factory_panel = release_failure
        assert probe() == (409, {'ok': False, 'error': 'PANEL_UART_RELEASE_UNVERIFIED'})
        assert post()[0] == 403
        desktop.local_settings.set_nightwitch_enabled(False)
        assert probe()[0] == 403
        assert post(auth=None)[0] == 403
        assert post(dict(body, confirmed=False))[0] == 400
        assert post(dict(body, boot_id='stale'))[0] == 409
        for state in ('tracker', 'busy', 'staged', None):
            updater['state'] = state
            assert post()[0] == 409
        updater['state'] = 'present'
        startup['startup'] = True
        assert post()[0] == 409
        startup['startup'] = False
        assert not calls
        assert post() == (200, {'ok': True, 'factory_version': '1.18.4'})
        assert calls == [dict(reviewed_target=body['receiver'], boot_id=session['boot_id'])]
        monkeypatch.setattr(desktop, 'APP_EDITION', desktop.EDITION_AC)
        assert post()[0] == 403


@pytest.mark.parametrize('terminal', ['verified', 'filename_rejected'])
def test_push_requires_bound_build_and_blocks_replay(tmp_path, monkeypatch, terminal):
    from types import SimpleNamespace
    import front_panel_firmware as fw
    token = '7'*64
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    monkeypatch.setattr(desktop, '_HOST_SESSION_TOKEN', token)
    monkeypatch.setattr(desktop, 'APP_EDITION', desktop.EDITION_ACPLUS)
    session = {'boot_id': '12345678-1234-1234-1234-123456789abc'}
    calls = []
    state = ['pending']
    def push(**kwargs):
        assert kwargs['image'] == b'fixture' and kwargs['patch'] == '4'
        kwargs['reserve']('d'*32)
        calls.append('push')
    def status(**kwargs):
        assert kwargs['transaction']=='d'*32
        return state[0]
    service = SimpleNamespace(widget_manager_session=lambda **kw: (None, session),
        panel_updater_inventory=lambda **kw: dict(state='present'), tracker_boot_inventory=lambda **kw: dict(startup=False),
        push_panel=push, panel_transfer_status=status)
    monkeypatch.setattr(desktop,'_receiver_service',lambda: service)
    monkeypatch.setattr(fw,'transfer_image',lambda *a, **kw: b'fixture')
    with desktop_server() as port:
        base = dict(receiver={'device_id':'max'},boot_id=session['boot_id'])
        body = dict(base,mode='tracker',sha256='b'*64,partner=None,factory_version='1.18.4',confirmed=True)
        def post(data=body, auth=token):
            return request(port,'POST','/api/front-panel/push',data,token=auth)
        def check():
            return request(port,'POST','/api/front-panel/status',base,token=token)
        assert post(auth=None)[0]==403
        assert post(dict(body,confirmed=False))[0]==400
        assert post(dict(body,path='override'))[0]==400
        assert post(dict(body,boot_id='other'))[0]==409
        assert check()[1]['state']=='none'
        assert post()[1]['state']=='pending'
        assert post()[0]==409
        assert check()[1]['state']=='pending'
        state[0]='unverified'
        assert check()[1]['state']=='unverified'
        assert post()[0]==409
        state[0]=terminal
        assert check()[1]['state']==terminal
        assert check()[1]['state']=='none'
        assert calls==['push']
        desktop.local_settings.set_nightwitch_enabled(False)
        assert post()[0]==403


def test_tracker_panel_control_http(tmp_path,monkeypatch):
    from types import SimpleNamespace
    token = 'b'*64
    monkeypatch.setenv('LOCALAPPDATA',str(tmp_path))
    monkeypatch.setattr(desktop,'_HOST_SESSION_TOKEN',token)
    monkeypatch.setattr(desktop,'APP_EDITION',desktop.EDITION_ACPLUS)
    session = {'boot_id':'12345678-1234-1234-1234-123456789abc'}
    startup = dict(installed=True,startup=True)
    owner = dict(state='tracker_legacy')
    calls = []
    def change(**kwargs):
        calls.append(kwargs['action'])
        paused = kwargs['action']=='pause'
        startup.update(paused=paused,startup=not paused)
        owner['state'] = 'present' if paused else 'tracker'
        return dict(ok=True,startup=not paused)
    service = SimpleNamespace(widget_manager_session=lambda **kw:(None,session),
        tracker_boot_inventory=lambda **kw:startup,panel_updater_inventory=lambda **kw:owner,
        tracker_panel_control=change)
    monkeypatch.setattr(desktop,'_receiver_service',lambda:service)
    with desktop_server() as port:
        body=dict(receiver=dict(device_id='wf'),confirmed=True,action='pause',**session)
        def post(auth=token,**kwargs):
            return request(port,'POST','/api/tracker/panel-control',dict(body,**kwargs),token=auth)
        assert post(auth=None)[0]==403
        assert post(confirmed=False)[0]==400
        assert post(boot_id='old')[0]==409
        assert post(action='resume')[0]==409
        assert post(action='other')[0]==400
        assert not calls
        desktop.local_settings.set_nightwitch_enabled(False)
        assert post()==(200,dict(ok=True,startup=False))
        assert post()[0]==409
        assert post(action='resume')[0]==409
        desktop.local_settings.set_nightwitch_enabled(True)
        assert post(action='resume')==(200,dict(ok=True,startup=True))
        monkeypatch.setattr(desktop,'APP_EDITION',desktop.EDITION_AC)
        assert post()[0]==403
        assert calls==['pause','resume']


def test_costume_is_independent_of_startup_and_assignments(tmp_path, monkeypatch):
    monkeypatch.setattr(desktop.local_settings, "PANEL_COSTUMES", ("C01", "C02"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(desktop, "APP_EDITION", desktop.EDITION_ACPLUS)
    token = "c" * 64
    monkeypatch.setattr(desktop, "_HOST_SESSION_TOKEN", token)
    endpoint = "/api/settings/panel-costume"
    settings = desktop.local_settings
    settings.set_panel_assignment("default", "up", "network")
    before = settings.front_panel_profiles()
    with desktop_server() as port:
        def choose(value, auth=token):
            return request(port, "POST", endpoint, {"costume": value}, token=auth)[0]
        assert request(port, "GET", "/api/app")[1]["panel_costume"] == "C01"
        assert choose("C02", None) == 403
        for invalid in ("C03", "tracker", "automatic", None, [], True):
            assert choose(invalid) == 400
        assert choose("C02") == 200
        settings.set_nightwitch_enabled(False)
        assert choose("C01") == 403
        settings.set_nightwitch_enabled(True)
        monkeypatch.setattr(desktop, "APP_EDITION", desktop.EDITION_AC)
        assert choose("C01", None) == 403
        assert choose("C01") == 200
        assert choose("C02") == 200
    monkeypatch.setattr(desktop, "APP_EDITION", desktop.EDITION_ACPLUS)
    with desktop_server() as port:
        assert request(port, "GET", "/api/app")[1]["panel_costume"] == "C02"
        assert settings.front_panel_profiles() == before


def test_field_preferences_survive_disconnect_and_disabled_panel(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(desktop, "APP_EDITION", desktop.EDITION_ACPLUS)
    token = "e" * 64
    monkeypatch.setattr(desktop, "_HOST_SESSION_TOKEN", token)
    endpoint = "/api/settings/panel-field"
    with desktop_server() as port:
        def save(line, field, auth=token):
            return request(port, "POST", endpoint, dict(line=line, field=field), token=auth)[0]
        assert desktop.local_settings.panel_fields() == [
            "receiver.mode", "receiver.frequency", "receiver.power", "receiver.mcs"]
        assert save(3, "tracker.msl") == 200
        assert save(3, "receiver.mcs") == 200
        assert save(0, "tracker.link", None) == 403
        for bad in (-1, 4, True, [], "1"):
            assert save(bad, "tracker.link") == 400
        assert save(0, "tracker.start") == 400
        assert save(1, "tracker.sources") == 200
        desktop.local_settings.set_nightwitch_enabled(False)
        assert save(1, "none") == 403
        desktop.local_settings.set_nightwitch_enabled(True)
    with desktop_server() as port:
        assert request(port, "GET", "/api/app")[1]["panel_fields"] == ["receiver.mode", "tracker.sources", "receiver.power", "receiver.mcs"]


def test_stage_fields_requires_same_receiver_session_and_settings(tmp_path, monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    monkeypatch.setattr(desktop, 'APP_EDITION', desktop.EDITION_ACPLUS)
    token = 'd' * 64
    monkeypatch.setattr(desktop, '_HOST_SESSION_TOKEN', token)
    desktop.local_settings.set_panel_field(1, 'tracker.sources')
    fields = ['receiver.mode', 'tracker.sources', 'receiver.power', 'receiver.mcs']
    receiver = {'device_id': 'max'}
    binding = SimpleNamespace(selection_epoch=9)
    session = dict(receiver_id='max', boot_id='12345678-1234-1234-1234-123456789abc')
    startup = dict(installed=True, startup=False)
    owner = dict(state='tracker')
    writes = []
    service = SimpleNamespace(widget_manager_session=lambda **kw: (binding, session.copy()),
                              tracker_boot_inventory=lambda **kw: startup,
                              panel_updater_inventory=lambda **kw: owner,
                              stage_panel_fields=lambda **kw: writes.append(kw))
    monkeypatch.setattr(desktop, '_receiver_service', lambda: service)
    with desktop_server() as port:
        def send(auth=token, **changes):
            body = dict(receiver=receiver, boot_id=session['boot_id'], selection_epoch=9,
                        fields=fields, confirmed=True)
            return request(port, 'POST', '/api/front-panel/stage-fields', dict(body, **changes), token=auth)
        assert send(auth=None)[0] == 403
        assert send(confirmed=False)[0] == 400
        assert send(selection_epoch=8)[0] == 409
        assert send(boot_id='old')[0] == 409
        assert send(receiver={'device_id': 'other'})[0] == 409
        assert send(fields=['none']*3)[0] == 409
        for state in ('present', 'tracker_legacy', 'busy'):
            owner['state'] = state
            assert send()[0] == 409
        owner['state'] = 'tracker'
        startup['paused'] = True
        assert send()[0] == 409
        startup['paused'] = False
        assert not writes
        assert send() == (200, dict(ok=True, persistent=True, fields=fields))
        assert writes == [dict(reviewed_target=receiver, binding=binding, boot_id=session['boot_id'], fields=fields)]
        service.stage_panel_fields = lambda **kw: session.update(boot_id='restarted')
        assert send()[0] == 409
        desktop.local_settings.set_nightwitch_enabled(False)
        assert send()[0] == 403


def test_shared_buttons_preserve_legacy_and_survive_costume_change(tmp_path, monkeypatch):
    monkeypatch.setattr(desktop.local_settings, "PANEL_COSTUMES", ("C01", "C02"))
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    monkeypatch.setattr(desktop, 'APP_EDITION', desktop.EDITION_ACPLUS)
    token = 'e' * 64
    monkeypatch.setattr(desktop, '_HOST_SESSION_TOKEN', token)
    settings = desktop.local_settings
    original = settings.front_panel_profiles()
    with desktop_server() as port:
        def save(action, auth=token):
            return request(port, 'POST', '/api/settings/panel-button',
                           dict(button='center', action=action), token=auth)[0]
        assert save('tracker.start', None) == 403
        for old in ('start', 'tracker.start', 'tracker.stop', 'tracker.previous', 'tracker.next'):
            assert save(old) == 400
        assert save('tracker.source') == 200
        assert save('tracker.elevation') == 200
        settings.set_panel_costume('C02')
        settings.set_nightwitch_enabled(False)
        assert save('tracker.start') == 403
        settings.set_nightwitch_enabled(True)
    with desktop_server() as port:
        profile = request(port, 'GET', '/api/app')[1]['shared_panel_profile']
        assert profile['bindings']['center'] == 'tracker.elevation'
        assert settings.front_panel_profiles() == original


def test_migrate_source_controls(monkeypatch):
    settings = desktop.local_settings
    saved = dict(up='tracker.previous', down='tracker.next', left='tracker.start',
                 right='tracker.stop', center='tracker.elevation')
    monkeypatch.setattr(settings, 'load', lambda: {'shared_panel_buttons': saved})
    assert settings.shared_panel_profile()['bindings'] == dict(
        up='tracker.source', down='none', left='none', right='none', center='tracker.elevation')


def test_shared_push_revalidates_receiver_and_profile_before_launch(tmp_path, monkeypatch):
    monkeypatch.setattr(desktop.local_settings, "PANEL_COSTUMES", ("C01", "C02"))
    from types import SimpleNamespace
    from test_front_panel_firmware import image
    import hashlib
    import front_panel_firmware as fw

    token = '5' * 64
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    monkeypatch.setattr(desktop, '_HOST_SESSION_TOKEN', token)
    monkeypatch.setattr(desktop, 'APP_EDITION', desktop.EDITION_ACPLUS)
    monkeypatch.setattr(fw, '_SHARED_DIR', tmp_path)
    template = image(b'NW5D-SHARED-V1')
    (tmp_path / 'C02.bin').write_bytes(template)
    pin = hashlib.sha256(template).hexdigest()
    monkeypatch.setitem(fw._CANDIDATES, 'C02', pin)
    fw.local_settings.set_panel_costume('C02')
    session = dict(boot_id='fixture', receiver_id='max')
    launches = []
    mutate = [False]

    def push(**args):
        assert args['selection_epoch'] == 7 and args['mode'] == 'C02'
        assert args['image'] == fw.selected_candidate(tmp_path)
        if mutate[0]:
            fw.local_settings.set_shared_panel_button('up', 'tracker.source')
        args['reserve']('e' * 32)
        launches.append(args['mode'])

    service = SimpleNamespace(
        widget_manager_session=lambda **kw: (SimpleNamespace(selection_epoch=7), session),
        panel_updater_inventory=lambda **kw: dict(state='present'),
        tracker_boot_inventory=lambda **kw: dict(startup=False),
        push_panel=push, panel_transfer_status=lambda **kw: 'verified')
    monkeypatch.setattr(desktop, '_receiver_service', lambda: service)
    with desktop_server() as port:
        def post(action, data):
            return request(port, 'POST', '/api/front-panel/' + action, data, token=token)
        base = dict(receiver=dict(device_id='max'), boot_id='fixture')
        def build():
            return post('build', dict(mode='preview', costume='C02',
                        bindings=fw.local_settings.shared_panel_profile()['bindings']))[1]
        preview = build()
        assert preview['deployable'] is False
        body = dict(base, selection_epoch=7, mode='C02', sha256=preview['sha256'],
                    partner=None, factory_version='1.18.4', confirmed=True)
        assert post('push', body)[0] == 400
        monkeypatch.setitem(fw._RELEASED_TEMPLATES, 'C02', pin)
        assert build()['deployable'] is True
        assert post('push', dict(body, selection_epoch=6))[0] == 409
        assert post('push', dict(body, partner=bytes([2, 3, 4, 5, 6, 7]).hex(':').upper()))[0] == 400
        fw.local_settings.set_panel_costume('C01')
        assert post('push', body)[0] == 400
        fw.local_settings.set_panel_costume('C02')
        mutate[0] = True
        assert post('push', body)[0] == 400
        mutate[0] = False
        assert post('push', body)[0] == 400
        assert post('status', base)[1]['state'] == 'none'
        assert not launches
        body['sha256'] = build()['sha256']
        assert post('push', body)[1]['state'] == 'pending'
        assert post('push', body)[0] == 409
        assert post('status', base)[1] == dict(ok=True, state='verified', mode='C02', sha256=body['sha256'])
        assert launches == ['C02']


def test_previous_panel_lines_keep_their_order_below_mode(monkeypatch):
    settings = desktop.local_settings
    previous = ["tracker.sources", "none", "tracker.link"]
    monkeypatch.setattr(settings, "load", lambda: {"panel_fields": previous})
    assert settings.panel_fields() == ["receiver.mode", *previous]
    assert len(previous) == 3

def test_local_panel_settings_shared_offline_without_enrollment(tmp_path, monkeypatch):
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    token = 'a' * 64
    monkeypatch.setattr(desktop, '_HOST_SESSION_TOKEN', token)
    monkeypatch.setattr(desktop, '_receiver_service', lambda: (_ for _ in ()).throw(AssertionError('unexpected receiver')))
    monkeypatch.setattr(desktop, 'APP_EDITION', desktop.EDITION_AC)
    monkeypatch.setattr(desktop, 'SERVICE_MODE_AVAILABLE', False)
    with desktop_server() as port:
        initial = request(port, 'GET', '/api/app')[1]
        assert initial['nightwitch_enabled'] is True and initial['panel_costume'] == 'C01'
        assert initial['panel_templates'] == [] and not initial['front_panel_profiles']
        assert initial['panel_fields'] == ['receiver.mode','receiver.frequency','receiver.power','receiver.mcs']
        for route, body in [('panel-button', {'button':'up','action':'tracker.source'}),
                            ('panel-field', {'line':1,'field':'tracker.sources'}),
                            ('panel-costume', {'costume':'C01'})]:
            path = '/api/settings/' + route
            assert request(port, 'POST', path, body)[0] == 403
            assert request(port, 'POST', path, body, token=token)[0] == 200
        for path in ('front-panel/push', 'front-panel/status', 'front-panel/factory', 'front-panel/probe',
                     'front-panel/build', 'front-panel/stage-fields', 'front-panel/options', 'tracker/aat-read', 'tracker/panel-control'):
            assert request(port, 'POST', '/api/' + path, {}, token=token)[0] == 403
        assert request(port, 'POST', '/api/settings/nightwitch', {'enabled':False})[0] == 200
        assert request(port, 'POST', '/api/settings/panel-field', {'line':1,'field':'none'}, token=token)[0] == 403
    monkeypatch.setattr(desktop, 'APP_EDITION', desktop.EDITION_ACPLUS)
    with desktop_server() as port:
        assert request(port, 'GET', '/api/app')[1]['nightwitch_enabled'] is False
        assert request(port, 'POST', '/api/settings/nightwitch', {'enabled':True})[0] == 200
        app = request(port, 'GET', '/api/app')[1]
        assert app['panel_costume'] == 'C01' and app['panel_fields'][1] == 'tracker.sources'
        assert app['shared_panel_profile']['bindings']['up'] == 'tracker.source'


def test_missing_panel_preview_keeps_settings_and_refuses_hardware_actions(tmp_path, monkeypatch):
    token = "4" * 64
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(desktop, "_HOST_SESSION_TOKEN", token)
    monkeypatch.setattr(desktop, "APP_EDITION", desktop.EDITION_ACPLUS)
    monkeypatch.setitem(sys.modules, "front_panel_firmware", None)
    with desktop_server() as port:
        assert request(port, "GET", "/api/app")[1]["nightwitch_enabled"] is True
        for action in ("tracker/aat-read", "front-panel/build", "front-panel/push", "front-panel/status"):
            assert request(port, "POST", "/api/" + action, {}, token=token) == (
                409, {"ok": False, "error": "PANEL_PREVIEW_UNAVAILABLE"})


def test_panel_navigation_remembers_verified_setup_without_enabling_firmware(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    settings = desktop.local_settings
    settings.set_nightwitch_enabled(False)
    target = {"device_name": "Ascent_VRX_Max_WF"}
    desktop.panel_setup_after_activation({"ok": False}, target)
    desktop.panel_setup_after_activation({"ok": True}, {"device_name": "Ascent_VRX_Pro"})
    assert "panel_setup_available" not in settings.load()
    result = {"ok": True}
    desktop.panel_setup_after_activation(result, target)
    assert result["panel_setup_available"] is True
    with desktop_server() as port:
        app = request(port, "GET", "/api/app")[1]
        assert app["panel_setup_available"] and not app["nightwitch_enabled"]


def test_panel_options_inspect_and_confirm_preserve_independent_draft(tmp_path, monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    monkeypatch.setattr(desktop, 'APP_EDITION', desktop.EDITION_ACPLUS)
    token = 'c' * 64
    monkeypatch.setattr(desktop, '_HOST_SESSION_TOKEN', token)
    receiver = {'device_id': 'max'}
    binding = SimpleNamespace(selection_epoch=9)
    session = dict(receiver_id='max', boot_id='12345678-1234-1234-1234-123456789abc')
    startup = dict(installed=True, startup=False)
    owner = dict(state='tracker')
    calls = []
    current = dict(revision='a'*64, digest='d'*64, generation=3, buttons=[11,10,3,4,6], fields=[6,7,8,1],
                   costume='C02', factory='1.18.5', writable=True)
    def options(**kwargs):
        calls.append(kwargs)
        if 'expected' in kwargs:
            return dict(current, revision='b'*64, generation=4, buttons=kwargs['selectors'][:5],
                        fields=kwargs['selectors'][5:])
        return current
    service = SimpleNamespace(widget_manager_session=lambda **kw: (binding, session.copy()),
                              tracker_boot_inventory=lambda **kw: startup, panel_updater_inventory=lambda **kw: owner,
                              panel_options=options)
    monkeypatch.setattr(desktop, '_receiver_service', lambda: service)
    settings = desktop.local_settings
    draft = settings.shared_panel_profile()['bindings']
    fields = settings.panel_fields()
    save = dict(action='save', confirmed=True, revision=current['revision'], fields=fields, bindings=draft)
    with desktop_server() as port:
        def send(auth=token, **changes):
            body = dict(receiver=receiver, boot_id=session['boot_id'], selection_epoch=9, action='inspect')
            response = request(port, 'POST', '/api/front-panel/options', dict(body, **changes), token=auth)
            # The response can arrive before the handler's finally block runs.
            # Serialize these independent assertions without retrying a request.
            assert desktop.DEVICE_MUTATION_LOCK.acquire(timeout=3)
            desktop.DEVICE_MUTATION_LOCK.release()
            return response
        with desktop.DEVICE_MUTATION_LOCK:
            status, busy = request(port, 'POST', '/api/front-panel/options', save, token=token)
            assert status == 409 and busy['error'] == 'DEVICE_BUSY'
        assert send(auth=None)[0] == 403
        assert send(action='flash')[0] == 400
        assert send(revision='a'*64)[0] == 400
        assert send(selection_epoch=8)[0] == 409
        assert send(boot_id='old')[0] == 409
        assert send(receiver={'device_id':'other'})[0] == 409
        assert send(**dict(save, confirmed=False))[0] == 400
        assert send(**dict(save, revision=''))[0] == 400
        assert send(**dict(save, fields=['none']*4))[0] == 409
        assert send(**dict(save, bindings={}))[0] == 409
        for state in ('staged', 'tracker_legacy', 'busy'):
            owner['state'] = state
            assert send()[0] == 409
        owner['state'] = 'tracker'
        startup['paused'] = True
        assert send()[0] == 409
        startup['paused'] = False
        assert not calls
        # A verified independent owner can serve a station that starts
        # automatically. A paused bridge can use a direct inspection.
        owner['state'] = 'independent'
        startup['startup'] = True
        assert send(**save)[0] == 200
        assert len(calls) == 1 and calls.pop()['independent'] is True
        startup.update(startup=False, paused=True)
        owner['state'] = 'present'
        assert send()[0] == 200
        assert len(calls) == 1 and calls.pop()['direct'] is True
        startup.update(installed=False, paused=False)
        status, result = send()
        assert status == 200 and result['options']['writable']
        assert len(calls) == 1 and calls.pop()['direct'] is True
        assert send(**save)[0] == 200
        assert calls.pop()['direct'] is True
        owner['state'] = 'tracker'
        startup['installed'] = True
        status, result = send()
        assert status == 200 and result['ok']
        receipt = result['options']
        assert receipt['bindings'] == dict(up='netrunner.ip',down='tracker.elevation',left='mode',
                                            right='network',center='tracker.source')
        assert receipt['fields'] == ['tracker.msl','receiver.frequency','receiver.power','tracker.link']
        assert receipt['costume'] == 'C02' and receipt['digest'] == current['digest']
        assert settings.panel_costume() == 'C01' and settings.shared_panel_profile()['bindings'] == draft
        assert settings.panel_fields() == fields
        status, saved = send(**save)
        assert status == 200 and saved['options']['bindings'] == draft and saved['options']['fields'] == fields
        assert calls[-1] == dict(reviewed_target=receiver, binding=binding, boot_id=session['boot_id'],
                                 expected='a'*64, selectors=[0,2,3,4,0,4,7,8,5])
        install = dict(action='provision', confirmed=True, revision=current['revision'])
        assert send(**install)[0] == 409
        assert send(**dict(install, confirmed=False))[0] == 400
        assert send(**dict(install, path='other'))[0] == 400
        assert send(**dict(install, revision='d'*64))[0] == 409
        uploads = []
        def provision(*args, expected=None):
            if expected:
                uploads.append(expected)
            return 'present' if uploads else 'absent'
        monkeypatch.setattr(desktop, 'panel_display_files', provision)
        assert send()[1]['display_files'] == 'absent'
        assert send(**install)[1]['display_files'] == 'present'
        assert uploads == [current['revision']]
        def restart(**kwargs):
            session['boot_id'] = 'changed'
            return current
        service.panel_options = restart
        assert send()[0] == 409
        monkeypatch.setattr(desktop, 'APP_EDITION', desktop.EDITION_AC)
        assert send()[0] == 403
        monkeypatch.setattr(desktop, 'APP_EDITION', desktop.EDITION_ACPLUS)
        settings.set_nightwitch_enabled(False)
        assert send()[0] == 403
