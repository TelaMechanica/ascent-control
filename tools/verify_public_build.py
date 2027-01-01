"""Check the explicit public payload, private boundary and staged dependencies."""
from pathlib import Path
import argparse, ast, hashlib, json, os, stat, subprocess, sys

sys.dont_write_bytecode=True
# Widget-tab modules (MAPSTER, NETRUNNER, PICKER, WIDGET LAYOUT, and the receiver widget
# runtime) are PUBLIC as of 2026-11-29 by owner directive — they are no longer blocked. The
# 'widget_' catalog-infra prefix stays gated through PUBLIC_WIDGET_IMPORTS (its public subset is
# allowlisted there, file by file). Genuinely-private receiver/service-mode provisioning, fleet
# admin, and the industrial-RTSP device feature stay blocked. The FCC-unlock and wallpaper device
# features are PUBLIC as of 2026-11-29 by owner directive (treating FCC compliance as the
# operator's responsibility, vendor parity) and are no longer blocked.
BLOCKED=('service_mode','private_receiver','widget_',
         'caddx_industrial_rtsp',
         'receiver_operations','receiver_fleet','update_enroll')


# Allowlisted imports of the 'widget_' catalog-infra modules (still blocked by default above).
# Widget-tab implementations (picker/netrunner/mapster/widget-runtime) are public outright now
# and need no entry here.
PUBLIC_WIDGET_IMPORTS = {
    ('ascent_core', 'mapster_status.py', 1): {'widget_catalog_io', 'widget_sdk', 'widget_release'},
    ('ascent_core', 'mapster_lifecycle.py', 1): {'widget_sdk', 'widget_release'},
    ('ascent_core', 'service_receiver.py', 1): {'widget_catalog_io', 'widget_sdk'},
    ('ascent_core', 'reviewed_receiver_program.py', 1): {'widget_sdk'},
    ('ascent_core', 'netrunner_card.py', 1): {'widget_release'},
    ('ascent_core', 'netrunner_usb.py', 1): {'widget_release_catalog'},
    ('ascent_core', 'picker_unload.py', 1): {'widget_catalog_io', 'widget_sdk', 'widget_release'},
    ('ascent_core', 'reviewed_views.py', 1): {'widget_catalog_io'},
    ('ascent_core', 'tracker_bench.py', 1): {'widget_update_store', 'widget_catalog', 'widget_catalog_io', 'widget_sdk', 'widget_release'},
    ('ascent_core', 'widget_release_catalog.py', 1): {'widget_sdk'},
    ('ascent_core', 'vision_service.py', 1): {'widget_sdk'},
    ('ascent_core', 'vision_widget.py', 1): {'widget_sdk', 'widget_catalog_io', 'widget_release_catalog'},
    ('ascent_core', 'widget_release.py', 1): {'widget_sdk'},
    ('ascent_core', 'tracker_payload.py', 1): {'widget_release_catalog', 'widget_release', 'widget_sdk'},
    ('ascent_core', 'widget_catalog_signature.py', 1): {'widget_release_catalog', 'widget_sdk'},
    ('ascent_core', 'widget_update_review.py', 1): {'widget_catalog_io', 'widget_release_catalog', 'widget_sdk', 'widget_update_store', 'tracker_bench'},
    ('ascent_core', 'widget_update_store.py', 1): {'widget_catalog_signature', 'widget_release_catalog', 'widget_sdk'},
    ('ascent_core', 'tracker_station.py', 1): {'widget_catalog_io'},
    ('ascent_core', 'receiver_ssh.py', 1): {'widget_sdk', 'widget_release'},
    ('ascent_core', 'widget_sdk.py', 1): {'widget_catalog_io'},
    ('ascent_core', 'widget_catalog.py', 1): {'widget_sdk', 'widget_catalog_io'},
    ('ascent_core', 'widget_catalog_host.py', 1): {'widget_catalog', 'widget_catalog_io', 'widget_sdk'},
    ('runtime', 'dev_harness.py', 0): {'ascent_core.widget_catalog_host', 'ascent_core.widget_sdk', 'ascent_core.widget_layout_discovery', 'ascent_core.widget_update_store', 'ascent_core.widget_update_review'},
}


def sha(path):
    value=hashlib.sha256()
    with Path(path).open('rb') as source:
        while block:=source.read(1024*1024):value.update(block)
    return value.hexdigest()


def plain(path):
    info=path.lstat()
    if not stat.S_ISREG(info.st_mode) or getattr(info,'st_file_attributes',0)&0x400:
        raise ValueError('Public package contains a non-ordinary file: '+path.name)


def check_python(path):
    for node in ast.walk(ast.parse(path.read_bytes())):
        imports=[a.name for a in node.names] if isinstance(node,ast.Import) else [node.module or ''] if isinstance(node,ast.ImportFrom) else []
        permitted = (isinstance(node, ast.ImportFrom) and node.module in
                     PUBLIC_WIDGET_IMPORTS.get((path.parent.name, path.name, node.level), set()))
        if not permitted and any(any(part.startswith(BLOCKED) for part in name.split('.')) for name in imports):
            raise ValueError(path.name+': private import')
        if isinstance(node,ast.Call):
            func=node.func
            if isinstance(func,ast.Name) and func.id in ('__import__','eval','exec','compile'):raise ValueError(path.name+': unreviewed dynamic execution')
            if isinstance(func,ast.Attribute) and func.attr in ('import_module','spec_from_file_location','exec_module'):
                allowed=path.name=='caddx_firmware_variant.py' and func.attr in ('spec_from_file_location','exec_module')
                if not allowed:raise ValueError(path.name+': unreviewed dynamic import')
                if func.attr=='spec_from_file_location' and (not node.args or not isinstance(node.args[0],ast.Constant) or node.args[0].value!='_ascent_image_tool'):
                    raise ValueError(path.name+': unexpected verifier loader')


def expected_files(profile,dependencies):
    expected={entry['target']:entry for entry in profile['files']}
    for key in ('native','camera','max_uart2'):
        for name,entry in dependencies[key]['files'].items():
            target='runtime/device_tools/'+name
            if target in expected:raise ValueError('Duplicate public package target')
            expected[target]=entry
    for name in ('qualification.json', 'manifest.json'):
        target = 'runtime/device_tools/native_builder/windows-x64/' + name
        if target not in expected:
            raise ValueError('Missing archived native metadata')
        expected[target] = dependencies['qualified_metadata'][name]
    return expected


def panel_files(root, profile, enabled):
    marker = root / 'ascent_c01_test.txt'
    if not enabled:
        if marker.exists():
            raise ValueError('Unexpected private panel marker')
        return set()
    pin = "0c40a8b304e60ba0ec65789881a54dff95d6138576eb0f6940767ccc1ff6042a"
    modules = profile['panel_overlay_sources']
    if set(modules) != {'runtime/front_panel_firmware.py', 'runtime/tracker_pairing.py', 'runtime/panel_mapster.py'}:
        raise ValueError('Unexpected panel helpers')
    plain(marker)
    if marker.read_bytes() != pin.encode('ascii') or (root / 'ascent_edition.txt').read_bytes() != b'acplus':
        raise ValueError('Expected a private AC+ test package')
    files = {**modules, 'runtime/panel-templates/C01.bin': pin,
             'runtime/panel-templates/ascent-panel-status-max.zip': '0d70927b3e7ddcdc34373d7da36c0d6d2a14f17d86d77ad78c4749ee767fbe76'}
    for name, digest in files.items():
        plain(root / name)
        if sha(root / name) != digest:
            raise ValueError('Panel payload differs: ' + name)
    return set(files)


def verify(root,reference,phase,*,c01_test=False):
    root=Path(root).resolve();reference=Path(reference).resolve()
    profile=json.loads((reference/'release/public-payload.json').read_text())
    deps=json.loads((reference/'release/dependencies.json').read_text())
    expected=expected_files(profile,deps)
    if profile['licensor'] != 'TelaMechanica':
        raise ValueError('Unexpected public release identity')
    version = profile['version']
    parts = version.split('.') if isinstance(version, str) else []
    if (len(parts) != 3 or any(not part.isascii() or not part.isdecimal() or
                               str(int(part)) != part for part in parts) or
            any(int(part) > limit for part, limit in zip(parts, (255, 255, 65535)))):
        raise ValueError('Invalid MSI product version')
    harness = expected['runtime/dev_harness.py']
    harness_path = root / (harness['source'] if phase == 'source' else 'runtime/dev_harness.py')
    assignments = [node.value for node in ast.parse(harness_path.read_bytes()).body
                   if isinstance(node, ast.Assign) and
                   any(isinstance(target, ast.Name) and target.id == 'APP_VERSION'
                       for target in node.targets)]
    if (len(assignments) != 1 or not isinstance(assignments[0], ast.Constant)
            or assignments[0].value != version):
        raise ValueError('Backend version differs from the MSI product version')
    for target,entry in expected.items():
        path=root/(entry.get('source',target) if phase=='source' and 'source' in entry else target)
        plain(path)
        if path.stat().st_size!=entry['bytes'] or sha(path)!=entry['sha256']:raise ValueError('Public payload differs: '+target)
        if target.startswith('ascent_core/') and path.suffix=='.py':check_python(path)
    if phase=='publish':
        core={p.relative_to(root).as_posix() for p in (root/'ascent_core').rglob('*') if p.is_file()}
        wanted_core={name for name in expected if name.startswith('ascent_core/')}
        if core!=wanted_core:raise ValueError('Shared core inventory differs from the public allowlist')
    runtime=root/'runtime'
    actual={p.relative_to(root).as_posix() for p in runtime.rglob('*') if p.is_file() and '__pycache__' not in p.parts and p.suffix!='.pyc'}
    wanted={p for p in expected if p.startswith('runtime/')}
    if phase=='publish':
        wanted.update(panel_files(root, profile, c01_test))
    if phase=='publish' and actual!=wanted:raise ValueError('Published runtime inventory differs from the public allowlist')
    for path in runtime.glob('*.py'):
        if path.stem.startswith(BLOCKED):raise ValueError('Private runtime module present')
        check_python(path)
    for name in ('pyembed','gstreamer'):
        pins=profile['dependencies'][name]
        found={p.relative_to(root/name).as_posix() for p in (root/name).rglob('*') if p.is_file()}
        if found!=set(pins):raise ValueError(name+': dependency inventory differs; missing='+repr(sorted(set(pins)-found))+'; unexpected='+repr(sorted(found-set(pins))))
        for rel,want in pins.items():
            path=root/name/rel;plain(path)
            if sha(path)!=want:raise ValueError(name+': dependency file differs')
    for path in root.rglob('*'):
        if phase=='publish' and (path.suffix in ('.pyc','.pyo','.sealed','.pem','.ppk','.key') or path.name=='__pycache__'):
            raise ValueError('Non-public package content: '+path.name)
    if (runtime/'localdata').exists():raise ValueError('Local application state must not enter the public build')
    native=runtime/'device_tools/native_builder/windows-x64/manifest.json'
    if sha(native)!=deps['native_manifest_sha256']:raise ValueError('Native bundle manifest differs')
    sys.path.insert(0,str(runtime))
    import firmware_builder as builder
    if os.name=='nt':
        worker=runtime/'windows_device_inventory.py'
        observed=subprocess.run([sys.executable,'-I',str(worker),r'VID_1D(6[B-F]|7[0-9A-F]|8[0-4])'],capture_output=True,text=True,timeout=10)
        if observed.returncode!=0:raise ValueError('Packaged Windows inventory worker did not run')
        inventory=json.loads(observed.stdout)
        if inventory.get('platform')!='Windows' or inventory.get('supported') is not True or not all(isinstance(inventory.get(k),list) for k in ('usb','network')):
            raise ValueError('Packaged Windows inventory worker returned an invalid document')
        probe=builder.preflight(builder_dir=str(runtime/'device_tools/mode_a'),use_cache=False)
        if probe.get('via')!='windows-native' or not probe.get('can_build'):raise ValueError('Public native builder preflight failed')
        for target in ('z8','z40','hub'):
            if builder.inspect_camera_support(str(runtime/'device_tools/mode_a'),target) is None:raise ValueError('Public camera support is absent')
        hdpro=builder.preflight(target='hdpro')
        if hdpro.get('can_build') or hdpro.get('error')!='HDPRO_BUILD_WITHHELD':raise ValueError('HD Pro build hold is not enforced')
    return {'version':profile['version'],'release_channel':profile.get('release_channel'),'payload_files':len(expected),'camera_payloads':19,
            'hdpro':'image build withheld; prior tester payload has confirmed defects','private_runtime_modules':3 if c01_test else 0,'wsl_required':False}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path,required=True)
    parser.add_argument('--reference',type=Path,default=Path(__file__).resolve().parents[1])
    parser.add_argument('--phase',choices=('source','publish'),required=True)
    parser.add_argument('--c01-test',action='store_true')
    args=parser.parse_args()
    print(json.dumps(verify(args.root,args.reference,args.phase,c01_test=args.c01_test)))


if __name__=='__main__':main()
