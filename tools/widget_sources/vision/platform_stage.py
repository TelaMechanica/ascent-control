"""Stage paired visual service and display development files for an owned image."""
from hashlib import sha256
from pathlib import Path
import re
from zipfile import ZipFile

from ascent_core import receiver_profiles, vision_service
from .build import frame_header


def stage(destination, kit, hashes, profile, age):
    """Consume only the builder's fresh kit, never a widget-supplied archive."""
    boards = {'vrx.max.wf': receiver_profiles.MAX_WF_NORMAL,
              'vrx.max.hf': receiver_profiles.MAX_HF_NORMAL}
    if profile not in boards:
        raise ValueError('Unsupported platform profile')
    model, hardware = boards[profile]
    firmware = 'Ascent_VRX_Max_19_2_17'
    host = vision_service.HOST
    if host != '/usrdata/ascent/runtime/vision-v1/visionctl':
        raise ValueError('Unexpected visual service path')
    paths = {'visionctl': 'root' + host, 'vision.h': 'sdk/vision.h',
             'libascent_vision.a': 'sdk/libascent_vision.a'}
    with ZipFile(kit) as archive:
        if sorted(archive.namelist()) != sorted([*paths, 'host.json']):
            raise ValueError('Unexpected visual kit inventory')
        files = {name: archive.read(name) for name in paths}
    if ({k: sha256(v).hexdigest() for k, v in files.items()} != hashes
            or files['vision.h'] != frame_header(age)):
        raise ValueError('Mismatched visual host components')
    # Bind the application to this exact profile and this exact visual
    # supervisor. The builder supplies every value, never the package.
    fields = dict(model=model, hardware=hardware, firmware=firmware,
                  profile=profile, host=host, digest=hashes['visionctl'])
    if not all(re.fullmatch(r'[A-Za-z0-9_./-]+', v) for v in fields.values()):
        raise ValueError('Invalid visual target')
    fields['binding'] = 'ascent-vision-v1/' + profile + '/' + hashes['visionctl']
    lines = ['#pragma once', 'namespace ascent { namespace target {']
    lines.extend(f'inline constexpr char {key}[] = "{value}";' for key, value in fields.items())
    lines.extend(['inline constexpr long bytes = %d;' % len(files['visionctl']), '}}', ''])
    paths['vision_target.h'] = 'sdk/vision_target.h'
    files['vision_target.h'] = '\n'.join(lines).encode('ascii')
    for header in ('graphics.h', 'graphics_host.h', 'graphics_v3.h', 'graphics_v3_source.h',
                   'vision_output.h', 'vision_qt.h', 'vision_session.h'):
        files[header] = Path(__file__).with_name(header).read_bytes()
        paths[header] = 'sdk/' + header
    destination.mkdir(mode=0o700)
    inventory = {}
    for name, relative in paths.items():
        path = destination / relative
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        path.write_bytes(files[name])
        path.chmod(0o700 if name == 'visionctl' else 0o600)
        inventory[relative] = sha256(files[name]).hexdigest()
    return dict(schema='ascent.vision.platform.v1', profile=profile, model=model,
                hardware=hardware, firmware=firmware, files=inventory,
                service=[host, 'serve', profile], frame_age_ms=age)
