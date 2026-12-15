"""Read-only MAX Mapster release evidence shared by the manager and sidebar."""
from .receiver_profiles import resolve_receiver_profile

# Ordered as engine, launcher, startup hook, runtime bridge and overlay.
_SHARED = (
    '8ce5712663ea3f239bbe6345eaef967f237e6a66434f34affcfaf7e7ad4f2a49',
    '489d3c5785cc15b7db75e9f3bea196b2e3ed043e73cd1c34840d27486a126e3d',
    'b9a0ee64bd7213f94b9f366a2754a0c184fee8e1704d4930fa7e931931306128',
)
RELEASES = {
    '1.2.2': (
        '1c3feb0d3549928e8f5e47b29665b09fc136354da9081cb245d4c7798081ac4d',
        'ebf36e97c09b1ac0ef8aff57b25b4adea03b33b2a5baec81686da87cfe89535c',
        *_SHARED,
    ),
    '1.2.3': (
        '76a5fec073f3c29433221e1209ada71008f2149fc49075f3d2c7c9f3a629732e',
        'd1871b331cfe562385e6c374b132885fddc12204ba17a37a0b4033b7dd72ed65',
        *_SHARED,
    ),
}


def supported_versions(receiver):
    model, firmware = receiver.get('device_name'), receiver.get('firmware')
    profile = resolve_receiver_profile(model, firmware)
    if profile.get('family') != 'max' or profile.get('status') != 'matched':
        return ()
    if (profile.get('definition_id') in ('vrx.max.wf', 'vrx.max.hf')
            and firmware in ('Ascent_VRX_Max_19_2_17', '19.2.17', 'Ascent_VRX_Max_19_2_14', '19.2.14')):
        return ('1.2.2', '1.2.3')
    return ('1.2.2',)


# Linux truncates /proc/uptime to centiseconds. A millisecond publication
# within the current tick can appear up to 9 ms ahead. Compare ticks for
# future dates and keep the original millisecond limit for stale data.
STATUS_CLOCK = r"""
     split($0,t," ")
     tick=int(t[1]*100+0.5)
     fresh_clock=(t[1] ~ /^[0-9]+[.][0-9][0-9]$/ && length(stamp) &&
                  int(stamp/10)<=tick && tick*10-stamp<=3000)
"""


# No paths or shell expressions come from a widget. Check the manifest shape
# before asking sha256sum to read it. A running process may predate the files.
READ_STATUS = r"""(
set -eu
cd /opt/ascent
test ! -e .mapster-unload-lock && test ! -L .mapster-unload-lock || exit 1
test "$(pwd -P)" = /opt/ascent && test ! -L bin || exit 1
for f in bin/ascent_map_engine ascent-start.sh /etc/init.d/S99zascent bin/ascent_runtime_bridge bin/libascent_frame_overlay.so; do
    test -f "$f" && test ! -L "$f" || exit 1
    sha256sum "$f" | cut -d' ' -f1
done
test -f ascent.manifest && test ! -L ascent.manifest || exit 1
awk 'NF!=2 || length($1)!=64 || $1 !~ /^[0-9a-f]+$/ ||
     $2 !~ /^(bin\/(ascent_map_engine|ascent_runtime_bridge|libascent_frame_overlay\.so)|ascent-start\.sh)$/ ||
     seen[$2]++ {exit 1} END {if (NR!=4) exit 1}' ascent.manifest
sha256sum -c -s ascent.manifest
p=$(pidof ascent_map_engine 2>/dev/null || :)
case "$p" in ''|*[!0-9]*) echo stopped;; *) sha256sum "/proc/$p/exe" | cut -d' ' -f1;; esac
status=/tmp/ascent_map_status
if test -f "$status" && test ! -L "$status"; then
    awk -F= 'FILENAME==ARGV[1] {
        if ($1=="published_ms" && $2 ~ /^[0-9]+$/) stamp=$2
        if ($1=="map_file_missing" && $2 ~ /^[01]$/) missing=$2
        next
    }
    {""" + STATUS_CLOCK + r"""
     if (fresh_clock && length(missing)) print missing
     else print "unknown"}' "$status" /proc/uptime
else echo unknown; fi
test ! -L .mapster-release-v1 || exit 1
if test -e .mapster-release-v1; then
    test -f .mapster-release-v1 || exit 1
    sha256sum .mapster-release-v1 | cut -d' ' -f1
fi
test ! -e .mapster-unload-lock && test ! -L .mapster-unload-lock || exit 1
)"""


def classify(receiver, reply):
    output = reply.get('stdout')
    lines = output.splitlines() if isinstance(output, str) and len(output) <= 512 else []
    if reply.get('rc') == 0 and len(lines) in (7, 8) and lines[6] in ('0', '1', 'unknown'):
        for version in supported_versions(receiver):
            if tuple(lines[:5]) == RELEASES[version]:
                if len(lines) == 8:
                    from .mapster_lifecycle import VERSION, receipt_version
                    verified = receipt_version(lines[7])
                    if version != VERSION or not verified:
                        return dict(ok=False, error='MAPSTER_OWNERSHIP_UNVERIFIED')
                    version = verified
                running = lines[5] == lines[0] and lines[6] != 'unknown'
                return dict(ok=True, installed_version=version, files_present=True,
                            runtime_verified=running, unload_available=False,
                            map_file_missing=(lines[6] == '1') if running else None)
    return dict(ok=False, error='MAPSTER_OWNERSHIP_UNVERIFIED')
