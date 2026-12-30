"""Read-only detection of the shared MAX Mapster and Picker layout.

The old installer's manifest is local evidence, never a release credential.
Export only fixed categories. No raw command output or target identifiers.
"""
import re


# Also run this check on the receiver before taking a Picker write lease.
# A dormant legacy overlay still conflicts with a new independent install.
CHECK_LAYOUT = r"""
legacy_clear() {
    for d in /opt/ascent /opt/ascent/bin; do
        test ! -L "$d" && { test ! -e "$d" || test -d "$d"; } || return 1
    done
    f=/opt/ascent/bin/ascent_picker_overlay
    test ! -e "$f" && test ! -L "$f" || return 1
    f=/opt/ascent/ascent.manifest
    test ! -L "$f" || return 1
    if test -e "$f"; then
        test -f "$f" && test "$(wc -c < "$f")" -le 4096 || return 1
        awk 'index($0,"ascent_picker_overlay") {exit 1}' "$f" || return 1
    fi
}
"""
WRITE_GUARD = '(' + CHECK_LAYOUT + 'legacy_clear\n) || exit 6\n'

# Use only fixed filenames. Do not run an installed program or use user-supplied
# manifest paths as arguments. The receiver lacks GNU stat.
INSPECT = r"""(
set -eu
export LC_ALL=C
""" + CHECK_LAYOUT + r"""
if legacy_clear; then echo CLEAR; exit 0; fi
root=/opt/ascent
regular() {
    test -f "$1" && test ! -L "$1" && test "$(readlink -f "$1")" = "$1" &&
        test "$(wc -c < "$1")" -le "$2"
}
manifest_ok() {
    file=$root/ascent.manifest
    regular "$file" 4096 || return 1
    awk 'NF!=2 || length($1)!=64 || $1 !~ /^[0-9a-f]+$/ ||
        $2 !~ /^(bin\/(ascent_map_engine|ascent_runtime_bridge|ascent_picker_overlay|libascent_frame_overlay\.so)|ascent-start\.sh)$/ ||
        seen[$2]++ {exit 1} END {if (NR!=5) exit 1}' "$file" || return 1
    for name in ascent-start.sh bin/ascent_map_engine bin/ascent_runtime_bridge bin/ascent_picker_overlay bin/libascent_frame_overlay.so; do
        regular "$root/$name" 2097152 || return 1
        case "$name" in *.so) ;; *) test -x "$root/$name" || return 1;; esac
        sum=$(sha256sum "$root/$name") || return 1
        awk -v name="$name" -v sum="${sum%% *}" '$2==name && $1==sum {ok=1} END {exit !ok}' "$file" || return 1
    done
}
process() {
    ids=$(pidof "$1") || { test "$?" = 1 || exit 2; echo absent; return; }
    case "$ids" in
        *" "*) echo multiple;;
        ''|*[!0-9]*) exit 2;;
        *) path=$(readlink "/proc/$ids/exe") || exit 2
           if test "$path" = "$root/bin/$1"; then echo legacy_path; else echo other; fi;;
    esac
}
manifest=0; startup=0; mirror=0; independent=0; receipt=0
if manifest_ok; then manifest=1; fi
hook=/etc/init.d/S99zascent
if regular "$hook" 65536 && test -x "$hook" && grep -Fq 'ascent-start.sh' "$hook"; then startup=1; fi
copy=/usrdata/ascent/runtime/ascent_runtime_bridge
if regular "$copy" 2097152 && regular "$root/bin/ascent_runtime_bridge" 2097152 &&
    cmp -s "$copy" "$root/bin/ascent_runtime_bridge"; then mirror=1; fi
for item in /usrdata/ascent/widgets/picker /etc/init.d/S99zascentpicker /usrdata/ascent/native-widgets-v1/native-start.sh; do
    if test -e "$item" || test -L "$item"; then independent=1; fi
done
if test -e "$root/.mapster-release-v1" || test -L "$root/.mapster-release-v1"; then receipt=1; fi
echo "$manifest $startup $mirror $independent $receipt"
process ascent_map_engine
process ascent_runtime_bridge
process ascent_picker_overlay
echo END
)"""

_FLAGS = ('manifest_verified', 'startup_present', 'mirror_matches',
          'independent_picker_present', 'mapster_receipt_present')
_PROCESSES = ('engine', 'bridge', 'picker')
_REASONS = {'legacy': 'LEGACY_SHARED_LAYOUT', 'mixed': 'UNVERIFIED_LAYOUT',
            'unavailable': 'INSPECTION_UNAVAILABLE', 'clear': 'NO_LEGACY_EVIDENCE'}


def report(reply=None):
    """Decode the entire receipt and build a separate export-safe object."""
    state, evidence = 'unavailable', {}
    text = reply.get('stdout') if isinstance(reply, dict) and reply.get('rc') == 0 else None
    if text == 'CLEAR\n':
        state = 'clear'
    elif isinstance(text, str) and len(text) <= 128 and re.fullmatch(
            r'[01](?: [01]){4}\n(?:(?:legacy_path|absent|multiple|other)\n){3}END\n', text):
        flags, *processes, _ = text.splitlines()
        evidence.update(zip(_FLAGS, (value == '1' for value in flags.split())))
        evidence.update(zip(_PROCESSES, processes))
        exact = flags == '1 1 1 0 0' and processes == ['legacy_path'] * 3
        state = 'legacy' if exact else 'mixed'
    return {'schema': 'ascent.legacy-max.v1', 'state': state, 'reason': _REASONS[state],
            'evidence': evidence, 'recovery_allowed': False}
