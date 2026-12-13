"""Run with the private publish's pyembed/python.exe -I on Windows.

Exercise the packaged HTTP backend across real process restarts. Only receiver
inventory is synthetic. No receiver session, flash or factory command is sent.
"""
import http.client
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import threading


def exercise(phase):
    runtime = Path(sys.executable).resolve().parents[1] / 'runtime'
    sys.path.insert(0, str(runtime))
    token = secrets.token_hex(32)
    os.environ['ASCENT_HOST_SESSION_TOKEN'] = token
    import dev_harness as app
    import front_panel_firmware as fw

    assert app.ROOT == runtime and Path(fw.__file__).parent == runtime
    root = Path(os.environ['LOCALAPPDATA'])
    assert fw.local_settings.config_root().parent == root
    report = dict(ok=True, receiver=dict(device_id='fixture'),
                  receiver_session=dict(boot_id='fixture-boot'))
    app.netrunner_widget_status = lambda: report
    server = app.AscentHTTPServer(('127.0.0.1', 0), app.Handler)

    def call(path, body=None, expected=200, trusted=True):
        headers = {'Content-Type': 'application/json'}
        if trusted:
            headers['X-Ascent-Host-Token'] = token
        client = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=10)
        try:
            client.request('GET' if body is None else 'POST', '/api/' + path,
                           None if body is None else json.dumps(body), headers)
            response = client.getresponse()
            result = json.load(response)
            assert response.status == expected, (path, response.status, result.get('error'))
            return result
        finally:
            client.close()

    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        state = call('app')
        assert state['edition'] == 'acplus'
        assert state['nightwitch_enabled'] is (phase != 'off')
        actions = {'default': 'network', 'tracker': 'previous'}
        edit = dict(mode='default', button='up', action='network')
        if phase == 'fresh':
            call('settings/panel-assignment', edit)
            call('settings/panel-assignment', dict(edit, mode='tracker', action='stop'), 400)
            call('settings/panel-button', dict(button='up', action='tracker.source'))
            call('settings/panel-costume', dict(costume='C02'), 400)
            assert state['panel_costumes'] == ['C01']
        else:
            assert state['front_panel_profiles']['default']['bindings']['up'] == 'network'
            assert state['panel_costume'] == 'C01'
            bindings = state['shared_panel_profile']['bindings']
            assert bindings['up'] == 'tracker.source'
            preview = dict(mode='preview', costume='C01', bindings=bindings)
            if phase == 'off':
                call('front-panel/build', preview, 403)
            else:
                for costume in state['panel_costumes']:
                    call('settings/panel-costume', dict(costume=costume))
                    result = call('front-panel/build', dict(preview, costume=costume))
                    assert result['bindings'] == bindings and result['costume'] == costume
                    assert result["deployable"] is False
                    assert 'path' not in result
                call('front-panel/build', dict(preview, costume='C02'), 400)
        if phase == 'fresh':
            assert call('settings/nightwitch', dict(enabled=False))['nightwitch_enabled'] is False
        elif phase == 'off':
            call('front-panel/build', dict(mode='default'), 403)
            call('settings/panel-assignment', dict(edit, action='none'), 403)
            assert call('settings/nightwitch', dict(enabled=True))['nightwitch_enabled'] is True
        else:
            build = 'front-panel/build'
            auto = dict(mode='automatic', receiver=report['receiver'], session=report['receiver_session'])
            call(build, auto, 403, trusted=False)
            report['tracker_boot'] = None
            call(build, auto, 409)
            for mode, action in actions.items():
                report['tracker_boot'] = dict(installed=True, startup=mode == 'tracker',
                                              paused=mode == 'default')
                call(build, dict(auto, session=dict(boot_id='stale')), 409)
                other = 'default' if mode == 'tracker' else 'tracker'
                call(build, dict(auto, expected_mode=other), 409)
                result = call(build, dict(auto, expected_mode=mode))
                assert result['mode'] == mode and result['bindings']['up'] == action
                assert Path(result['path']).resolve().is_relative_to(root.resolve())
                image = fw.transfer_image(mode, result['sha256'])
                assert fw.inspect_build(image, mode)['up'] == action
                assert len(image) == result['size_bytes']
                print(mode, len(image), result['sha256'])
            report['tracker_boot'] = dict(installed=True, startup=False, paused=True)
            peer = bytes([2, 3, 4, 5, 6, 7]).hex(':').upper()
            result = call(build, dict(mode='tracker', partner=peer))
            assert result['partner'] == peer
            fw.transfer_image('tracker', result['sha256'], partner=peer)
        print(phase, 'passed')
    finally:
        server.shutdown()
        worker.join()
        server.server_close()


if __name__ == '__main__':
    if not __debug__ or sys.platform != 'win32' or not sys.flags.isolated:
        raise SystemExit('Use pyembed/python.exe -I with assertions enabled')
    if len(sys.argv) == 1:
        with tempfile.TemporaryDirectory() as folder:
            for phase in ('fresh', 'off', 'on'):
                subprocess.run([sys.executable, '-I', __file__, phase], check=True,
                               env=dict(os.environ, LOCALAPPDATA=folder, NIGHTWITCH_TEST_ROOT=folder))
    else:
        assert os.environ['NIGHTWITCH_TEST_ROOT'] == os.environ['LOCALAPPDATA']
        exercise(sys.argv[1])
