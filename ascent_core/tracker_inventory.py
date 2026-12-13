"""Identify the unversioned Tracker runtime without assuming package ownership."""
import re

# Observed receiver files, independent of the desktop archive and panel artwork.
LEGACY = {
    'S99ztracker': 'cc203d6197b61b40046f6b2b686b831ccb641ed47d9a401a5c409f02213d5e4c',
    'host/bridge.py': 'a78fe01f793108cb4d9c365e548308bcb7916d46aa186c605417b269c3114b13',
    'host/cot_xml.py': '3341623f5e4a9e86f88e1caeafa335a3c25f1240e49f17905f14cf4c432b3b62',
    'host/receiver_ingress.py': '46df301caff0f58a2fc54c54f1f7e73d86b2d356ca95a16b5eeaf57f85c41855',
    'host/tak_identity.py': 'f6f4aa30d2b1404d346e647f8be000598483bef4b5d2590ef9adaabe0619b841',
    'host/widget_status.py': '1a7afdc43e283d680da932b7db10483fb996b6244235309566e198f103f16a97',
    'tracker-ingress': 'fc18f8f5958379d7f3bd3641b4fa101afa068d80d7040088749775325e6a3d13',
    'uart-session': '9b40f8391ed202bb22c82a0444b6c830e40f71bc754b3d9cdfc68a2b4fe32f32',
}

READ_STATUS = r"""(
set -eu
root=/usrdata/ascent/widgets/tracker
hook=/etc/init.d/S99ztracker
pidfile=/tmp/ascent-tracker/bridge.pid
test -x /etc/init.d && test -x /usrdata
if [ ! -e "$root" ]; then
    for item in "$root" "$hook" /etc/init.d/.acplus-tracker-paused "$pidfile"; do
        test ! -e "$item" && test ! -L "$item" || exit 1
    done
    for dir in /usrdata/ascent /usrdata/ascent/widgets; do
        test ! -L "$dir" || exit 1
        if [ -e "$dir" ]; then test -d "$dir" && test -x "$dir" || exit 1; fi
    done
    echo absent
    exit 0
fi
test "$(readlink -f "$root")" = "$root" || exit 1
cd "$root"
startup=off
if [ -L "$hook" ]; then
    test "$(readlink -f "$hook")" = "$root/S99ztracker" || exit 1
    startup=on
else
    test ! -e "$hook" || exit 1
fi
for file in python/bin/python3.11 S99ztracker uart-session tracker-ingress; do
    test -x "$file" && test -f "$file" || exit 1
done
for file in @FILES@; do
    test -f "$file" && test "$(readlink -f "$file")" = "$root/$file" || exit 1
done
sha256sum @FILES@ || exit 1
runtime=unavailable
if [ -f "$pidfile" ] && [ ! -L "$pidfile" ]; then
    pid=$(head -c 16 "$pidfile")
    case "$pid" in ''|*[!0-9]*) exit 1;; esac
    if [ "$(readlink /proc/$pid/exe)" = "$root/python/bin/python3.11" ] &&
        tr '\000' '\n' <"/proc/$pid/cmdline" | grep -Fxq "$root/host/receiver_ingress.py"; then
        for exe in /proc/[0-9]*/exe; do
            if [ "$(readlink "$exe")" = "$root/tracker-ingress" ]; then runtime=running; break; fi
        done
    fi
fi
echo "$startup $runtime"
)""".replace('@FILES@', ' '.join(LEGACY))


def classify(reply):
    text = reply.get('stdout')
    unknown = {'state': 'unknown'}
    if reply.get('rc') != 0 or not isinstance(text, str) or len(text) > 2048:
        return unknown
    if text == 'absent\n':
        return {'state': 'absent'}
    lines = text.splitlines()
    if len(lines) != len(LEGACY) + 1:
        return unknown
    for line, (path, digest) in zip(lines, LEGACY.items()):
        if line.split() != [digest, path]:
            return unknown
    match = re.fullmatch('(on|off) (running|unavailable)', lines[-1])
    if not match:
        return unknown
    return {'state': 'running' if match[2] == 'running' else 'runtime_unavailable',
            'startup': match[1] == 'on', 'legacy': True}
