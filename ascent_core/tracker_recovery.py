"""Two-way station recovery for legacy Max WF and profile-bound Max packages.

Host-only entry points. The receiver shell never runs a Python recovery agent.
Only reviewed application files cross the wire. Position, grid, old rollback
records and settings stay on the same receiver throughout.
"""
from dataclasses import dataclass
from hashlib import sha256
import gzip
import io
import os
from pathlib import Path, PurePosixPath
import re
import secrets
from subprocess import TimeoutExpired
import tarfile
from tempfile import TemporaryFile, NamedTemporaryFile

from .receiver_profiles import widget_dependency_plan
from .service_access import AccessDenied
from .receiver_ssh import _capture_keyscan, netrunner_boot_guard

# SHA-256 of sorted sha256sum lines for the base package with deployed
# adapter, both reviewed settings releases and their empty installation lock.
# Generated Python caches are excluded. Never reintroduce unverified bytecode.
_TREE = '688445cd460957d091747ded2a49a61fc8818857f254f2d8843d068b7946c3f9'
_DIRECTORIES = 'a0c7646b023b09659e7f722f8aadd4b3ea7bb697e21f266cfdb5d17dea0e9739'
_ROOTS = 'S99ztracker tracker-ingress uart-session python deps host station-settings'
_CURRENT = 'd95aea5e11b58ee9e89a926113bdc1f25063cb3295b4e1f8c61c6ddf4dd34052'
_LINKS = {
    'station-settings/current': _CURRENT,
    'python/lib/libexpat.so.1': 'libexpat.so.1.8.10',
    'python/lib/libexpatw.so.1': 'libexpatw.so.1.8.10',
    'python/lib/libffi.so.8': 'libffi.so.8.1.2',
    'python/lib/libz.so.1': 'libz.so.1.2.13',
    'python/lib/python3.11/_sysconfigdata__linux_aarch64-linux-gnu.py': '_sysconfigdata__aarch64-linux-gnu.py',
}
_MAX = 24 * 1024 * 1024
DUAL_PROFILES = frozenset({'vrx.max.wf', 'vrx.max.hf'})


def _require(ok):
    if not ok:
        raise AccessDenied('TRACKER_RECOVERY_UNVERIFIED')


@dataclass(frozen=True)
class StationInventory:
    """Derived from a verified package, never supplied by a widget request."""
    tree: str
    directories: str
    current: str
    count: int
    optional_panel: bool = False

    def __post_init__(self):
        _require(type(self.optional_panel) is bool)
        _require(type(self.count) is int and 0 < self.count <= 1024)
        for value in (self.tree, self.directories, self.current):
            _require(type(value) is str and re.fullmatch(r'[0-9a-f]{64}', value))

    def links(self):
        return {**_LINKS, 'station-settings/current': self.current}


def _bundle(source, *, inventory=None):
    """Rebuild a bounded archive in memory, never extract untrusted paths."""
    _require(isinstance(source, bytes) and 0 < len(source) <= _MAX)
    with gzip.GzipFile(fileobj=io.BytesIO(source)) as compressed:
        raw = compressed.read(64 * 1024 * 1024 + 1)
    _require(len(raw) <= 64 * 1024 * 1024)
    expected_links = _LINKS if inventory is None else inventory.links()
    expected_tree = _TREE if inventory is None else inventory.tree
    entries, links, seen = {}, {}, set()
    with tarfile.open(fileobj=io.BytesIO(raw), mode='r:') as archive:
        for item in archive:
            name = item.name
            path = PurePosixPath(name)
            _require(name not in seen and len(seen) < 1200 and path.parts
                     and not path.is_absolute() and '..' not in path.parts and str(path) == name
                     and path.parts[0] in _ROOTS.split() and len(name) <= 255
                     and not any(ord(c) < 32 or ord(c) >= 127 for c in name))
            seen.add(name)
            if item.isdir():
                continue
            if item.issym():
                _require(expected_links.get(name) == item.linkname)
                links[name] = item.linkname
                continue
            _require(item.type in (tarfile.REGTYPE, tarfile.AREGTYPE) and item.size <= _MAX)
            if name.startswith('python/') and name.endswith('.pyc'):
                _require(re.fullmatch(r'python/.+/__pycache__/[^/]+[.]cpython-311[.]pyc', name))
                continue
            entries[name] = (archive.extractfile(item).read(), item.mode)
    manifest = ''.join(sha256(entries[k][0]).hexdigest() + '  ' + k + '\n' for k in sorted(entries))
    _require(sha256(manifest.encode()).hexdigest() == expected_tree and links == expected_links)
    if inventory is not None:
        _require(len(entries) == inventory.count)
    out = io.BytesIO()
    with gzip.GzipFile(fileobj=out, mode='wb', mtime=0, compresslevel=3) as stream:
        with tarfile.open(fileobj=stream, mode='w', format=tarfile.GNU_FORMAT) as package:
            for name, (contents, mode) in sorted(entries.items()):
                info = tarfile.TarInfo(name)
                info.mode = 0o700 if mode & 0o111 else 0o600
                info.size = len(contents)
                package.addfile(info, io.BytesIO(contents))
            for name, dest in sorted(links.items()):
                info = tarfile.TarInfo(name)
                info.type, info.linkname = tarfile.SYMTYPE, dest
                if inventory is not None:
                    info.mode = 0o777
                package.addfile(info)
    return out.getvalue()


def _persist(directory, payload):
    directory = Path(directory)
    _require(directory.is_dir() and not directory.is_symlink())
    path = directory / ('tracker-' + sha256(payload).hexdigest() + '.tgz')
    if not path.exists():
        with NamedTemporaryFile(dir=directory, delete=False) as f:
            tmp = Path(f.name)
            try:
                f.write(payload)
                f.flush()
                os.fsync(f.fileno())
                f.close()
                os.replace(tmp, path)
            finally:
                tmp.unlink(missing_ok=True)
        if os.name != 'nt':
            fd = os.open(directory, os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
    _require(_load(path) == payload)
    return path


def _load(path):
    _require(path.is_file() and not path.is_symlink() and 0 < path.stat().st_size <= _MAX)
    payload = path.read_bytes()
    _require(path.name == 'tracker-' + sha256(payload).hexdigest() + '.tgz'
             and _bundle(payload) == payload)
    return payload


_VERIFY = r"""verify() (
    set -eu
    cd "$1"
    for n in python deps host station-settings; do test -d "$n"; test ! -L "$n"; done
    for n in S99ztracker tracker-ingress uart-session python/bin/python3.11 station-settings/current/receiver/S99ztracker-settings; do
        ordinary "$n"; test -x "$n"
    done
    test -z "$(find $files ! -type f ! -type d ! -type l -print)"
    test -z "$(find $files | grep -E '[^a-zA-Z0-9_./-]' || :)"
    dirs=$(find $files -type d | sed '/^python.*[/]__pycache__$/d' | sort | sha256sum)
    test "${dirs%% *}" = @DIRECTORIES@
    test "$(find $files -type l | wc -l)" -eq 6
    @LINKS@
    test "$(find $files -type f | xargs ls -ldn | awk '$2!=1 || $3!=0 {n++} END {print n+0}')" -eq 0
    test "$(find $files -type f | sed '/^python.*[.]pyc$/d' | wc -l)" -eq @FILE_COUNT@
    test "$(find python -type f -name '*.pyc' | grep -Evc '/__pycache__/[^/]+[.]cpython-311[.]pyc$' || :)" -eq 0
    hashes=$(find $files -type f | sed '/^python.*[.]pyc$/d' | sort | xargs sha256sum | sha256sum)
    test "${hashes%% *}" = @TREE@
)
"""

_COMMON = r"""
set -eu
umask 077
export LC_ALL=C
base=/usrdata/ascent/widgets
root=$base/tracker
held=$base/.tracker-preserved
retired=$base/@RETIREMENT@
init=/etc/init.d
run=/tmp/ascent-tracker
port=/tmp/esp/lock
main=$init/S99ztracker
settings=$init/S99ztracker-settings
target=$root/station-settings/current/receiver/S99ztracker-settings
files='@ROOTS@'
die() { exit 76; }
absent() { test ! -e "$1" && test ! -L "$1"; }
ordinary() { test -f "$1" && test ! -L "$1"; }
digest() { v=$(sha256sum "$1") || die; echo "${v%% *}"; }
position_digest() {
    if absent "$1" && [ "@NEW_STATION@" = yes ]; then echo unset; return; fi
    ordinary "$1" || die
    digest "$1"
}
check_system() {
    test "$(readlink -f "$base")" = "$base"
    test "$(readlink -f "$init")" = "$init"
    test "$(uname -m)" = aarch64
    # Packaged Tracker handles missing RTC support itself. Preserve the
    # legacy prerequisite and reject any substituted hook on both paths.
    if [ "@NEW_STATION@" != yes ] || ! absent "$init/S99y-ascent-rtc"; then
        ordinary "$init/S99y-ascent-rtc"
        test "$(digest "$init/S99y-ascent-rtc")" = ee7851f3997c1e868ff8ba7e942d293e438c3289b1c7853a1d36ada0fba4f753
    fi
    for fw in /ar8030soc/fw/esp_fw_*_*_*.bin; do absent "$fw" || die; done
}
check_data() {
    test "$(readlink -f "$1")" = "$1"
    if ! absent "$1/position.conf" || [ "@NEW_STATION@" != yes ]; then
        ordinary "$1/position.conf"
        test "$(wc -c < "$1/position.conf")" -le 256
    fi
    test "$(readlink -f "$1/data")" = "$1/data"
    ordinary "$1/data/egm96_15.gtx"
    test "$(digest "$1/data/egm96_15.gtx")" = @GRID@
}
links() {
    test "$(readlink "$main")" = "$root/S99ztracker" &&
    test "$(readlink "$settings")" = "$target"
}
@VERIFIER@
# An independent AC+ panel never yields its UART to a no-panel Tracker.
# Verify the sole live owner, its launch inputs and both open endpoints.
independent_panel() (
    test "@OPTIONAL_PANEL@" = yes || test "${main##*/}" = .acplus-tracker-paused || return 1
    ordinary "$port" && test "$(readlink -f "$port")" = "$port" && test "$(wc -c < "$port")" -le 64 || return 1
    exec 4<"$port"
    lease=/proc/self/fd/4
    test "$lease" -ef "$port" || return 1
    line=$(cat "$lease") || return 1
    printf '%s\n' "$line" | grep -Eq '^panel-service-v1:[1-9][0-9]*:[1-9][0-9]*$' || return 1
    case "$line" in *[!a-z0-9:-]*) return 1;; esac
    test "$(wc -c < "$lease")" = "$((${#line}+1))" || return 1
    pid=${line%:*}
    proc=/proc/${pid#*:}
    home=/tmp/ascent-panel-v1
    bin=$home/python/bin/python3.11
    script=$home/host/panel_main.py
    base_panel=/usrdata/ascent/panel-service-v1
    test "$(readlink "$init/S99zzacpanel")" = "$base_panel/startup" || return 1
    for file in "$bin" "$script" "$base_panel/startup"; do
        ordinary "$file" && test "$(readlink -f "$file")" = "$file" || return 1
    done
    test "$(digest "$base_panel/startup")" = 194360d04e105b3c8d2b2f65175262af33c05b41cfe3124e6f8cd3756d58ceb4 &&
    test "$(readlink "$proc/exe")" = "$bin" && test "$proc/exe" -ef "$bin" &&
    test "$(digest "$proc/exe")" = 304aa87a76ebb13fd22d253ac157f14980ff2cdb23e6274f3b045571405e07dc &&
    test "$(digest "$script")" = 275b6832dfe03e8a9318cdf567d44d092e5a1bc96b72e09356dfe0aa25dfeca3 &&
    test "$(digest "$proc/cmdline")" = 62d6c8095515328452bfa57158360fa5da5f735b1a3036ab397939e66bd5f538 || return 1
    sock=/tmp/ascent-panel/panel-reply.sock
    test -S "$sock" && test "$(readlink -f "$sock")" = "$sock" || return 1
    inode=$(awk -v path="$sock" '$8==path && $5=="0002" {print $7}' /proc/net/unix) || return 1
    case "$inode" in ''|0*|*[!0-9]*) return 1;; esac
    uart=
    owns=no
    bound=no
    for fd in "$proc"/fd/*; do
        if test "$fd" -ef "$lease"; then owns=yes; fi
        if test "$(readlink "$fd" || :)" = "socket:[$inode]"; then bound=yes; fi
        if test "$fd" -ef /dev/ttyS0; then
            grep -Eq '^flags:[[:space:]]+[0-7]*[26]$' "$proc/fdinfo/${fd##*/}" || return 1
            uart=$fd
        fi
    done
    test "$owns" = yes && test "$bound" = yes && test -n "$uart" &&
    exclusive_uart "$uart" && test "$uart" -ef /dev/ttyS0 &&
    ordinary "$port" && test "$port" -ef "$lease" && test "$(cat "$lease")" = "$line"
)
healthy() {
    ordinary "$run/bridge.pid" && ordinary "$run/settings.pid" || return 1
    bridge=$(cat "$run/bridge.pid") || return 1
    supervisor=$(cat "$run/settings.pid") || return 1
    case "$bridge:$supervisor" in *[!0-9:]*|:*|*:) return 1;; esac
    test "$(readlink /proc/$bridge/exe)" = "$root/python/bin/python3.11" &&
    test "$(readlink /proc/$supervisor/exe)" = "$root/python/bin/python3.11" &&
    test "$(tr '\000' '\n' < /proc/$bridge/cmdline | sed -n '2p')" = "$root/host/receiver_ingress.py" &&
    test "$(tr '\000' '\n' < /proc/$supervisor/cmdline | sed -n '2p')" = "$root/station-settings/current/host/station_supervisor.py" &&
    test -S "$run/panel-station.sock" &&
    test -s "$run/status.json" || return 1
    if [ "@OPTIONAL_PANEL@" = yes ] && { absent "$port" || independent_panel; }; then
        absent "$run/panel-reply.sock" || return 1
        children=0
        for exe in /proc/[0-9]*/exe; do
            test "$(readlink "$exe" || :)" = "$root/tracker-ingress" || continue
            proc=${exe%/exe}
            test "$(awk '/^PPid:/ {print $2}' "$proc/status")" = "$bridge" || return 1
            test "$(tr '\000' '\n' < "$proc/cmdline")" = "$root/tracker-ingress
--no-panel" || return 1
            children=$((children+1))
        done
        test "$children" = 1 || return 1
        if absent "$port"; then uart_released; else independent_panel; fi
        return $?
    fi
    ordinary "$port" && test -S "$run/panel-reply.sock" || return 1
    n=0
    uart=
    for exe in /proc/[0-9]*/exe; do
        test "$(readlink "$exe" || :)" = "$root/tracker-ingress" || continue
        proc=${exe%/exe}
        owner=$(awk '/^PPid:/ {print $2}' "$proc/status") || return 1
        test "$(cat "$port")" = "tracker:$owner" || return 1
        for fd in "$proc"/fd/*; do
            test "$(readlink "$fd" || :)" = /dev/ttyS0 || continue
            grep -Eq '^flags:[[:space:]]+[0-7]*[26]$' "$proc/fdinfo/${fd##*/}" || return 1
            uart=$fd
            n=$((n+1))
        done
    done
    test "$n" = 1 && exclusive_uart "$uart"
}
exclusive_uart() {
    for fd in /proc/[0-9]*/fd/*; do
        test "$fd" -ef /dev/ttyS0 || continue
        test "$fd" = "$1" || return 1
    done
    return 0
}
uart_released() {
    # The stock display opens the panel port again when uart-session
    # releases its lock. Accept one descriptor on that exact executable.
    seen=no
    for fd in /proc/[0-9]*/fd/*; do
        test "$fd" -ef /dev/ttyS0 || continue
        test "$seen" = no || return 1
        proc=${fd%/fd/*}
        gui=/ar8030soc/GlassesUI
        test -x "$gui" && test ! -L "$gui" || return 1
        test "$(readlink "$proc/exe")" = "$gui" && test "$proc/exe" -ef "$gui" || return 1
        seen=yes
    done
    return 0
}
# Only the independent status bridge may yield to an absent Tracker.
# Observe without interrupting the display. A confirmed restore requests
# handback on this lease inode under the existing Tracker install lock.
panel_handoff() (
    absent "$root" && absent "$main" && absent "$settings" || return 1
    ordinary "$port" && test "$(wc -c < "$port")" -le 64 || return 1
    exec 4<"$port"
    lease=/proc/self/fd/4
    test "$lease" -ef "$port" || return 1
    line=$(cat "$lease") || return 1
    case "$line" in *[!a-z0-9:-]*) return 1;; esac
    printf '%s\n' "$line" | grep -Eq '^panel-status-v1:[1-9][0-9]*:[1-9][0-9]*$' || return 1
    test "$(wc -c < "$lease")" = "$((${#line}+1))" || return 1
    stock=${line##*:}
    parent=${line%:*}
    parent=${parent#*:}
    owns=no
    for fd in /proc/"$parent"/fd/*; do
        if test "$fd" -ef "$lease"; then owns=yes; break; fi
    done
    test "$owns" = yes || return 1
    uart=
    for fd in /proc/[0-9]*/fd/*; do
        test "$fd" -ef /dev/ttyS0 || continue
        test -z "$uart" || return 1
        uart=$fd
    done
    test -n "$uart" || return 1
    bridge=${uart%/fd/*}
    test "$(awk '/^PPid:/ {print $2}' "$bridge/status")" = "$parent" || return 1
    test "$(digest "$bridge/exe")" = 42c3e80cf633d5918de717482d7124eca1523469e70b9e638dfa91df2e6714b0 || return 1
    ordinary "$port" && test "$port" -ef "$lease" && test "$(cat "$lease")" = "$line" || return 1
    test "$panel_mode" = observe && return 0
    test "$panel_mode" = restore || return 1
    flock -nx 4 || return 1
    n=0
    until absent "$port" && test "$(tail -n 1 "$lease")" = stock-returned; do
        test "$n" -lt 10 || return 1
        sleep 1
        n=$((n+1))
    done
    test "$(cat "$lease")" = "$(printf '%s\nstock-returned' "$line")" || return 1
    uart_released || return 1
    for fd in /proc/"$stock"/fd/*; do
        if test "$fd" -ef /dev/ttyS0; then
            # A new lease can appear between observing the missing lock
            # and reading the ACK from the original, still-open inode.
            absent "$port" || return 1
            return 0
        fi
    done
    return 1
)
panel_mode=closed
field_restore=no
idle() {
    for f in "$run/bridge.pid" "$run/settings.pid"; do
        absent "$f" || return 1
    done
    for exe in /proc/[0-9]*/exe; do
        case "$(readlink "$exe" || :)" in "$root"/*|"$held"/*|"$retired"/*) return 1;; esac
    done
    for f in "$run/panel-reply.sock" "$run/panel-station.sock"; do
        absent "$f" && continue
        test "${1:-}" = stopping && unbound_socket "$f" || return 1
    done
    if absent "$port"; then
        uart_released
    else
        independent_panel || { test -z "${1:-}" && panel_handoff; }
    fi
}
unbound_socket() {
    test "$(readlink -f "$run")" = "$run" && test ! -L "$1" && test -S "$1" || return 1
    awk -v path="$1" '
        NR==1 && $1=="Num" && $8=="Path" { header=1 }
        $8==path { busy=1 }
        END { exit (!header || busy) }
    ' /proc/net/unix
}
start() {
    "$main" start 6>&- 7>&- 8>&- 9>&- >&2 || return 1
    "$settings" start 6>&- 7>&- 8>&- 9>&- >&2 || return 1
    i=0
    until healthy; do test "$i" -lt 15 || return 1; sleep 1; i=$((i+1)); done
}
compressed_volume() {
    awk -v dir="$1" '
    $2=="/" || dir==$2 || index(dir,$2 "/")==1 {
        if (length($2)>=longest) { longest=length($2); fs=$3 }
    }
    END { exit (fs!="ubifs") }
' /proc/mounts
}
seed_space() {
    available=$(df -Pk "$1" | awk 'END {print $4}')
    if compressed_volume "$1"; then
        # Restore floor plus 6 MiB for the separate elevation grid.
        test "$available" -ge 30720
    else
        test "$available" -ge 45056
    fi
}
check_system
lock=$base/.tracker-install.lock
if [ "@BLANK_MODE@" != closed ] && absent "$lock"; then
    # Serialize first use on the existing parent. Observation never creates
    # a directory or lock. A missing lock on a nonempty station is a conflict.
    parent=${base%/*}
    test -d "$parent" && test "$(readlink -f "$parent")" = "$parent" || die
    exec 3<"$parent"
    flock -nx 3
    absent "$lock"
    absent "$base" || test -d "$base"
    test ! -L "$base"
    for entry in "$root" "$held" "$retired" "$base/@OTHER_RETIREMENT@" "$main" "$settings" "$init/.acplus-tracker-paused"; do
        absent "$entry"
    done
    if [ "@BLANK_MODE@" = seed ]; then
        panel_mode=observe
        idle
        seed_space "$parent"
        if absent "$base"; then mkdir "$base"; fi
        test "$(readlink -f "$base")" = "$base"
        ( set -C; : > "$lock" )
    fi
fi
if [ "@BLANK_MODE@" != observe ] || ! absent "$lock"; then
    ordinary "$lock"
    exec 9<"$lock"
    flock -nx 9
fi
absent "$base/@OTHER_RETIREMENT@"@ON_CONFLICT@
"""

# Only for the reviewed paused WF 0.2.0 to fields-only 0.2.3 switch.
# Reuse verification and both rehearsals, but never restart the old bridge.
_PAUSED = r"""
absent "$main"
main=$init/.acplus-tracker-paused
healthy() {
    absent "$init/S99ztracker" && absent "$run/bridge.pid" || return 1
    ordinary "$run/settings.pid" && test -S "$run/panel-station.sock" || return 1
    supervisor=$(cat "$run/settings.pid") || return 1
    case "$supervisor" in ''|*[!0-9]*) return 1;; esac
    test "$(readlink /proc/$supervisor/exe)" = "$root/python/bin/python3.11" &&
    test "$(tr '\000' '\n' < /proc/$supervisor/cmdline | sed -n '2p')" = "$root/station-settings/current/host/station_supervisor.py" || return 1
    for exe in /proc/[0-9]*/exe; do
        test "$(readlink "$exe" || :)" != "$root/tracker-ingress" || return 1
    done
    absent "$run/panel-reply.sock" || unbound_socket "$run/panel-reply.sock" || return 1
    if absent "$port"; then uart_released; else independent_panel; fi
}
start() {
    "$settings" start 6>&- 7>&- 8>&- 9>&- >&2 || return 1
    i=0
    until healthy; do test "$i" -lt 15 || return 1; sleep 1; i=$((i+1)); done
}
"""

_LIVE = r"""
absent "$held"
absent "$retired"
check_data "$root"
links
ordinary "$root/station-settings/install.lock"
exec 8<"$root"
exec 7<"$root/station-settings/install.lock"
flock -nx 8
flock -nx 7
verify "$root"
healthy
"""

_CAPTURE = """
cd "$root"
tar czf - $files
"""

_RETIRE = r"""
verify "$held"
# Only literal reviewed components. No traversal of retained user directories.
absent "$retired"
mkdir "$retired"
for file in $files; do mv -T "$held/$file" "$retired/$file"; done
verify "$retired"
sync
for file in $files; do rm -rf "$retired/$file"; done
rmdir "$retired"
for file in $files; do absent "$held/$file"; done
sync
check_data "$held"
idle
absent "$main"
absent "$settings"
absent "$root"
"""

_DETACH = r"""
# Retain the original directory and all non-package content on-device.
config=$(position_digest "$root/position.conf")
phase=settings
restore() {
    trap - EXIT HUP INT TERM
    exec 5<&- 6<&-
    if absent "$root"; then mv -T "$held" "$root" || die; fi
    verify "$root"
    if absent "$main"; then ln -s "$root/S99ztracker" "$main" || die; fi
    if absent "$settings"; then ln -s "$target" "$settings" || die; fi
    links || die
    start || die
    echo "TRACKER_ROLLED_BACK:$phase"
    exit 75
}
trap restore EXIT HUP INT TERM
"$settings" stop >&2
phase=bridge
"$main" stop >&2
phase=locks
ordinary "$run/lifecycle.lock"
ordinary "$run/station-lifecycle.lock"
exec 5<"$run/lifecycle.lock"
exec 6<"$run/station-lifecycle.lock"
flock -nx 5
flock -nx 6
phase=drain
i=0
until idle stopping; do test "$i" -lt 5 || die; sleep 1; i=$((i+1)); done
# SIGTERM can leave an unbound socket inode. Only remove these two
# runtime names under both lifecycle locks, after the owners have exited.
phase=sockets
for f in "$run/panel-reply.sock" "$run/panel-station.sock"; do
    absent "$f" && continue
    unbound_socket "$f" || die
    rm "$f"
done
idle
phase=verify
links
check_system
verify "$root"
test "$(position_digest "$root/position.conf")" = "$config"
absent "$held"
phase=park
rm "$settings"
rm "$main"
mv -T "$root" "$held"
sync
exec 5<&- 6<&-
trap - EXIT HUP INT TERM
idle
check_data "$held"
test "$(position_digest "$held/position.conf")" = "$config"
""" + _RETIRE + r"""
echo TRACKER_UNLOADED
"""

# Keep the archive off the constrained application volume. Rehearse in
# temporary storage, then extract on the target filesystem for atomic moves.
_STAGE = r"""
free_kib() { df -Pk "$1" | awk 'END {print $4}'; }
test "$(free_kib /tmp)" -ge 98304
test "$(awk '/^MemAvailable:/ {print $2}' /proc/meminfo)" -ge 131072
scratch=$(mktemp -d /tmp/ascent-tracker-check.XXXXXX)
stage=
trap 'if [ -n "$stage" ]; then rm -rf "$stage"; fi; rm -rf "$scratch"' EXIT
cat > "$scratch/archive"
test "$(digest "$scratch/archive")" = @ARCHIVE@
@DESTINATION@
mkdir "$stage/tree"
tar xzf "$scratch/archive" -C "$stage/tree"
verify "$stage/tree"
"""

_TEMP_STAGE = _STAGE.replace('@DESTINATION@', 'stage=$scratch/tree-parent; mkdir "$stage"')

# Exact normalized 0.2.3 application. Grid and operator files are already
# present for LOAD. The full application-only LZO UBIFS fixture used 15,996
# KiB. Allow 17 MiB for it and retain the 4 MiB reserve after actual sync.
_FIELDS_TREE = '5518973e9a5b0506724ea47cf1189982fee3be837d85cd8673e2e2097af695f1'
_WF_020_TREE = 'd637861455520a50a3c57bea8e1b6e7c0b6dfe5a4abe9a6712143b1813e01477'


_REHEARSE = _LIVE + _TEMP_STAGE + """
mv -T "$stage/tree" "$stage/verified"
verify "$stage/verified"
available=$(free_kib "$base")
test "$available" -ge 4096 || exit 81
reclaimed=$(cd "$root" && du -sk $files | awk '{n+=$1} END {print n}')
required=$(du -sk "$stage/verified" | awk '{print $1}')
# Use the same verified-package UBIFS reserve as restore. The scratch
# tree lives on tmpfs and its uncompressed allocation is not a UBIFS cost.
if [ "@PACKAGED_REHEARSAL@" = yes ] && compressed_volume "$base"; then
    if [ "@FIELD_SWITCH@" = yes ]; then
        # The WF 0.2.0 removal returned about 16,700 KiB. Cap credit
        # below that measured value, never at uncompressed du. Unknown
        # sources get no speculative credit toward an incoming switch.
        test "$reclaimed" -le @MAX_CREDIT@ || reclaimed=@MAX_CREDIT@
        test "$((available+reclaimed))" -ge 21504 || exit 81
    else
        test "$((available+reclaimed))" -ge 24576 || exit 81
    fi
else
    test "$((available+reclaimed))" -ge 38912 || exit 81
    test "$((available+reclaimed))" -ge "$((required+4096))" || exit 81
fi
healthy
echo TRACKER_REHEARSED
"""

# Read-only classification under the same installation lock as restore.
# A parked tree with any surviving package entries is not a completed unload.
_RESUMABLE = r"""
paused=$init/.acplus-tracker-paused
absent "$paused"
resume=no
if ! absent "$retired"; then
    test -d "$retired"
    test ! -L "$retired"
    for entry in "$retired"/* "$retired"/.[!.]* "$retired"/..?*; do
        absent "$entry" && continue
        case "${entry##*/}" in *[!a-zA-Z0-9_.-]*) die;; esac
        case " $files " in *" ${entry##*/} "*) :;; *) die;; esac
    done
    resume=yes
fi
if ! absent "$root"; then
    absent "$held"
    check_data "$root"
    verify "$root"
    if ! absent "$main"; then test "$(readlink "$main")" = "$root/S99ztracker"; fi
    if ! absent "$settings"; then test "$(readlink "$settings")" = "$target"; fi
    if healthy; then
        links
        test "$resume" = yes
    else
        idle
        resume=yes
    fi
else
    absent "$main"
    absent "$settings"
    check_data "$held"
    idle
    for file in $files; do
        if ! absent "$held/$file"; then resume=yes; fi
    done
fi
"""

_RESTORE = _RESUMABLE + r"""
# Rehearse in RAM. The application volume may have room for just one copy.
# Compare partial trees with the verified archive before deleting anything.
@STAGE@
reference=$stage/tree
subset() (
    set -eu
    cd "$1"
    parts=
    for file in $files; do
        if ! absent "$file"; then parts="$parts $file"; fi
    done
    : > "$scratch/remove"
    : > "$scratch/folders"
    test -n "$parts" || exit 0
    find $parts -name '*[!a-zA-Z0-9_.-]*' -print > "$scratch/bad"
    test ! -s "$scratch/bad"
    find $parts ! -type f ! -type d ! -type l -print > "$scratch/bad"
    test ! -s "$scratch/bad"
    find $parts -type d -print > "$scratch/dirs"
    while read -r dir; do
        case "$dir" in python/*/__pycache__) dir=${dir%/*};; esac
        test -d "$reference/$dir"
        test ! -L "$reference/$dir"
    done < "$scratch/dirs"
    find $parts -type l -print > "$scratch/links"
    while read -r link; do
        test -L "$reference/$link"
        test "$(readlink "$link")" = "$(readlink "$reference/$link")"
    done < "$scratch/links"
    find $parts -type f -print > "$scratch/files"
    : > "$scratch/names"
    while read -r name; do
        case "$name" in
            python/*/__pycache__/*.cpython-311.pyc)
                module=${name##*/}
                source=${name%/__pycache__/*}/${module%.cpython-311.pyc}.py
                test -f "$reference/$source"
                continue;;
        esac
        ordinary "$reference/$name"
        echo "$name" >> "$scratch/names"
    done < "$scratch/files"
    if test -s "$scratch/files"; then
        attrs=$(xargs ls -ldn < "$scratch/files")
        test "$(echo "$attrs" | awk '$2!=1 || $3!=0 {n++} END {print n+0}')" -eq 0
    fi
    if test -s "$scratch/names"; then
        xargs sha256sum < "$scratch/names" > "$scratch/hashes"
        cd "$reference"
        sha256sum -c "$scratch/hashes" >/dev/null
    fi
    cat "$scratch/files" "$scratch/links" > "$scratch/remove"
    sort -r "$scratch/dirs" > "$scratch/folders"
)
if absent "$root"; then
    exec 8<"$held"
    flock -nx 8
    subset "$held"
    idle
fi
if ! absent "$retired"; then
    subset "$retired"
    check_system
    if absent "$root"; then idle; else healthy || idle; fi
    # Remove only the reviewed snapshot. An unexpected arrival must
    # stop rmdir rather than being swept up in a recursive deletion.
    (
        set -eu
        cd "$retired"
        if test -s "$scratch/remove"; then xargs rm < "$scratch/remove"; fi
        if test -s "$scratch/folders"; then xargs rmdir < "$scratch/folders"; fi
    )
    rmdir "$retired"
    sync
fi
if ! absent "$root"; then
    check_data "$root"
    verify "$root"
    if ! healthy; then
        idle
        if absent "$main"; then ln -s "$root/S99ztracker" "$main"; fi
        if absent "$settings"; then ln -s "$target" "$settings"; fi
        links
        start
    fi
    links
    echo TRACKER_RESTORED
    exit 0
fi
absent "$root"
absent "$main"
absent "$settings"
idle
check_data "$held"
config=$(position_digest "$held/position.conf")
available=$(free_kib "$base")
present=0
for file in $files; do
    if ! absent "$held/$file"; then
        size=$(du -sk "$held/$file" | awk '{print $1}')
        present=$((present+size))
    fi
done
# UBIFS accounts for compressed blocks in df but logical blocks in du.
# This exact verified deployment occupied about 20 MiB on the measured
# volume. Keep a 4 MiB reserve and check actual free space after each copy.
floor=38912
if compressed_volume "$base"; then
    floor=24576
    if [ "${field_restore:-no}" = yes ]; then floor=21504; fi
fi
test "$available" -ge 4096
test "$((available+present))" -ge "$floor" || exit 81
stage=$(mktemp -d "$base/.restore-tracker.XXXXXX")
idle
check_system
check_data "$held"
test "$(position_digest "$held/position.conf")" = "$config"
# Interrupted top-level moves may already have left a subset in place.
# Never overwrite it. Verify the complete result before reactivating.
# Publish the settings link first so an interrupted restore retains its
# release selector. It is still checked against the verified reference.
# On the measured package reserve, prove actual cost on the target
# volume before moving any new component into retained storage. The
# existing EXIT trap removes only the private stage on a failed copy.
if [ "$floor" = 21504 ]; then
    for file in $files; do
        absent "$held/$file" || continue
        cp -a "$reference/$file" "$stage/$file" || exit 81
        sync
        test "$(free_kib "$base")" -ge 4096 || exit 81
    done
    if [ "$present" = 0 ]; then verify "$stage"; fi
    idle
    check_data "$held"
    test "$(position_digest "$held/position.conf")" = "$config"
fi
for file in station-settings $files; do
    if absent "$held/$file"; then
        if [ "$floor" != 21504 ]; then
            cp -a "$reference/$file" "$stage/$file"
            sync
            test "$(free_kib "$base")" -ge 4096
        fi
        mv -T "$stage/$file" "$held/$file"
    fi
done
verify "$held"
idle
absent "$root"
mv -T "$held" "$root"
ln -s "$root/S99ztracker" "$main"
ln -s "$target" "$settings"
sync
links
if ! start; then
    "$settings" stop >&2
    "$main" stop >&2
    idle
    links
    rm "$settings"
    rm "$main"
    mv -T "$root" "$held"
    sync
    die
fi
check_data "$root"
test "$(position_digest "$root/position.conf")" = "$config"
echo TRACKER_RESTORED
"""


def _verifier(inventory=None):
    if inventory is None:
        tree, dirs, count, destinations = _TREE, _DIRECTORIES, 701, _LINKS
    else:
        _require(type(inventory) is StationInventory)
        tree, dirs, count = inventory.tree, inventory.directories, inventory.count
        destinations = inventory.links()
    links = '\n    '.join(f'test "$(readlink {name})" = {dest}' for name, dest in destinations.items())
    return (_VERIFY.replace('@TREE@', tree).replace('@LINKS@', links)
            .replace('@ROOTS@', _ROOTS).replace('@DIRECTORIES@', dirs)
            .replace('@FILE_COUNT@', str(count)))


OPTIONAL_STATION = StationInventory(
    'cbd5cc0f1385d28e31595434176bcc1c43dc70a92e89e4958516ffaab082c4f8',
    '5bab02c00791007f83536b7d0458802af799ac69b2da866449055000d58e4355',
    '5477ee788cdb08f3c81df40d17d9a1e9d1ef954483acb9b47ed17fa1592894ba', 658, optional_panel=True)


def _verification_script(inventory=None, *, selecting=False, blank_mode="closed"):
    # Even the last interrupted removal can contain only an empty folder.
    # Distinct destinations identify which archive can verify its survivors.
    legacy, packaged = '.tracker-retired', '.tracker-package-retired'
    if selecting:
        blank_mode = "observe"
    _require(blank_mode in ("observe", "closed", "seed"))
    _require(inventory is not None or blank_mode == "closed")
    return (_COMMON.replace("@BLANK_MODE@", blank_mode).replace('@GRID@', _GRID).replace('@ROOTS@', _ROOTS).replace('@VERIFIER@', _verifier(inventory))
            .replace('@OPTIONAL_PANEL@', 'yes' if inventory and inventory.optional_panel else 'no')
            .replace('@RETIREMENT@', packaged if inventory is not None else legacy)
            # A read-only selector must let legacy retirement recovery run.
            # All other probes and writes still fail on a conflicting tree.
            .replace('@ON_CONFLICT@', ' || { echo NONE; exit 0; }' if selecting else '')
            .replace('@OTHER_RETIREMENT@', legacy if inventory is not None else packaged)
            .replace('@NEW_STATION@', 'yes' if inventory is not None else 'no'))


# First installation only. Create the shared lock on a verified empty station.
# Stage the grid separately so resume and subsequent restore take the same path.
_GRID = 'c02a6eb70a7a78efebe5adf3ade626eb75390e170bb8b3f36136a2c28f5326a0'
_SEED = r"""
panel_mode=restore
for entry in "$root" "$held" "$retired" "$main" "$settings" "$init/.acplus-tracker-paused"; do
    absent "$entry"
done
idle
seed_space "$base"
seed=$(mktemp -d "$base/.tracker-seed.XXXXXX")
trap 'rm -rf "$seed"' EXIT
mkdir "$seed/data"
cat > "$seed/data/egm96_15.gtx"
sync
test "$(df -Pk "$base" | awk 'END {print $4}')" -ge 24576
check_data "$seed"
idle
check_system
absent "$held"
absent "$root"
mv -T "$seed" "$held"
trap - EXIT
sync
check_data "$held"
echo TRACKER_SEEDED
"""


def _seed_command(boot_id, inventory, grid):
    _require(boot_id and type(inventory) is StationInventory)
    _require(isinstance(grid, bytes) and sha256(grid).hexdigest() == _GRID)
    return netrunner_boot_guard(boot_id) + _verification_script(inventory, blank_mode="seed") + _SEED


def _command(boot_id, operation, payload=None, *, inventory=None, incoming=None, paused=False):
    """Only a rehearsal can verify a different candidate while the original is live."""
    _require(incoming is None or operation == 'rehearse')
    _require(boot_id and operation in ('backup', 'unload', 'restore', 'rehearse'))
    base = _verification_script(inventory)
    if paused:
        _require(operation in ('rehearse', 'unload'))
        base += _PAUSED
    if operation in ('restore', 'rehearse'):
        _require(payload and _bundle(payload, inventory=incoming or inventory) == payload)
        script = _RESTORE.replace('@STAGE@', _TEMP_STAGE) if operation == 'restore' else _REHEARSE
        if incoming is not None:
            # The running tree and both services must first match their old
            # inventory. Only the two scratch trees use the candidate inventory.
            script = _LIVE + _verifier(incoming) + script.removeprefix(_LIVE)
        script = script.replace('@PACKAGED_REHEARSAL@', 'yes' if inventory is not None else 'no')
        fields = incoming is not None and incoming.tree == _FIELDS_TREE
        credit = 15872 if inventory is not None and inventory.tree == _WF_020_TREE else 0
        script = script.replace('@FIELD_SWITCH@', 'yes' if fields else 'no').replace('@MAX_CREDIT@', str(credit))
        action = script.replace('@ARCHIVE@', sha256(payload).hexdigest())
    else:
        _require(payload is None)
        action = _LIVE + (_CAPTURE if operation == 'backup' else _DETACH)
    if operation == 'restore':
        base += '\npanel_mode=restore\n'
        if inventory is not None and inventory.tree == _FIELDS_TREE:
            base += 'field_restore=yes\n'
    return netrunner_boot_guard(boot_id) + base + action


def _rollback_parked(boot_id, candidate, legacy, destination=None):
    """Recover a verified stopped candidate without ever starting it again.

    Rehearse the retained legacy archive in RAM under the shared lock first.
    No other tree, partial or otherwise, is eligible for retirement here.
    """
    _require(boot_id and type(candidate) is StationInventory and _bundle(legacy, inventory=destination) == legacy)
    check = r"""
panel_mode=restore
absent "$root"
absent "$retired"
absent "$main"
absent "$settings"
absent "$init/.acplus-tracker-paused"
idle
check_data "$held"
exec 8<"$held"
flock -nx 8
config=$(position_digest "$held/position.conf")
"""
    stage = _TEMP_STAGE.replace('@ARCHIVE@', sha256(legacy).hexdigest())
    retirement = '.tracker-retired' if destination is None else '.tracker-package-retired'
    return (netrunner_boot_guard(boot_id) + _verification_script(destination) + check + stage
            + _verifier(candidate) + 'retired=$base/.tracker-package-retired\n'
            + _RETIRE + f'retired=$base/{retirement}\n' + _verifier(destination)
            + _RESTORE.replace('@STAGE@', ''))


def _restore_stream(command, archive):
    """Keep the SSH request small and verify the script before reading the archive."""
    script = command.encode('ascii')
    _require(0 < len(script) <= 32768 and b'\0' not in script)
    # Read the exact byte count, even with fragmented SSH input. The sentinel
    # keeps command substitution from stripping the script's trailing newline.
    launcher = ('set -eu\n'
                f'job=$(dd bs=1 count={len(script)} 2>/dev/null; printf .)\n'
                'job=${job%.}\n'
                'actual=$(printf %s "$job" | sha256sum)\n'
                f'test "${{actual%% *}}" = {sha256(script).hexdigest()} || exit 79\n'
                'exec sh -c "$job"')
    return launcher, script + archive


def station_profile(name, hardware, firmware, serial):
    """Require the reported Max model, matching board and tagged release."""
    if not isinstance(serial, str) or not serial.strip() or not isinstance(name, str):
        return None
    model = {'ascent_vrx_max_wf': 'Ascent_VRX_max_WF',
             'ascent_vrx_max_hf': 'Ascent_VRX_max_HF'}.get(name.lower())
    if not model or firmware not in ('Ascent_VRX_Max_19_2_14', 'Ascent_VRX_Max_19_2_17'):
        return None
    plan = widget_dependency_plan(model, hardware, firmware)
    return plan['definition_id'] if plan else None


# Retirement permits a free UART. A stock display handback additionally
# requires one verified GlassesUI descriptor. Poll only the observation,
# never the unload. Keep the removal receipt even when the display is late.
_STOCK_AFTER_UNLOAD = r"""
stock_returned() (
    independent_panel && return 0
    attempt=0
    while absent "$port"; do
        uart_released || return 1
        if test "$seen" = yes; then absent "$port"; return $?; fi
        test "$attempt" -lt 3 || return 1
        sleep 1
        attempt=$((attempt+1))
    done
    return 1
)
stock_returned || echo PANEL_UNCONFIRMED
"""

# Only a standalone UNLOAD may wake an already authorized status session.
# Never leave a queued request or start a new process on the receiver.
_PANEL_AFTER_UNLOAD = r"""
request=/tmp/ascent-panel/after-unload
resume_panel() (
    ordinary "$request" && test "$(readlink -f "$request")" = "$request" || return 1
    test "$(wc -c < "$request")" -le 96 || return 1
    exec 4<"$request"
    token=/proc/self/fd/4
    test "$request" -ef "$token" || return 1
    line=$(cat "$token") || return 1
    owner=${line##*:}
    case "$owner" in ''|0*|*[!0-9]*) return 1;; esac
    test "$line" = "panel-wait-v1:@BOOT@:$owner" || return 1
    owns=no
    for fd in /proc/"$owner"/fd/*; do
        if test "$fd" -ef "$token"; then owns=yes; break; fi
    done
    test "$owns" = yes && test "$request" -ef "$token" || return 1
    flock -nx 4 || return 1
    attempt=0
    until absent "$request" && test "$(tail -n 1 "$token")" = panel-active; do
        test "$attempt" -lt 12 || return 1
        sleep 1
        attempt=$((attempt+1))
    done
    test "$(cat "$token")" = "$(printf '%s\npanel-active' "$line")" || return 1
    ordinary "$port" && grep -Eq "^panel-status-v1:$owner:[1-9][0-9]*$" "$port" || return 1
    panel_mode=observe
    panel_handoff
)
if ! absent "$request"; then
    # The provider takes the shared installation lock during acquisition.
    # All retirement and retained-data checks have already completed.
    exec 9<&-
    resume_panel || echo PANEL_UNCONFIRMED
else
""" + _STOCK_AFTER_UNLOAD + r"""
fi
"""


def _after_unload(service, operation, action, boot_id):
    if operation != 'unload' or action != 'unload':
        return ''
    preference = getattr(service, 'panel_status_enabled', None)
    if not callable(preference) or preference() is not True:
        return _STOCK_AFTER_UNLOAD
    _require(bool(boot_id))
    netrunner_boot_guard(boot_id)
    return _PANEL_AFTER_UNLOAD.replace('@BOOT@', boot_id)


def run(service, reviewed_target, boot_id, operation, path, *, before_unload=None, station=None, previous=None):
    """Private local recovery only. Use a private existing directory for backup/unload.

    Restore takes the content-addressed file returned by backup/unload.
    No secrets, location, receiver identity or boot ID are written to the archive.
    """
    service._require()
    target = service._selector.capture()
    _require(reviewed_target == (target.binding, service._widget_target_document(target)))
    profile = station_profile(target.device_name, target.hardware, target.firmware, target.serial_number)
    _require(profile is not None)
    legacy = profile == 'vrx.max.wf' and target.firmware == 'Ascent_VRX_Max_19_2_17'
    if not legacy:
        # update and rollback transfer the legacy WF archive. Signed-to-signed
        # upgrades and rollback use switch and replace_parked instead.
        _require(station is not None and operation not in ('update', 'rollback'))
    for package in (station, previous):
        if package is not None:
            _require(package.profile == profile and (legacy or package.profiles == DUAL_PROFILES))
    if station is None:
        _require(operation in ('backup', 'unload', 'restore'))
    else:
        _require(operation in ('seed', 'restore', 'unload', 'update', 'rollback', 'switch', 'switch_paused', 'replace_parked'))
        _require((previous is not None) == (operation in ('switch', 'switch_paused', 'replace_parked')))
        if operation == 'switch_paused':
            _require(legacy and previous.version == '0.2.0' and station.version == '0.2.3')
        _require(type(station.inventory) is StationInventory)
        _require(before_unload is not None)
    transport = service._transport
    with service.enrolled(target, key_type=None) as enrollment:
        def check():
            enrollment.check()
            _require(service._selector.capture().binding == target.binding)

        def transfer(action, data=None, *, inventory=None, incoming=None):
            if action == 'seed':
                command = _seed_command(boot_id, station.inventory, data)
            elif action == 'rollback':
                command = (_rollback_parked(boot_id, station.inventory, data) if previous is None else
                           _rollback_parked(boot_id, previous.inventory, data, station.inventory))
            elif operation == 'switch_paused' and action in ('rehearse', 'unload'):
                command = _command(boot_id, action, data, inventory=inventory, incoming=incoming, paused=True)
            elif inventory is not None or incoming is not None:
                command = _command(boot_id, action, data, inventory=inventory, incoming=incoming)
            else:
                command = _command(boot_id, action, data)
            resume = _after_unload(service, operation, action, boot_id)
            command += resume
            # The exit status can be lost during SSH teardown. Only a complete
            # per-call receipt after the entire job (including panel handoff
            # and EXIT traps) can substitute for that status. Never replay.
            receipt = b''
            if action in ('rehearse', 'unload'):
                token = 'AC_TRACKER_DONE_' + secrets.token_hex(16)
                receipt = (token + '\n').encode('ascii')
                command = f'set -e\n(\n{command}\n)\necho {token}\n'
            # A Max can drop a long inline request before executing it. Frame
            # backup and unload too, including the single-use unload receipt.
            command, data = _restore_stream(command, b'' if data is None else data)
            check()
            # Dedicated binary transfer with an explicit size cap. Keep ordinary
            # command output and reviewed widget stdin limits unchanged.
            with transport._authenticated_args(
                    target, enrollment.host_public_key, enrollment.credential, check,
                    stdin=data is not None, channel_timeout=70) as (args, env), TemporaryFile() as source:
                if data:
                    source.write(data)
                    source.seek(0)
                try:
                    code, output = _capture_keyscan([*args, command], env, source=source, timeout=65,
                                                    limit=_MAX if action == 'backup' else 1024)
                except (AccessDenied, OSError, TimeoutExpired) as error:
                    if isinstance(error, AccessDenied) and str(error) not in (
                            'SSH_OBSERVATION_TIMEOUT', 'SSH_OBSERVATION_TOO_LARGE',
                            'WIDGET_PROGRAM_RESPONSE_UNVERIFIED'):
                        raise
                    check()
                    if action == 'backup':
                        raise
                    # A timeout cannot prove delivery, even if a child
                    # process later reports a partial response.
                    code, output = 255, b''
            check()
            if action == 'backup':
                _require(code == 0)
                return output
            marker = b'TRACKER_UNLOADED\n' if action == 'unload' else b'TRACKER_RESTORED\n'
            if action == 'seed':
                marker = b'TRACKER_SEEDED\n'
            if action == 'rehearse':
                marker = b'TRACKER_REHEARSED\n'
            if receipt and output.endswith(receipt) and code in (0, 255):
                output = output[:-len(receipt)]
                code = 0
            elif receipt and code == 0:
                code = 255
            if action == 'restore' and code == 81:
                raise AccessDenied('TRACKER_RESTORE_SPACE')
            if action == 'rehearse' and (code != 0 or output != marker):
                if code == 81:
                    raise AccessDenied('TRACKER_RESTORE_SPACE')
                raise AccessDenied('TRACKER_REHEARSAL_UNCONFIRMED')
            if action == 'unload' and code == 75:
                reason = re.fullmatch(
                    rb'TRACKER_ROLLED_BACK:(settings|bridge|locks|drain|sockets|verify|park)\n', output)
                if reason:
                    raise AccessDenied('TRACKER_ROLLED_BACK_' + reason[1].decode('ascii').upper())
            if resume and code == 0 and output == marker + b'PANEL_UNCONFIRMED\n':
                raise AccessDenied('TRACKER_UNLOADED_PANEL_UNCONFIRMED')
            if code != 0 or output != marker:
                if action == 'unload':
                    raise AccessDenied('TRACKER_UNLOAD_UNCONFIRMED')
                raise AccessDenied('TRACKER_INSTALL_UNCONFIRMED')

        if station is not None:
            # Every transfer is single-shot. A lost reply terminates the
            # operation and the caller must obtain a new inventory.
            inventory = station.inventory
            data = station.application
            check()
            _require(_bundle(data, inventory=inventory) == data)
            if previous is not None:
                old = previous.inventory
                _require(old != inventory and _bundle(previous.application, inventory=old) == previous.application)
                if operation == 'replace_parked':
                    before_unload(None)
                    transfer('rollback', data)
                    return
                transfer('rehearse', previous.application, inventory=old)
                transfer('rehearse', data, inventory=old, incoming=inventory)
                before_unload(None)
                transfer('unload', inventory=old)
            elif operation == 'update':
                receipt = _persist(path, _bundle(transfer('backup')))
                transfer('rehearse', _load(receipt))
                transfer('rehearse', data, incoming=inventory)
                before_unload(receipt)
                transfer('unload')
            elif operation == 'unload':
                transfer('rehearse', data, inventory=inventory)
                before_unload(None)
                transfer('unload', inventory=inventory)
                return
            elif operation == 'rollback':
                legacy = _load(Path(path))
                before_unload(path)
                transfer('rollback', legacy)
                return
            else:
                before_unload(None)
                if operation == 'seed':
                    transfer('seed', station.grid)
            transfer('restore', data, inventory=inventory)
            return

        if operation == 'restore':
            transfer('restore', _load(Path(path)))
            return
        receipt = _persist(path, _bundle(transfer('backup')))
        if operation == 'unload':
            transfer('rehearse', _load(receipt))
            if before_unload is not None:
                before_unload(receipt)
            transfer('unload')
        return receipt
