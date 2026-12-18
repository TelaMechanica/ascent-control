"""First-generation Ascent VRX 19.2.17. Reuse only the verified service components.

The read-only root has no writable init.d. Preserve the existing Ground launch
and use the already active passive telemetry mirror. Never open the UART.
"""
import gzip
import re
import shlex
from hashlib import sha256

from . import netrunner_usb as usb, ownship_startup as owner
from .receiver_ssh import netrunner_boot_guard

TAP = '00b050f4e5d3b71423ddc8cb2cb3ef4cd76ce1c039d5eccfed6e7fa6e3ec9381'
LAUNCH = '7f11572a2ff9bf8b5d813a22c0ec9e14b6223e6a1d78c8428bc9a699f564940c'
GROUND_LAUNCH = 'f64dc6ba29f4118b2ff42ebe907ec0c71544a9890d9e5234df640442d235b93f'
START = '/usrdata/ascent/ownship/start.sh'
HOOK = (f'[ -f {START} ] && [ ! -L {START} ] && '
        f'[ "$(sha256sum {START} | cut -c1-64)" = {owner.BOOT} ] && '
        f'/bin/sh {START} </dev/null >/dev/null 2>&1 & # ascent-ownship-v1')


def encoded(data):
    # This receiver has gunzip and shell printf, but no base64 applet.
    octets = ''.join('\\0%03o' % b for b in gzip.compress(data, mtime=0))
    return "printf '%b' '" + octets + "' | gunzip -c"


def checks():
    return f"""(
set -eu
umask 077
base=/usrdata/ascent
dir=$base/ownship
native=$base/native-widgets-v1
start=/usrdata/run.sh
absent() {{ test ! -L "$1" && test ! -e "$1"; }}
match() {{
    test -f "$1" && test ! -L "$1" || exit 2
    actual=$(sha256sum "$1")
    test "${{actual%% *}}" = "$2" || exit 2
}}
for path in "$base" "$native" /usrdata/fpv; do
    test -d "$path" && test "$(readlink -f "$path")" = "$path" || exit 2
done
test -f "$start" && test ! -L "$start" && test -x "$start" || exit 2
test -f "$native/.enabled" && test ! -L "$native/.enabled" || exit 2
match /usrdata/fpv/ar_ldy_gnd {usb.GROUND17}
match /usrdata/fpv/fpv_gnd_run.sh {GROUND_LAUNCH}
match "$native/uart-launch.sh" {LAUNCH}
match "$native/libascent_native_uart_tap.so" {TAP}
p=$(pidof ar_ldy_gnd)
case "$p" in ''|*[!0-9]*) exit 2;; esac
actual=$(sha256sum "/proc/$p/exe")
case "${{actual%% *}}" in {usb.GROUND17}|{usb.SPECTATOR17}) ;; *) exit 2;; esac
grep -Fq " $native/libascent_native_uart_tap.so" "/proc/$p/maps"
ring=/tmp/ascent_ttyS2_tx.ring
test -f "$ring" && test ! -L "$ring" && test "$(wc -c < "$ring")" -eq 262256 || exit 2
test "$(head -c 16 "$ring" | hexdump -v -e '/1 "%02x"')" = 41524e47010000007000000000000400
absent /etc/init.d/S99zownship
absent /etc/init.d/S99zmapster-ownship
"""


def inspect_script(revision=None):
    text = checks()
    if revision is None:
        text += 'absent "$dir"\n'
    else:
        text += installed(revision)
    return text + r"""sha256sum "$start" | cut -d' ' -f1
awk '/fpv_gnd_run.sh|ascent-ownship|ascent\/ownship/{print}' "$start"
)"""


def installed(revision):
    if not re.fullmatch('[a-f0-9]{64}', revision):
        raise ValueError('OWNSHIP_CONFIG_INVALID')
    return f"""test -d "$dir" && test ! -L "$dir" || exit 2
match "$dir/ascent_ownship" {owner.DAEMON}
match "$dir/ownship-watch.sh" {owner.WATCH}
match "$dir/start.sh" {owner.BOOT}
match "$dir/config" {revision}
test -x "$dir/ascent_ownship" && test -x "$dir/start.sh" || exit 2
absent "$dir/supervisor.sh"
"""


def inventory(text, revision=None):
    lines = text.splitlines()
    if len(lines) not in (2, 3) or not re.fullmatch('[0-9a-f]{64}', lines[0]):
        raise ValueError('OWNSHIP_STARTUP_INVALID')
    anchor = lines[-1]
    if anchor != usb.GROUND_LINE:
        version = re.search(r'/pkg-([a-f0-9]{12})/stream.sh', anchor)
        if not version or anchor != usb.stream_line(version[1]):
            raise ValueError('OWNSHIP_STARTUP_INVALID')
    if len(lines) == 3 and (revision is None or lines[1] != HOOK):
        raise ValueError('OWNSHIP_STARTUP_INVALID')
    return lines[0], 'standalone' if len(lines) == 3 else 'pending'


def install(data, config, boot, before, finish=False):
    if not re.fullmatch('[a-f0-9]{64}', before) or not boot:
        raise ValueError('OWNSHIP_SESSION_INVALID')
    files = owner.read_package(data)
    script = checks() + netrunner_boot_guard(boot) + f"""
exec 9<"$base"
flock -nx 9
match "$start" {before}
absent /tmp/ascent_ownship_supervisor.lock
if pidof ascent_ownship >/dev/null; then exit 3; else test "$?" = 1; fi
tmp=$(mktemp -d "$base/.ownship-vrx.XXXXXX")
trap 'rm -f "$tmp/without" "$tmp/config" "$tmp/ascent_ownship" "$tmp/start.sh" "$tmp/ownship-watch.sh" "$tmp/run.before" "$tmp/next"; rmdir "$tmp"' EXIT
"""
    if not finish:
        script += 'absent "$dir"\n'
        for name, value in [('config', config), ('ascent_ownship', files['ascent_ownship']),
                            ('ownship-watch.sh', files['ownship-watch.sh']), ('start.sh', files['S99zownship'])]:
            script += f'''(set -C; {encoded(value)} > "$tmp/{name}")
match "$tmp/{name}" {sha256(value).hexdigest()}
'''
        script += """chmod 700 "$tmp/ascent_ownship" "$tmp/ownship-watch.sh" "$tmp/start.sh"
sync
absent "$dir"
mv "$tmp" "$dir"
trap - EXIT
tmp=$(mktemp -d "$base/.ownship-vrx.XXXXXX")
trap 'rm -f "$tmp/without" "$tmp/run.before" "$tmp/next"; rmdir "$tmp"' EXIT
"""
    script += installed(sha256(config).hexdigest())
    return script + f"""exec 8<"$dir"
flock -nx 8
absent "$dir/.config-lock"
match "$dir/config" {sha256(config).hexdigest()}
cp -p "$start" "$tmp/run.before"
match "$tmp/run.before" {before}
cp -p "$tmp/run.before" "$tmp/next"
awk -v hook={shlex.quote(HOOK)} '
/ascent-ownship|ascent\\/ownship/ {{exit 2}}
/fpv_gnd_run.sh/ {{print hook; count++}}
{{print}}
END {{if (count!=1) exit 2}}' "$tmp/run.before" > "$tmp/next"
sh -n "$tmp/next"
grep -Fvx {shlex.quote(HOOK)} "$tmp/next" > "$tmp/without"
match "$tmp/without" {before}
rm "$tmp/without"
backup="$dir/run.before-{before}"
if absent "$backup"; then mv "$tmp/run.before" "$backup"; fi
match "$backup" {before}
sync
match "$start" {before}
mv "$tmp/next" "$start"
sync
echo OWNSHIP_INSTALLED
)"""
