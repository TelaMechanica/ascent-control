"""File-only provisioning for an approved independent Max panel display.

The private bundle is a component of the desktop build. No browser-supplied
paths, programs, package bytes or release approvals are accepted here.
"""
from hashlib import sha256
from io import BytesIO
import re
import stat
import subprocess
from zipfile import ZipFile

from .service_access import AccessDenied

NAME = 'ascent-panel-status-max.zip'
BUNDLE = '104f0fa8cd6c0b49037795fc2954a91c1fb08d95f71d2b6710d5556e365d0d55'
PAYLOAD = 'b0a59101601b6c68f4bc55720c03150ffdfcd1775419564e7c2ecf2cfd71e6d0'
INSTALL = 'df7b21e28f5c1d42e41ea6291447347f4729cf43fb5366b9fe8456f1a7440ea2'
_SLOT = '00000000-0000-0000-0000-000000000000'
_BOOT = re.compile('[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}')
_PRESENT = 'PANEL_STATUS_PRESENT'


def _require(ok):
    if not ok:
        raise AccessDenied('PANEL_STATUS_UNVERIFIED')


def verified_upload(command, data):
    if type(data) is not bytes or len(data) != 10414080 or type(command) is not str or not command.isascii():
        return False
    normalized, count = _BOOT.subn(_SLOT, command)
    return (count == 1 and _SLOT not in command and sha256(normalized.encode('ascii')).hexdigest() == INSTALL
            and sha256(data).hexdigest() == PAYLOAD)


def _files(path, boot):
    _require(type(boot) is str and _BOOT.fullmatch(boot) and boot != _SLOT)
    _require(not path.parent.is_symlink() and stat.S_ISREG(path.lstat().st_mode))
    with path.open('rb') as stream:
        raw = stream.read(10431277)
    _require(sha256(raw).hexdigest() == BUNDLE)
    with ZipFile(BytesIO(raw)) as bundle:
        inspect, install = (bundle.read(key).decode('ascii').replace(_SLOT, boot)
                            for key in ('inspect', 'install'))
        data = bundle.read('ascent-panel-status-max.tar')
    _require(verified_upload(install, data))
    return inspect, install, data


def provision(service, receiver, binding, boot, receipt, path, *, expected=None):
    """Inspect the dependency or install it once after an explicit revision check."""
    from .service_receiver import _APPROVED_PANEL_OPTIONS
    from .tracker_station import receiver_profile

    _require(receiver_profile(receiver) in ('vrx.max.hf', 'vrx.max.wf'))
    pin = (receipt['costume'], receipt['factory'], receipt['digest'])
    _require(pin[0] == 'C01' and pin in _APPROVED_PANEL_OPTIONS)
    _require(expected is None or (type(expected) is str and expected == receipt['revision']))
    inspect, install, data = _files(path, boot)

    def check():
        service._require()
        current = service._selector.capture()
        _require(current.binding == binding and service._widget_target_document(current) == receiver)
        _require(service.panel_status_enabled() is True and pin in _APPROVED_PANEL_OPTIONS)
        return current

    with service.enrolled(check(), key_type=None) as enrollment:
        def execute(script, payload=None):
            check()
            enrollment.check()
            reply = service._transport._run_reviewed_widget_command(
                enrollment, script, 90 if payload else 12,
                **({'source_data': payload} if payload else {}))
            enrollment.check()
            check()
            _require(reply.get('rc') == 0 and type(reply.get('stdout')) is str)
            return reply['stdout'].rstrip('\r\n')

        state = execute(inspect)
        if state == _PRESENT:
            return 'present'
        _require(state in ('PANEL_STATUS_ABSENT', 'PANEL_STATUS_PENDING'))
        if expected is None:
            return 'pending' if state == 'PANEL_STATUS_PENDING' else 'absent'
        # The framed transfer writes both input and split data under /tmp.
        _require(execute("df -Pk /tmp | awk 'END {if ($4 >= 24576) print 1}'") == '1')
        try:
            _require(execute(install, data) == _PRESENT)
        except (OSError, subprocess.TimeoutExpired, AccessDenied):
            # A lost reply may follow a complete publication. Reconcile with
            # a read on the same session, never a second upload.
            check()
        _require(execute(inspect) == _PRESENT)
        return 'present'
