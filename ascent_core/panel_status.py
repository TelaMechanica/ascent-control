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
BUNDLE = '0d70927b3e7ddcdc34373d7da36c0d6d2a14f17d86d77ad78c4749ee767fbe76'
PAYLOAD = 'a6c82ac9ea1aa4cb0e4ea0d2b37bd863f19c2ff0b01f5b713264ebefb4c94794'
INSTALL = '82d9b84ffe02e3a1734a99731e738e72183432a423209c847d58a7e8dfc26f9b'
_SLOT = '00000000-0000-0000-0000-000000000000'
_BOOT = re.compile('[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}')
_PRESENT = 'PANEL_STATUS_PRESENT'


def _require(ok):
    if not ok:
        raise AccessDenied('PANEL_STATUS_UNVERIFIED')


def verified_upload(command, data):
    if type(data) is not bytes or len(data) != 5365760 or type(command) is not str or not command.isascii():
        return False
    normalized, count = _BOOT.subn(_SLOT, command)
    normalized = re.sub(r'vrx\.max\.(?:wf|hf) 1\.18\.[45]', '@PROFILE@ @FACTORY@', normalized)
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
    install = install.replace("@PROFILE@", receiver_profile(receiver)).replace("@FACTORY@", receipt["factory"])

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
                enrollment, script, 60 if payload else 12,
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
