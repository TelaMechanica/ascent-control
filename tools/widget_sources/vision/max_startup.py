"""Compile an offline startup decision from the reviewed Max shell sources.

Stop before the owner's display attachment code. The caller owns the current
boot identity and lifetime of the service. This check performs one read-only
status request. No shell or action comes from a widget.
"""
from hashlib import sha256
import os
import re
import subprocess

from ascent_core import mapster_lifecycle, vision_service

from .build import header
from .max_display import REVISION

START = 'd1871b331cfe562385e6c374b132885fddc12204ba17a37a0b4033b7dd72ed65'
HOOK = '8ce5712663ea3f239bbe6345eaef967f237e6a66434f34affcfaf7e7ad4f2a49'
FIRST = 'SHIM=$BIN/libascent_frame_overlay.so\n'
LAST = '# Wait for the stock GlassesUI'
PROLOGUE = r'''#!/bin/sh
# Run inside the isolated fixture root. Nothing here attaches a display.
set -eu
base=$(pwd -P)
base=${base%/}
ROOT=$base/opt/ascent
STATE=$base/usrdata/ascent/widget_state
BIN=$ROOT/bin
log() { :; }
pinned() {
    [ -f "$1" ] && [ "$(readlink -f "$1")" = "$1" ] || return 1
    sum=$(sha256sum "$1") || return 1
    [ "$2" = "${sum%% *}" ]
}
visual_ready() (
    [ "$#" = 3 ] || exit 1
    case "$1" in vrx.max.wf|vrx.max.hf) ;; *) exit 1 ;; esac
    case "$2" in Ascent_VRX_Max_19_2_14|Ascent_VRX_Max_19_2_17) ;; *) exit 1 ;; esac
    boot=$base/proc/sys/kernel/random/boot_id
    expected=$3
    profile=$1
    [ "$(cat "$boot" 2>/dev/null)" = "$expected" ] || exit 1
    [ "${#expected}" = 36 ] && printf '%s\n' "$expected" |
        grep -Eq '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$' || exit 1
    tool=$base@HOST@
    pinned "$tool" @SERVICE@ && [ -x "$tool" ] || exit 1
    pinned "$SHIM" @DISPLAY@ || exit 1
    # An absent worker needs a renderer before the first explicit Load.
    # A stale socket, hung service or other profile cannot authorize it.
    # Preserve the trailing newline so an extra blank line is rejected.
    reply=$(timeout -s KILL 2 "$tool" @WIDGET@ "$profile" status - - - </dev/null 2>/dev/null &&
            printf '.') || exit 1
    set -f
    set -- $reply
    [ "$#" = 11 ] || [ "$#" = 15 ] || exit 1
    suffix=
    case "$5" in
        @SWITCHES@
        *) [ "$#" = 11 ] || exit 1 ;;
    esac
    if [ "$#" = 15 ]; then
        case "${12}" in ''|*[!0-9]*|0?*) exit 1 ;; esac
        [ "${#12}" -le 10 ] && [ "${12}" -le 2147483647 ] || exit 1
        [ "${13}" = 0 ] || [ "${12}" != 0 ] || exit 1
        suffix=" aux-v1 ${12} ${13} 0"
    fi
    [ "$reply" = "vision-v1 @WIDGET@ $profile $4 $5 $6 missing - 0 0$suffix
." ] || exit 1
    # Never request another attachment while the display is already live.
    case "$4 $5 $6" in
        "absent - -") ;;
        "runtime_unavailable "*)
            case "$5" in @APPROVED@) ;; *) exit 1 ;; esac
            [ "$6" = - ] || exit 1 ;;
        "interrupted "*)
            case "$5" in -|@APPROVED@) ;; *) exit 1 ;; esac
            case "$6" in @APPROVED@) ;; *) exit 1 ;; esac ;;
        *) exit 1 ;;
    esac
    [ "$(cat "$boot" 2>/dev/null)" = "$expected" ]
)
'''
READY = '''if visual_ready "$@"; then
    echo DISPLAY_VISION
    exit 0
fi
'''


def inputs(repository):
    def blob(name, digest):
        raw = subprocess.check_output(
            ['git', '--no-replace-objects', '-C', str(repository), 'cat-file', 'blob',
             REVISION + ':receiver/' + name], env=dict(os.environ, GIT_NO_LAZY_FETCH='1'))
        if sha256(raw).hexdigest() != digest or mapster_lifecycle._FILES['payload/' + name] != digest:
            raise ValueError('Unreviewed Max startup input')
        return raw
    blob('S99zascent', HOOK)
    return blob('ascent-start.sh', START)


def guard(releases, service_hash, display_hash):
    header(releases)
    if not all(re.fullmatch('[a-f0-9]{64}', pin) for pin in (service_hash, display_hash)):
        raise ValueError('Unreviewed Max startup pin')
    switches = []
    for item in releases:
        if item.aux_mask():
            channels = '|'.join(map(str, (0, *item.aux_channels)))
            switches.append(f'{item.worker_sha256}) [ "$#" = 15 ] || exit 1\n'
                            f'            case "${{13}}" in {channels}) ;; *) exit 1 ;; esac ;;')
    return (PROLOGUE.replace('@HOST@', vision_service.HOST)
            .replace('@SWITCHES@', '\n        '.join(switches))
            .replace('@SERVICE@', service_hash).replace('@DISPLAY@', display_hash)
            .replace('@WIDGET@', releases[0].widget)
            .replace('@APPROVED@', '|'.join(sorted(r.worker_sha256 for r in releases))))


def decision(launcher, releases, service_hash, display_hash):
    if sha256(launcher).hexdigest() != START:
        raise ValueError('Unreviewed Max startup input')
    text = launcher.decode('utf-8')
    if text.count(FIRST) != 1 or text.count(LAST) != 1:
        raise ValueError('Unexpected Max decision layout')
    # Both original exits and all four original ways to request a map survive.
    gate = text[text.index(FIRST):text.index(LAST)]
    gate = gate.replace('SD_DATASET=/usrdata/', 'SD_DATASET=$base/usrdata/')
    gate = gate.replace(FIRST, FIRST + READY)
    setup = guard(releases, service_hash, display_hash)
    return (setup + gate + 'echo DISPLAY_MAP\n').encode('utf-8')


def build(repository, destination, releases, service_hash, display_hash):
    content = decision(inputs(repository), releases, service_hash, display_hash)
    (destination/'boot-check.sh').write_bytes(content)
    return dict(schema='ascent.vision.boot-check.v1', source=REVISION, hook=HOOK, launcher=START,
                service=service_hash, display=display_hash, sha256=sha256(content).hexdigest())
