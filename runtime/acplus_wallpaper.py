"""Private AC+ background staging for an enrolled, selected receiver."""
import base64
import binascii
import hashlib
import secrets
from threading import Lock
from time import monotonic
from tempfile import TemporaryFile

from ascent_core.receiver_profiles import widget_dependency_plan
from ascent_core.service_access import AccessDenied
from ascent_core.service_firmware import PLATFORM_MAX, platform_of
import wallpaper_image


MAX_JPEG_BYTES = 4 * 1024 * 1024
_SD_MOUNT = '/usrdata/record'
_DESTINATION = _SD_MOUNT + '/fpv_new_bg_1920x1080.jpg'
_CACHE_LOCK = Lock()
_PREPARED = None


def _selected_receiver(service):
    target = service._selector.capture()
    if not target.serial_number:
        raise AccessDenied('WALLPAPER_RECEIVER_UNSUPPORTED')
    if platform_of(target.device_name, target.firmware) == PLATFORM_MAX:
        return target, service._widget_target_document(target)
    if target.device_name == 'Ascent_VRX' and target.firmware == 'Ascent_G_Gnd_19_2_17':
        plan = widget_dependency_plan(target.device_name, getattr(target, 'hardware', None), target.firmware)
        if plan and plan['definition_id'] == 'vrx.classic':
            return target, {**service._widget_target_document(target),
                            'selection_epoch': target.binding.selection_epoch}
    raise AccessDenied('WALLPAPER_RECEIVER_UNSUPPORTED')


def _ground_command(digest):
    # Stay on the verified card even if it is unmounted during transfer.
    return f"""set -eu
umask 077
card={_SD_MOUNT}
dest=fpv_new_bg_1920x1080.jpg
no_card() {{ echo WALLPAPER_NO_CARD; exit 0; }}
check_card() {{
    awk '$2=="/usrdata/record" {{n++; if ($1=="/dev/mmcblk2p1" && ($3=="vfat" || $3=="exfat") && $4~/^rw(,|$)/) ok=1}} END {{exit !(n==1 && ok)}}' /proc/mounts &&
    test . -ef "$card" || no_card
}}
test "$(readlink -f "$card")" = "$card" && cd "$card" || no_card
check_card
tmp=$(mktemp .ascent-background.XXXXXX)
trap 'rm -f "$tmp"' EXIT
cat > "$tmp"
test "$(sha256sum "$tmp" | cut -d " " -f1)" = {digest}
check_card
test ! -L "$dest"
test ! -e "$dest" || test -f "$dest"
mv -f "$tmp" "$dest"
sync
check_card
test "$(sha256sum "$dest" | cut -d " " -f1)" = {digest}
echo WALLPAPER_STAGED"""


def review(service):
    target, document = _selected_receiver(service)
    with service.enrolled(target, key_type=None) as enrollment:
        enrollment.check()
    return {'ok': True, 'receiver': document}


def _jpeg(encoded):
    if not isinstance(encoded, str) or not 0 < len(encoded) <= ((MAX_JPEG_BYTES + 2) // 3) * 4:
        raise AccessDenied('WALLPAPER_JPEG_INVALID')
    try:
        data = base64.b64decode(encoded, validate=True)
        measured = wallpaper_image.measure(data)
    except (ValueError, binascii.Error) as error:
        raise AccessDenied('WALLPAPER_JPEG_INVALID') from error
    if (len(data) > MAX_JPEG_BYTES or measured['format'] != wallpaper_image.tile.JPEG
            or (measured['width'], measured['height']) != (1920, 1080)):
        raise AccessDenied('WALLPAPER_JPEG_INVALID')
    return data


def remember(result):
    global _PREPARED
    if result.get('ok') is True:
        try:
            jpeg = _jpeg(result.get('jpeg_base64'))
        except AccessDenied:
            return result
        with _CACHE_LOCK:
            token = secrets.token_urlsafe(24)
            _PREPARED = (token, monotonic() + 600, jpeg)
        return {**result, 'preparation_id': token}
    return result


def prepared(token):
    with _CACHE_LOCK:
        current = _PREPARED
        if not isinstance(token, str) or current is None or current[1] <= monotonic() or token != current[0]:
            raise AccessDenied('WALLPAPER_PREPARATION_EXPIRED')
        return current[2]


def stage(service, *, expected_target, preparation_id):
    """Stage and verify the vendor-format JPEG. Applying it occurs at reboot."""
    jpeg = prepared(preparation_id)
    target, document = _selected_receiver(service)
    if document != expected_target:
        raise AccessDenied('RECEIVER_BINDING_CHANGED')

    digest = hashlib.sha256(jpeg).hexdigest()
    ground = target.firmware == 'Ascent_G_Gnd_19_2_17'
    command = _ground_command(digest) if ground else (
        'set -e; umask 077; '
        f'test "$(readlink -f {_SD_MOUNT})" = {_SD_MOUNT}; '
        f'if ! grep -q " {_SD_MOUNT} " /proc/mounts; then echo WALLPAPER_NO_CARD; exit 0; fi; '
        f'tmp=$(mktemp {_SD_MOUNT}/.ascent-background.XXXXXX); '
        'trap \'rm -f "$tmp"\' EXIT; '
        f'test ! -L {_DESTINATION}; cat > "$tmp"; '
        f'test "$(sha256sum "$tmp" | cut -d " " -f1)" = {digest}; '
        f'mv -f "$tmp" {_DESTINATION}; sync; '
        f'test "$(sha256sum {_DESTINATION} | cut -d " " -f1)" = {digest}; '
        'echo WALLPAPER_STAGED'
    )
    transport = service._transport
    options = {'channel_timeout': 35, 'connect_timeout': 5} if ground else {}
    with service.enrolled(target, key_type=None) as enrollment:
        with transport._authenticated_args(target, enrollment.host_public_key,
                                           enrollment.credential, enrollment.check, stdin=True, **options) as (args, env):
            with TemporaryFile() as source:
                source.write(jpeg)
                source.seek(0)
                code, output = transport._capture([*args, command], env, source=source, timeout=30)
        enrollment.check()
    if code == 0 and output.strip() == b'WALLPAPER_NO_CARD':
        raise AccessDenied('WALLPAPER_SD_CARD_REQUIRED')
    if code != 0 or output.strip() != b'WALLPAPER_STAGED':
        raise AccessDenied('WALLPAPER_STAGE_UNCONFIRMED')
    return {'ok': True, 'staged': True, 'sha256': digest,
            'message': 'JPEG verified on the selected receiver. Reboot the receiver to apply it.'}
