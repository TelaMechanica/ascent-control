from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from ascent_core import pro_deploy
from ascent_core.service_receiver import ReceiverService
from ascent_core.service_target import ReceiverBinding
from ascent_core.service_access import AccessDenied
from ascent_core.pro_profile import PRO_PROFILE, PRO_PICKER_BINARIES, PRO_MAPSTER_BINARIES

GUI = PRO_PROFILE['glassesui_sha256']
PICK = PRO_PICKER_BINARIES['ascent_picker_overlay']
MAP = PRO_MAPSTER_BINARIES['ascent_map_engine']

CLEAN = ('glassesui_sha=%s\npicker_overlay=absent\nmap_engine=absent\n'
         'picker_overlay_sha=\nmap_engine_sha=\nhooks=\nPICKER_PRO_INVENTORY_COMPLETE\n' % GUI)
INSTALLED = ('glassesui_sha=%s\npicker_overlay=running\nmap_engine=running\n'
             'picker_overlay_sha=%s\nmap_engine_sha=%s\nhooks=S99zascentpicker \n'
             'PICKER_PRO_INVENTORY_COMPLETE\n' % (GUI, PICK, MAP))


def _service(monkeypatch, replies, device_name='Ascent_VRX_pro'):
    target = SimpleNamespace(binding=ReceiverBinding(1, 'fixture', 'attached'),
                             device_name=device_name, serial_number='fixture',
                             hardware='fixture', firmware='fixture', host='fixture', source_ip=None)
    installs = []
    transport = SimpleNamespace(
        _run_reviewed_widget_command=lambda *_a, **_k: replies.pop(0),
        _install_reviewed_pro_files=lambda enrollment, transfer: installs.append(transfer))
    service = ReceiverService(selector=SimpleNamespace(capture=lambda: target), credentials=None,
                              enrollments=None, transport=transport, enabled=lambda: True)
    monkeypatch.setattr(service, 'enrolled', lambda *a, **kw: nullcontext(SimpleNamespace(check=lambda: None)))
    monkeypatch.setattr(pro_deploy, 'read_pro_receiver_archive', lambda lib: b'archive')
    monkeypatch.setattr(pro_deploy, 'build_pro_widget_transfer', lambda data: b'transfer')
    return service, target, installs


def _binding(service, target):
    return service._widget_target_document(target)


def test_install_gates_then_stages_then_verifies(monkeypatch):
    replies = [{'rc': 0, 'stdout': ''},          # deploy gate ok
               {'rc': 0, 'stdout': CLEAN},        # before: clean
               {'rc': 0, 'stdout': INSTALLED}]    # after: installed
    service, target, installs = _service(monkeypatch, replies)
    out = service.apply_pro_widget_action(reviewed_target=_binding(service, target),
                                          library='lib', action='install')
    assert out == {'request_outcome': 'installed'}
    assert installs == [b'transfer']


def test_non_pro_receiver_refused_before_any_command(monkeypatch):
    service, target, installs = _service(monkeypatch, [], device_name='Ascent_VRX_max_WF')
    with pytest.raises(AccessDenied, match='PRO_WIDGET_RECEIVER_UNSUPPORTED'):
        service.apply_pro_widget_action(reviewed_target=_binding(service, target),
                                        library='lib', action='install')
    assert installs == []


def test_binding_change_fails_closed(monkeypatch):
    service, target, installs = _service(monkeypatch, [])
    binding = _binding(service, target)
    target.serial_number = 'moved'
    with pytest.raises(AccessDenied, match='RECEIVER_BINDING_CHANGED'):
        service.apply_pro_widget_action(reviewed_target=binding, library='lib', action='install')


def test_invalid_action_refused(monkeypatch):
    service, target, installs = _service(monkeypatch, [])
    with pytest.raises(AccessDenied, match='PRO_WIDGET_ACTION_INVALID'):
        service.apply_pro_widget_action(reviewed_target=_binding(service, target),
                                        library='lib', action='show')


def test_deploy_gate_failure_never_stages(monkeypatch):
    replies = [{'rc': 3, 'stdout': 'REFUSE'}]     # deploy gate refuses
    service, target, installs = _service(monkeypatch, replies)
    with pytest.raises(AccessDenied, match='PRO_WIDGET_GLASSESUI_GATE_FAILED'):
        service.apply_pro_widget_action(reviewed_target=_binding(service, target),
                                        library='lib', action='install')
    assert installs == []


def test_install_refuses_a_non_clean_unit(monkeypatch):
    replies = [{'rc': 0, 'stdout': ''},            # gate ok
               {'rc': 0, 'stdout': INSTALLED}]      # before: already installed -> not clean
    service, target, installs = _service(monkeypatch, replies)
    with pytest.raises(AccessDenied, match='PRO_WIDGET_NOT_CLEAN'):
        service.apply_pro_widget_action(reviewed_target=_binding(service, target),
                                        library='lib', action='install')
    assert installs == []


def test_install_unconfirmed_when_post_inventory_wrong(monkeypatch):
    replies = [{'rc': 0, 'stdout': ''},            # gate ok
               {'rc': 0, 'stdout': CLEAN},          # before: clean
               {'rc': 0, 'stdout': CLEAN}]          # after: still absent -> unconfirmed
    service, target, installs = _service(monkeypatch, replies)
    with pytest.raises(AccessDenied, match='PRO_WIDGET_LOAD_UNCONFIRMED'):
        service.apply_pro_widget_action(reviewed_target=_binding(service, target),
                                        library='lib', action='install')
    assert installs == [b'transfer']


def test_unload_runs_removal_and_requests_reboot(monkeypatch):
    replies = [{'rc': 0, 'stdout': ''},            # gate ok
               {'rc': 0, 'stdout': INSTALLED},      # before: present
               {'rc': 0, 'stdout': ''}]             # remove_command dispatched
    service, target, installs = _service(monkeypatch, replies)
    out = service.apply_pro_widget_action(reviewed_target=_binding(service, target),
                                          library='lib', action='unload')
    assert out == {'request_outcome': 'reboot_requested'}


def test_unload_refuses_when_nothing_present(monkeypatch):
    replies = [{'rc': 0, 'stdout': ''},            # gate ok
               {'rc': 0, 'stdout': CLEAN}]          # before: already absent
    service, target, installs = _service(monkeypatch, replies)
    with pytest.raises(AccessDenied, match='PRO_WIDGET_NOTHING_TO_REMOVE'):
        service.apply_pro_widget_action(reviewed_target=_binding(service, target),
                                        library='lib', action='unload')
