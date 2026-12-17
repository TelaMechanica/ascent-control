"""First-generation Ascent VRX NetRunner card assets.

The SD handoff belongs to NetRunner. Loading it must leave the USB link up.
Starting the access point is a separate, explicit radio operation.
"""
from hashlib import sha256
from io import BytesIO
import re
from tarfile import TarInfo, open as open_tar
from zipfile import ZipFile

from .receiver_profiles import resolve_receiver_profile
from .service_access import AccessDenied
from .widget_release import PairedRelease

MIN_FREE_KIB = 5120
COMPONENT = '2.10.1'
RELEASE = 'netrunner-classic-' + COMPONENT
VARIANT = '70349d76545b43a9e53ec9ce8ffe833fa59932cffc21172e2559cdc465fdc6a4'
TRANSFER = '74fad01c771cea95f2e2599a1cda701a5366339b466803d23939db6cea4cac91'
FILES = {
    '8188fu.ko': 'bba7c6739bb4839821c336255714439849b453d0b94197f4b32847422ce85ee1',
    'busybox': '3f278e53cfd24c4ea0a2bdd148a53bd974e1cb6e79904562d5a7d1b451c465bc',
    'hostapd': 'c6b43d30f51ebcdd98bdd57491520925deb0df08c3b538c7953fdcd039eeffa7',
    'hostapd_cli': '4623a4c9e37d48119feefd0ae9d228ac0fbe2b401045f7ff8d4243f8b9089a70',
}


def supported(target):
    profile = resolve_receiver_profile(target.device_name, target.firmware)
    return (profile.get('definition_id') == 'vrx.classic' and profile['status'] == 'matched'
            and target.hardware == 'FPV-Ascent-Gnd-485-V1.1-1.0' and bool(target.serial_number))


def releases():
    from . import tracker_bench as bench

    result = {}
    for row in bench._catalog_rows(bench.manager_catalog()):
        if row['widget'] != 'netrunner':
            continue
        name = row['package']['name']
        spec = bench.UNIFIED_WIDGET_SPECS.get(name)
        if not spec or spec[4] != bench.NETRUNNER_BUNDLE:
            continue
        if not bench.manager_release_supported('netrunner', 'install', RELEASE + '@' + row['version']):
            continue
        result[name] = PairedRelease('netrunner', 'classic', row['version'], COMPONENT,
                                     row['provider']['sha256'], row['bundle']['sha256'], FILES)
    return result


def imported(library, pins, name, pair):
    from . import tracker_bench as bench

    with bench.open_folder(library) as folder:
        data = folder.read(name, folder.stat(name), bench.MAX_CONSOLIDATED_BYTES)
        bench.widget_release_catalog.verify_package(bench.manager_catalog(), name, data)
        _, components = bench._unified_widget(data, name, pins)
        desktop, bundle = bench.UNIFIED_WIDGET_SPECS[name][3:]
        for key in (desktop, bundle):
            if folder.read(key, folder.stat(key), bench.MAX_CONSOLIDATED_BYTES) != components[key]:
                raise ValueError('Imported NetRunner component differs')
        if sha256(components[bundle]).hexdigest() != pair.bundle_sha256:
            raise ValueError('Unverified receiver bundle')
        return components[bundle]


def payload(bundle):
    with ZipFile(BytesIO(bundle)) as outer:
        variant = outer.read('variants/classic.zip')
    if sha256(variant).hexdigest() != VARIANT:
        raise ValueError('Wrong receiver variant')
    output = BytesIO()
    with ZipFile(BytesIO(variant)) as archive, open_tar(fileobj=output, mode='w') as tar:
        for name, digest in FILES.items():
            data = archive.read('payload/' + name)
            if sha256(data).hexdigest() != digest:
                raise ValueError('Unverified Wi-Fi component')
            info = TarInfo(name)
            info.size, info.mode = len(data), 0o600
            tar.addfile(info, BytesIO(data))
    result = output.getvalue()
    if sha256(result).hexdigest() != TRANSFER:
        raise ValueError('Unexpected NetRunner card transfer')
    return result


# Use the same observation for offers and the final transaction check.
_RADIO = r"""
card_radio() {
    work=/tmp/ascent-ap-mode
    if [ -L "$work" ]; then echo busy; return; fi
    if ! test -r /proc/modules || ! command -v pidof >| /dev/null; then echo unknown; return; fi
    if grep -Eq '^(8188fu|rtl8188fu) ' /proc/modules; then echo busy; return
    elif [ "$?" != 1 ]; then echo unknown; return; fi
    for process in hostapd wpa_supplicant; do
        if pidof "$process" >| /dev/null 2>&1; then echo busy; return
        elif [ "$?" != 1 ]; then echo unknown; return; fi
    done
    if [ -e /sys/class/net/wlan0 ]; then echo busy; return; fi
    if [ ! -e "$work" ]; then echo idle; return; fi
    # The automatic manager allocates this directory before waiting for USB.
    # No radio attempt may have begun on this boot.
    if [ -d "$work" ] && [ "$(cat /sys/class/net/usb0/carrier 2>| /dev/null)" = 1 ] &&
       pidof ascent_autowifi >| /dev/null 2>&1; then
        for attempt in "$work"/.auto-attempt-* "$work"/ap-*; do
            if [ -e "$attempt" ] || [ -L "$attempt" ]; then echo busy; return; fi
        done
        echo usb_held
    else echo busy; fi
}
"""

# Appended to the existing card observation. A verified legacy installation
# remains readable, but only a paired, exclusively owned tree is removable.
PROBE = _RADIO + r"""
card=/usrdata/record
parent=$card/ascent
root=$parent/netrunner-vrx-v1
pending=$parent/.netrunner-card-pending
echo __CARD_OWNER__
(
    test "$(readlink -f "$card")" = "$card" || exit 1
    test ! -L "$parent" && test ! -L "$root" && test ! -L "$pending" || exit 1
    if [ -e "$parent" ]; then test -d "$parent" || exit 1; fi
    if [ -e "$pending" ]; then
        test ! -e "$root" || exit 1
        dir=$pending
        phase=pending
    elif [ -e "$root" ]; then
        dir=$root
        phase=installed
    else
        echo empty
        exit 0
    fi
    test -d "$dir" || exit 1
    empty=yes
    for item in "$dir"/* "$dir"/.[!.]* "$dir"/..?*; do
        test ! -L "$item" || exit 1
        test -e "$item" || continue
        empty=no
        test -f "$item" || exit 1
        case "${item##*/}" in 8188fu.ko|busybox|hostapd|hostapd_cli|.ac-release) ;; *) exit 1;; esac
    done
    if [ "$phase" = pending ] && [ "$empty" = yes ]; then
        echo empty
        exit 0
    fi
    test -f "$dir/.ac-release" && test "$(wc -c < "$dir/.ac-release")" -le 4096 || exit 1
    receipt=$(sha256sum "$dir/.ac-release") || exit 1
    echo "$phase ${receipt%% *}"
) || echo unknown
echo __CARD_RADIO__
card_radio
"""


def observation(handoff, pairs):
    sd = handoff.get('sd') or {}
    assets = handoff.get('wifi_assets')
    owner = handoff.get('card_owner', '')
    if sd.get('mounted') is not True:
        return 'unknown', None
    if owner == 'empty' and assets == 'absent':
        return 'empty', None
    for pair in pairs.values():
        if owner == 'pending ' + pair.digest and assets == 'absent':
            return 'pending', pair
        if owner == 'installed ' + pair.digest and assets == 'verified':
            return 'installed', pair
    return 'unknown', None


def receipt_update(pair, current):
    return (current is not None and pair.files == current.files
            and pair.bundle_sha256 == current.bundle_sha256 and version(pair) > version(current))


def upgrade_view(current):
    """Allow the current desktop to show a verified same-bundle upgrade.

    Policy writes still require the exact installed pair in netrunner_usb.policy.
    """
    from .netrunner_usb import PACKAGE
    candidate = releases().get(PACKAGE)
    if candidate and receipt_update(candidate, current):
        return candidate
    return None


def offers(report, handoff, library, pins):
    pairs = releases()
    state, current = observation(handoff, pairs)
    if state == 'unknown':
        return report
    report['files_present'] = state != 'empty'
    if state == 'installed':
        report.update(installed_version=current.version, component_version=COMPONENT)
    if state == 'pending':
        report['recovery_required'] = True
    sd = handoff['sd']
    if sd.get('writable') is not True:
        return report
    held = state == 'installed' and handoff.get('card_radio') == 'usb_held'
    if not held and handoff.get('card_radio') != 'idle':
        report['widget_storage']['netrunner_change'] = (
            'radio_busy' if handoff.get('card_radio') == 'busy' else 'check_radio')
        return report

    def offer(action, pair):
        report['available_releases'].append(dict(
            action=action, id=RELEASE + '@' + pair.version, version=pair.version))

    if state == 'pending':
        offer('recover', current)
        return report
    if current:
        if not held:
            offer('unload', current)
    elif sd.get('free_kib', 0) < MIN_FREE_KIB:
        report['widget_storage']['netrunner_change'] = (
            'low_space' if 'free_kib' in sd else 'check_space')
        return report
    for name, pair in sorted(pairs.items(), key=lambda item: version(item[1]), reverse=True):
        if pair == current or (held and not receipt_update(pair, current)):
            continue
        try:
            imported(library, pins, name, pair)
        except (OSError, ValueError):
            continue
        if not current:
            offer('install', pair)
            break
        elif version(pair) > version(current):
            offer('update', pair)
        else:
            offer('rollback', pair)
    return report


def version(pair):
    return tuple(map(int, pair.version.split('.')))


_GUARD = r"""
set -eu
umask 077
card=/usrdata/record
test "$(readlink -f "$card")" = "$card"
cd "$card"
mounted() {
    awk '$2=="/usrdata/record" {n++; if ($1=="/dev/mmcblk2p1" &&
        ($3=="vfat" || $3=="exfat") && $4~/^rw(,|$)/) ok=1}
        END {exit !(n==1 && ok)}' /proc/mounts &&
    test . -ef "$card"
}
absent() { test ! -e "$1" && test ! -L "$1"; }
regular() { test -f "$1" && test ! -L "$1"; }
""" + _RADIO + r"""
idle() {
    case "$(card_radio)" in
        idle) return 0;;
        usb_held) test "$permit_held" = yes;;
        *) return 1;;
    esac
}
mounted && idle || exit 8
claim=/tmp/.ac-netrunner-card.$$
mkdir "$claim"
trap 'rmdir "$claim"' EXIT
trap 'exit 9' HUP INT TERM
for other in /tmp/.ac-netrunner-card.*; do
    test "$other" != "$claim" || continue
    case "${other##*.}" in ''|*[!0-9]*) exit 8;; esac
    test ! -d "/proc/${other##*.}" || exit 8
done
if absent ascent; then mkdir ascent; fi
test ! -L ascent && test -d ascent || exit 8
root=ascent/netrunner-vrx-v1
stage=ascent/.netrunner-card-pending
check_dir() {
    test -d "$1" && test ! -L "$1" || return 1
    for item in "$1"/* "$1"/.[!.]* "$1"/..?*; do
        absent "$item" && continue
        regular "$item" || return 1
        case "${item##*/}" in 8188fu.ko|busybox|hostapd|hostapd_cli|.ac-release) ;; *) return 1;; esac
    done
}
matches() {
    regular "$1" || return 1
    sum=$(sha256sum "$1") || return 1
    test "${sum%% *}" = "$2"
}
"""


def write_guard(*, permit_held=False):
    # Only identical-file receipt upgrades and staging a new next-boot policy
    # are safe while the existing automatic manager is waiting on USB.
    return ('permit_held=yes\n' if permit_held else 'permit_held=no\n') + _GUARD


def command(boot, action, pair, current):
    from .receiver_ssh import netrunner_boot_guard

    if not boot:
        raise AccessDenied('WIDGET_BOOT_UNVERIFIED')
    upgrade = action == 'update' and receipt_update(pair, current)
    script = netrunner_boot_guard(boot) + write_guard(permit_held=upgrade)
    checks = ''.join(f'matches "$dir/{key}" {digest}\n' for key, digest in FILES.items())
    # Retain private settings on unload, but never leave an enabled boot
    # hook after removal or downgrade to a provider without this capability.
    if (current and version(current) >= (2, 10, 13) and
            (action == 'unload' or (action == 'rollback' and version(pair) < (2, 10, 13)))):
        from .netrunner_usb import D, MARKER, START
        script += f"""
if ! absent {START}; then
    regular {START}
    if grep -Fq '{MARKER}' {START}; then
        test "$(readlink -f {D})" = {D}
        if absent {D}/disabled; then
            (set -C; echo AC_USB_DISABLED > {D}/disabled)
            sync
        fi
        regular {D}/disabled
        grep -qx AC_USB_DISABLED {D}/disabled
    fi
fi
"""
    if (current and version(current) >= (2, 10, 19) and
            (action == 'unload' or (action == 'rollback' and version(pair) < (2, 10, 19)))):
        from .netrunner_usb import D, STREAM_MARK, START
        script += f"""
if ! absent {START}; then
    regular {START}
    if grep -Fq '{STREAM_MARK}' {START}; then
        test "$(readlink -f {D})" = {D}
        if absent {D}/stream-off; then
            (set -C; echo AC_STREAM_OFF > {D}/stream-off)
            sync
        fi
        regular {D}/stream-off
        grep -qx AC_STREAM_OFF {D}/stream-off
    fi
fi
"""
    if action == 'install' and current is None:
        script += f"""
absent "$root"
# Power loss can leave an empty staging directory on either side of the receipt.
# rmdir is atomic and refuses non-empty directories, including hidden files.
if ! absent "$stage"; then
    test ! -L "$stage"
    rmdir "$stage"
fi
df -k "$card" | awk '$1=="/dev/mmcblk2p1" && $NF=="/usrdata/record" &&
    $4~/^[0-9]+$/ && $4>={MIN_FREE_KIB} {{ok=1}} END {{exit !ok}}'
mkdir "$stage"
printf '%s' '{pair.document}' > "$stage/.ac-release"
matches "$stage/.ac-release" {pair.digest}
sync
tar -xf - -C "$stage"
dir=$stage
check_dir "$dir"
{checks}
mounted && idle && absent "$root" || exit 10
mv "$stage" "$root"
"""
    elif action in ('unload', 'recover') and current == pair:
        if action == 'unload':
            script += f"""
absent "$stage"
dir=$root
check_dir "$dir"
matches "$dir/.ac-release" {pair.digest}
{checks}
mounted && idle || exit 10
mv "$root" "$stage"
"""
        script += f"""
absent "$root"
check_dir "$stage"
matches "$stage/.ac-release" {pair.digest}
mounted && idle || exit 10
"""
        # A staged directory is never live. Only these four fixed paths
        # may be incomplete after an interrupted extraction.
        script += ''.join(f'rm -f "$stage/{name}"\n' for name in FILES)
        script += 'rm "$stage/.ac-release"\nrmdir "$stage"\n'
    elif (current and pair.files == current.files and pair.bundle_sha256 == current.bundle_sha256
          and ((action == 'update' and version(pair) > version(current))
               or (action == 'rollback' and version(pair) < version(current)))):
        script += f"""
absent "$stage"
dir=$root
check_dir "$dir"
matches "$dir/.ac-release" {current.digest}
{checks}
next=$(mktemp ascent/.netrunner-receipt.XXXXXX)
printf '%s' '{pair.document}' > "$next"
matches "$next" {pair.digest}
mounted && idle && matches "$dir/.ac-release" {current.digest} || exit 10
mv -f "$next" "$dir/.ac-release"
"""
    else:
        raise AccessDenied('NETRUNNER_RELEASE_UNVERIFIED')
    return script + 'sync\nmounted\necho NETRUNNER_CARD_OK\n'


def verified_upload(script, data):
    match = re.search(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', script)
    return (bool(match) and len(data) == 4382720 and sha256(data).hexdigest() == TRANSFER
            and any(script == command(match[0], 'install', pair, None) for pair in releases().values()))


def apply(service, target, binding, library, pins, release_id, action, boot):
    from .receiver_ssh import check_netrunner_boot_reply

    if not supported(target) or binding != target.binding:
        raise AccessDenied('NETRUNNER_PROFILE_UNSUPPORTED')
    pairs = releases()
    selected = next(((name, pair) for name, pair in pairs.items()
                     if release_id == RELEASE + '@' + pair.version), None)
    if not selected:
        raise AccessDenied('NETRUNNER_RELEASE_UNVERIFIED')
    name, pair = selected
    transfer = None
    if action in ('install', 'update', 'rollback'):
        try:
            bundle = imported(library, pins, name, pair)
            if action == 'install':
                transfer = payload(bundle)
        except (OSError, ValueError) as exc:
            raise AccessDenied('NETRUNNER_RELEASE_UNVERIFIED') from exc
    with service.enrolled(target, key_type=None) as enrollment:
        handoff = service._read_netrunner_classic_handoff(enrollment, boot=boot)
        state, current = observation(handoff, pairs)
        expected = {'install': 'empty', 'recover': 'pending'}.get(action, 'installed')
        if state != expected or not (handoff.get('sd') or {}).get('writable'):
            raise AccessDenied('NETRUNNER_CARD_CHANGED')
        held_update = (handoff.get('card_radio') == 'usb_held' and action == 'update'
                       and receipt_update(pair, current))
        if handoff.get('card_radio') != 'idle' and not held_update:
            raise AccessDenied('NETRUNNER_CARD_BUSY')
        if action == 'install' and handoff['sd'].get('free_kib', 0) < MIN_FREE_KIB:
            raise AccessDenied('NETRUNNER_CARD_CHANGED')
        script = command(boot, action, pair, current)
        enrollment.check()
        reply = service._transport._run_reviewed_widget_command(
            enrollment, script, 60, **({'source_data': transfer} if transfer else {}))
        enrollment.check()
        check_netrunner_boot_reply(reply.get('stdout'))
        if reply.get('rc') == 8:
            raise AccessDenied('NETRUNNER_CARD_BUSY')
        observed = observation(service._read_netrunner_classic_handoff(enrollment, boot=boot), pairs)
        wanted = ('empty', None) if action in ('unload', 'recover') else ('installed', pair)
        if reply.get('rc') != 0 or reply.get('stdout') != 'NETRUNNER_CARD_OK\n' or observed != wanted:
            raise AccessDenied('NETRUNNER_CARD_UNCONFIRMED')
        enrollment.check()
    return pair.digest[:16]
