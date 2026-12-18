"""Sky LED options, operation boundaries and final artifact identity; no hardware."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import Mock

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'runtime'))
sys.path.insert(0, str(ROOT / 'firmware/mode_a'))
import firmware_builder as fb
sys.path.insert(0, str(ROOT / 'firmware/sky_led'))
import led_blackout


@pytest.mark.parametrize('options', [[], '', True, {'led_policy':True}, {'led_policy':60},
    {'led_policy':None}, {'led_policy':'off'}, {'led_policy':'BLACKOUT_60S'}, {'command':'anything'}])
def test_rejects_unrecognized_options(options):
    with pytest.raises(fb.BuilderError):
        fb.validate_build_options('sky',options)


@pytest.mark.parametrize('target', ['z8','z40','hub','hdpro','gate1'])
def test_blackout_is_not_silently_composed_with_other_builds(target):
    with pytest.raises(fb.BuilderError, match='standard Sky'):
        fb.validate_build_options(target, {'led_policy':'blackout_60s'})
    assert fb.validate_build_options(target) == {'led_policy':'normal'}


def test_normal_is_default_and_filenames_remain_updater_compatible():
    assert fb.validate_build_options('sky') == {'led_policy':'normal'}
    assert fb.output_name('sky','19.2.14') == 'Ascent_G_Sky_19_2_14.img'
    for name in ('../Ascent_G_Sky_19_2_14.img','blackout.img','Ascent_G_Sky_19_2_14_blackout.img'):
        with pytest.raises(fb.BuilderError):
            fb.check_output_name(name,'sky')
    with pytest.raises(fb.BuilderError):
        fb.output_name('sky','19.2.13')


@pytest.mark.parametrize('fault', ['missing','inactive','wrong_id','wrong_donor','wrong_hash','extra_script',None])
def test_pinned_private_provider_must_be_installed_and_active(tmp_path,fault):
    scripts=tmp_path/'sky_led'
    scripts.mkdir()
    pins={}
    for name in ('led_blackout.py','led_blackout_verify.py'):
        data=('fixture '+name).encode()
        (scripts/name).write_bytes(data)
        pins[name]=hashlib.sha256(data).hexdigest()
    manifest=tmp_path/'capability.json'
    document={'schema':'ascent.sky_led_capability.v1','id':'firmware.sky_led_policy',
              'active':True,'donor_sha256':fb.SKY_DONOR_SHA256,
              'policies':list(fb.LED_POLICIES),'scripts':pins}
    if fault=='inactive': document['active']=False
    if fault=='wrong_id': document['id']='another.provider'
    if fault=='wrong_donor': document['donor_sha256']='0'*64
    if fault=='wrong_hash': pins['led_blackout.py']='0'*64
    if fault=='extra_script': pins['extra.py']='0'*64
    if fault!='missing': manifest.write_text(json.dumps(document))
    result=fb.sky_led_capability(builder_dir=tmp_path/'mode_a',manifest_path=manifest)
    assert result['available'] is (fault is None)
    assert result['hardware_qualified'] is False


def test_inactive_provider_cannot_be_restored_by_private_edition_label(monkeypatch):
    import dev_harness as h
    monkeypatch.setattr(h,'APP_EDITION',h.EDITION_ACPLUS)
    monkeypatch.setattr(fb,'sky_led_capability',lambda **_:{'available':False,'reason':'Inactive provider'})
    probe=Mock(side_effect=AssertionError('Inactive provider must refuse before preflight'))
    monkeypatch.setattr(fb,'preflight',probe)
    result=h.firmware_builder_build({'target':'sky','donor':'donor.img'})
    assert result['error']=='CAPABILITY_UNAVAILABLE'
    probe.assert_not_called()


def test_wrong_donor_is_refused_without_output(tmp_path):
    donor=tmp_path/'donor.img'
    donor.write_bytes(b'not the exact stock firmware')
    work=tmp_path/'work'
    with pytest.raises(ValueError,match='exact stock'):
        led_blackout.build(donor,work,Path('helper'),tmp_path/'output.img',
                           tmp_path/'report.json',Path('verifier'),'blackout_60s')
    assert not work.exists() and not (tmp_path/'output.img').exists()


@pytest.mark.parametrize('endpoint', ['firmware_builder_build','firmware_variant_build'])
def test_consumer_direct_api_refuses_before_host_probe(monkeypatch,endpoint):
    import dev_harness as h
    monkeypatch.setattr(h,'APP_EDITION',h.EDITION_AC)
    monkeypatch.setattr(h.experimental,'require',lambda *_: None)
    probe=Mock(side_effect=AssertionError('Must refuse before toolchain probe'))
    monkeypatch.setattr(fb,'preflight',probe)
    result=getattr(h,endpoint)({'target':'sky','path':'donor.img',
                              'options':{'led_policy':'blackout_60s'}})
    assert result['error']=='CAPABILITY_UNAVAILABLE' and result['image'] is None
    probe.assert_not_called()


def test_missing_acknowledgement_refuses_direct_builder_endpoint(monkeypatch):
    import dev_harness as h
    import experimental
    monkeypatch.setattr(h,'APP_EDITION',h.EDITION_ACPLUS)
    probe=Mock()
    monkeypatch.setattr(fb,'preflight',probe)
    def refuse(*_):
        raise experimental.ExperimentalFeatureError('ACK_REQUIRED','Accept the build risk first.')
    monkeypatch.setattr(h.experimental,'require',refuse)
    with pytest.raises(experimental.ExperimentalFeatureError):
        h.firmware_builder_build({'target':'sky','donor':'donor.img'})
    probe.assert_not_called()


def test_plan_retains_policy_without_needing_acknowledgement(monkeypatch):
    import dev_harness as h
    monkeypatch.setattr(h,'APP_EDITION',h.EDITION_ACPLUS)
    monkeypatch.setattr(h.caddx_firmware_variant,'plan_variant_build',
                        lambda *_:{'target':'sky','buildable':True})
    result=h.firmware_variant_plan({'target':'sky','path':'donor.img',
                                   'options':{'led_policy':'blackout_60s'}})
    assert result['options']=={'led_policy':'blackout_60s'}
    assert result['stage1']['mode']=='stock_sky' and result['stage1']['complete']


@pytest.mark.parametrize('fault', ['exit','missing','bad_json','false_pass','wrong_policy','wrong_hash','wrong_size','wrong_gate',None])
def test_build_exposes_only_matching_passing_image(tmp_path,monkeypatch,fault):
    donor=tmp_path/'donor.img'
    donor.write_bytes(b'donor fixture')
    monkeypatch.setattr(fb,'SKY_DONOR_SHA256',hashlib.sha256(donor.read_bytes()).hexdigest())
    monkeypatch.setattr(fb,'sky_led_capability',lambda **_:{'available':True})
    captured=[]
    options={'led_policy':'blackout_60s'}
    def runner(argv,**_):
        captured.append(argv)
        output=Path(argv[argv.index('--out')+1])
        report=Path(argv[argv.index('--report')+1])
        data=b'ASW\0synthetic image'
        output.write_bytes(data)
        doc={'PASS':fault!='false_pass','gate':'sky_led_policy_v1','options':dict(options),
             'donor_sha256':fb.SKY_DONOR_SHA256,
             'image':{'sha256':hashlib.sha256(data).hexdigest(),'bytes':len(data)}}
        if fault=='wrong_policy': doc['options']={'led_policy':'normal'}
        if fault=='wrong_hash': doc['image']['sha256']='0'*64
        if fault=='wrong_size': doc['image']['bytes']+=1
        if fault=='wrong_gate': doc['gate']='different'
        if fault!='missing': report.write_text('{' if fault=='bad_json' else json.dumps(doc))
        return subprocess.CompletedProcess(argv,1 if fault=='exit' else 0,'','')
    kwargs=dict(donor=str(donor),sources={},work_dir=str(tmp_path/'build'),
                out_name=fb.output_name('sky','19.2.14'),builder_dir=str(ROOT/'firmware/mode_a'),
                mkfs='helper',runner=runner,wrap=lambda a:a,options=options)
    if fault in ('wrong_hash','wrong_size'):
        with pytest.raises(fb.BuilderError,match='differs'):
            fb.run_variant_build('sky',**kwargs)
    else:
        result=fb.run_variant_build('sky',**kwargs)
        assert result['ok'] is (fault is None)
        assert (result['image'] is not None) is (fault is None)
        assert result['hardware_qualified'] is False
    assert captured[0][1]=='-I' and '--led-policy' in captured[0]
    request=json.loads((tmp_path/'build/build-options.json').read_text())
    assert request['options']==options


def test_optional_real_arm_patch_and_negative_mutation(tmp_path):
    """Run with an explicitly supplied offline donor; CI does not ship vendor images."""
    donor=os.environ.get('ASCENT_SKY_LED_DONOR')
    if not donor:
        pytest.skip('Set ASCENT_SKY_LED_DONOR for real firmware instruction checks')
    import mode_a_build as M
    import ubifs_inventory as INV
    from led_blackout_verify import verify_app
    image=Path(donor).read_bytes()
    assert M.sha(image)==led_blackout.DONOR_SHA
    T,_=M.load_verifier(M.DEFAULT_VERIFIER)
    app=INV.inventory(M.volume_of(T,image,5)[0],with_content=True)['entries']['/fpv/ar_ldyhs_sky']['content']
    stock=tmp_path/'stock.elf'
    stock.write_bytes(app)
    patched,report=led_blackout.patch_app(stock,tmp_path)
    assert len(verify_app(stock,patched,None))==352
    # Restoring only the original LED entry creates a reillumination defect.
    data=bytearray(patched.read_bytes())
    offset=led_blackout.LED-0x10000
    data[offset:offset+4]=app[offset:offset+4]
    mutated=tmp_path/'mutated.elf'
    mutated.write_bytes(data)
    with pytest.raises(ValueError,match='escaped blackout'):
        verify_app(stock,mutated,None)
    assert report['changed_bytes'] < 200
