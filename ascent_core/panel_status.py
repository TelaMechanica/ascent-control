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


# The installed hook extracts into a new directory. A stopped instance can
# leave its entire private runtime behind until the next boot. Reuse only
# the exact unpacked contents of the approved bundle, without replacing them.
_START = r"""
test "$(cat /proc/sys/kernel/random/boot_id)" = @BOOT@
test "$(sha256sum "$dir/selected" | cut -d' ' -f1)" = @SELECTION@
test -x "$dir/startup"
test ! -e /tmp/esp/lock && test ! -L /tmp/esp/lock || exit 2
test -d /ar8030soc/fw
test -z "$(pidof esp_upgrade || true)"
for staged in /ar8030soc/fw/esp_fw_*_*_*.bin; do
    test ! -e "$staged" && test ! -L "$staged" || exit 2
done
run=/tmp/ascent-panel-v1
for proc in /proc/[0-9]*/exe; do
    case "$(readlink "$proc" || true)" in "$run"/*) exit 2;; esac
done
test ! -L "$run"
IFS= read -r consent
test "$consent" = START
# The new process must not inherit the inspection lock or SSH channels.
trap '' HUP
if test ! -e "$run"; then
    test "$(df -Pk /tmp | awk 'END {print $4}')" -ge 24576
    "$hook" start 9<&- </dev/null >/dev/null 2>&1
else
    test -d "$run" && test "$(readlink -f "$run")" = "$run" || exit 2
    cd "$run"
    test "$(find . -print | LC_ALL=C sort | sha256sum | cut -d' ' -f1)" = f88a2a4c80717f33332656955d96e5849dea17cffdfd748326448ca0cdaa997a
    test -z "$(find . ! -type f ! -type d -print)"
    find . -type f | xargs ls -ldn | awk '$1 ~ /^-rw[x-]------$/ && $2==1 && $3==0 {n++} END {exit (n != 18)}'
    find . -type d | xargs ls -ldn | awk '$1=="drwx------" && $3==0 {n++} END {exit (n != 7)}'
    sha256sum -c - >/dev/null <<'PINS'
a46d2313a6c66c7cf13d0535ddbb22fc34fbc026eba7a5e208099b81d6be064d  host/approved
6499cb7bab92c3c31c430fd2128d6e269d0a6a538406a60b803047d315210aa0  host/caddx_picker_runtime.py
33f61cf92e8ed9eea7e23b622e61476036707b1e03dc9874787915948fcc7852  host/own_ap.py
5a410178d11a2e79d14a2820dd447e47927a040e057d2e66cfe71b890758dcdc  host/panel_actions.py
275b6832dfe03e8a9318cdf567d44d092e5a1bc96b72e09356dfe0aa25dfeca3  host/panel_main.py
554a0fb648006d729631f067986e1ccc4b11ecf768edaaab81821ddf96bf54a6  host/panel_mapster.py
1d0edba3615d6981ad48dace83c655190adcf8167ce066c3bd0f703075d95615  host/panel_mode.py
f7c3214a949fbb009e494ad629f0de0b9df43f80a50807ac572d12285f640518  host/panel_observations.py
160bb31cd221998014be80426c48bcee3cc1a08ed7f70feeb3bd66212d120222  host/panel_quality.py
df0cf012e1bb42754f1929615fce41f2eb6e0858b9ce39d0614dca789061707f  host/panel_service.py
5ed1d455ec45860679327ad8c12244092bd8e7ac98cee686b5c165e6012c4bb0  host/panel_startup.py
beee775c0b1aa9454b8c3157863ada9ac3315a469c2e55a0f0ef086dc4428ce7  host/panel_station.py
94f20ef84f9ab50565bca9bb2a60130f8d2d79b217b9654ef2c275638d4c9263  notices.txt
304aa87a76ebb13fd22d253ac157f14980ff2cdb23e6274f3b045571405e07dc  python/bin/python3.11
4da3eb8010076d0c9ca494ca3d7a179d1697093ceb7fdc05ca701bb2a4359fff  python/lib/libexpat.so.1
ffb1ab496e6eced03ab679075f9f2c415c7728a145cc7f63d614497102d73822  python/lib/libz.so.1
3db6d7c099f9aef410e52240fc419eae5125bf8f3a75a1f00327b42ff245f735  python/lib/python3.11/lib-dynload/termios.cpython-311-aarch64-linux-gnu.so
e9f59f093cd7758729e8b1c8764bb831472c0d46c6975b9528c4772f4ed79500  python/lib/python311.zip
PINS
    export PYTHONHOME="$run/python" LD_LIBRARY_PATH="$run/python/lib"
    "$run/python/bin/python3.11" -PBsS "$run/host/panel_main.py" 9<&- </dev/null >/dev/null 2>&1 &
fi
echo PANEL_START_REQUESTED
"""


def start(service, receiver, binding, boot, receipt, path):
    """Start an installed service once after confirmation of the current panel revision."""
    import time
    from .service_receiver import _APPROVED_PANEL_OPTIONS
    from .tracker_station import receiver_profile

    profile = receiver_profile(receiver)
    pin = (receipt['costume'], receipt['factory'], receipt['digest'])
    _require(profile in ('vrx.max.hf', 'vrx.max.wf') and receiver.get('firmware') == 'Ascent_VRX_Max_19_2_17')
    _require(pin[0] == 'C01' and pin in _APPROVED_PANEL_OPTIONS)
    inspect, _, _ = _files(path, boot)
    selection = sha256((profile + ' ' + pin[1] + '\n').encode('ascii')).hexdigest()
    request = inspect + '\n[ -d "$dir" ] || exit 2\n' + _START.replace('@BOOT@', boot).replace('@SELECTION@', selection)

    def check():
        service._require()
        current = service._selector.capture()
        _require(current.binding == binding and service._widget_target_document(current) == receiver)
        _require(service.panel_status_enabled() is True and pin in _APPROVED_PANEL_OPTIONS)
        return current

    def owner():
        check()
        return (service.panel_updater_inventory(reviewed_target=receiver) or {}).get('state')

    def verify():
        observed = service.panel_options(reviewed_target=receiver, binding=binding, boot_id=boot,
                                         independent=True)
        _require(observed == receipt and owner() == 'independent')
        check()
        return 'present'

    _require(provision(service, receiver, binding, boot, receipt, path) == 'present')
    state = owner()
    if state == 'independent':
        return verify()
    _require(state == 'present')
    with service.enrolled(check(), key_type=None) as enrollment:
        enrollment.check()
        # A stdin request is single-shot. Reconcile a lost reply by observing
        # the live owner, without a second launch or a second UART reader.
        try:
            reply = service._transport._run_reviewed_widget_command(
                enrollment, request, 18, source_data=b'START\n')
        except (AccessDenied, OSError, subprocess.TimeoutExpired):
            reply = None
        enrollment.check()
        check()
        if reply is not None:
            _require(reply.get('rc') == 0 and reply.get('stdout', '').splitlines() ==
                     [_PRESENT, 'PANEL_START_REQUESTED'])
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        time.sleep(.4)
        state = owner()
        if state == 'independent':
            return verify()
        _require(state in ('present', 'busy', None))
    raise AccessDenied('PANEL_STATUS_UNVERIFIED')
