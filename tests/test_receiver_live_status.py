from pathlib import Path
import subprocess
import sys
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'runtime'))
import dev_harness as app


def test_receiver_display():
    subprocess.run(['node','tests/receiver_live_status.cjs'], cwd=ROOT, check=True)


@pytest.mark.parametrize('outcome', ['linked','changed','timeout'])
def test_ground_status_independent_of_udp(monkeypatch, outcome):
    from types import SimpleNamespace
    session=SimpleNamespace(device=object())
    monkeypatch.setattr(app,'SESSION',session)
    monkeypatch.setattr(app,'_active_network_binding',lambda: ('192.0.2.2',1))
    commands=[]
    def silent(frame, **kw):
        commands.append(frame)
        raise TimeoutError()
    def ground(*binding):
        assert binding == ('192.0.2.2',1)
        if outcome=='changed':
            session.device=object()
        if outcome=='timeout':
            raise TimeoutError()
        return dict(link='LINKED',peer_diagnostic='private',captured_at='now')
    monkeypatch.setattr(app,'_cgc_exchange',silent)
    monkeypatch.setattr(app,'bb_status',ground)
    doc=app.cgc_live_state()
    assert len(commands)==3
    if outcome=='changed':
        assert doc==dict(ok=False,error='RECEIVER_CHANGED')
        return
    assert doc['self_test']['verdict']=='no_reply'
    if outcome=='linked':
        assert doc['ground']==dict(link='LINKED',captured_at='now')
    else:
        assert 'ground' not in doc


@pytest.mark.parametrize('name,visible', [
    ('Ascent_VRX',False), ('Ascent VRX',False), ('Ascent_G_Gnd',False),
    ('ASCENT-G-GND',False), ('Ascent_Gnd485',False),
    ('Ascent_VRX_Pro',True), ('Ascent_VRX_Max',True),
    ('Ascent_VRX_max_HF',True), ('Ascent_VRX_max_WF',True),
])
def test_rf_navigation(name,visible):
    import device_capability as caps
    state=caps.derive_connection_state(connected=True,raw_device_name=name)
    doc=caps.page_visibility(name,state)
    assert doc['pages']['rf']['visible'] is visible
    assert ('rf' in doc['visible']) is visible
    assert ('rf' in doc['hidden']) is not visible
