"""Reviewed MAX Picker payload inventory and uninstall command fingerprints."""

from dataclasses import replace
from hashlib import sha256
from io import BytesIO
from zipfile import BadZipFile, ZipFile

from .legacy_max import WRITE_GUARD as LAYOUT_GUARD
from .max_repair import WRITE_GUARD as JOURNAL_GUARD
from .widget_release import PairedRelease
from .service_access import AccessDenied
from .reviewed_receiver_program import ReceiverProgram, read_receiver_provider


PICKER_MAX_FILES = {
    'ascent_picker_rt': '34f764af63d5a37e5823b6bd32e8a6ed115d5ec60ad83612f7d135fbb2069f66',
    'ascent_picker_overlay': '3ecb3a1ed94d5c510afb879be495f4c8e649fe59a80259521d0197c07d8ad6b1',
    'libascent_uart_mirror_tap.so': '35b27ea25dc1189bedacfcf15b4193103092bec0cb66421b2e0b3c62e9b5b4b7',
    'libascent_frame_overlay.so': 'f9cfa97a38d3a141eff20a7c8d90b5a12140bd2f8dc2d756e14a94f10241fe1b',
    'picker-start.sh': 'fbf70405e99adfd19f5d56aa8a49ddac481de443afc8099b0b9b2636eceb646a',
}

_STATUS_STEPS = {
    '101419a3a10409187e74cb4c6d76b2cc13e36a20490037981efccd0266973eb0': 20,
    '00ebdc4ecb6b6c86cd018ce3d246f4962b219f78d69f625e860b0a594d24f813': 5,
}

PICKER_MAX_UNLOAD = ReceiverProgram(
    # Picker c92487b. A new desktop package needs a separate command review.
    'f91dee4131dbb85046faf602ae99fc586efbb530e8e42383dafcd4d9979b8daf',
    ('host/picker_deploy.py', 'host/caddx_picker_runtime.py'),
    'picker_deploy',
    'unload',
    {
        **_STATUS_STEPS,
        '5852e5f672978d8b975287fbcdffc36e2cf62bd18d9a89766d47bd140e09a860': 20,
        'b24046cc09af1c6c352532de122765f3f37c6bdd3b5a511d149c0b7f4ddc8443': 12,
        '0d3034b05e120a666fdbcb687f75c51fe69b391120dab62fe1fba03ab6041532': 20,
        '215ed5c19a949b6de9811aab2627dd7ba90cfbba0590e854b258baab9081e741': 35,
        '2fadf6d7073074bf50ef26c7a75771b5e9bbddc8d33f86d94aea55357dade474': 12,
    },
)


PICKER_MAX_LOAD = replace(
    PICKER_MAX_UNLOAD,
    function='managed_load',
    command_timeouts={
        **_STATUS_STEPS,
        '885bf1a98a31814baee59a89197057fa030020ecfb1b8d4c23fbe80e0614853b': 30,
        '73730ecd96a4b4e9ab95896d321b9731962f55a131ce3687c2e5067ab808ac16': 12,
        'ba1bf72bc4d8d27d6857c5ec607c18aedc23976831f8d44f3c7de49fb2cb2861': 20,
        '6f2d32663d27e7d3d5f06e0ae7193edac13c45972da48e971608e100c8bdcf9b': 30,
        '5242fdfb1248d01f79da0851087d1a917fe97d52565323b0a9ab922f66a96ddc': 30,
        '4e3da196d3c8e896f4574eb172845955986f98fe1babdba172167f6da0bf7521': 30,
        '3bf2f830ad2a703d6ba59ed2a49c6582c961f58139ebdafba6039a43e624b6b3': 30,
        '57859056c3cfbd1a77abc9fd051e5532cefd653c99a087e708e96d105ac9476b': 30,
        '2416ef9b7b3b8a1a485b6f79bfd502c2211a737c1ab60365102bf41f72c55891': 12,
        '66218d189ee2ac9dcb607a2a536fb52d70a7991d19292c51d72c22de54b0e208': 60,
        '9881f1fd33c456e22b42b4e02b87580e452d3c09b98ad443e0ae0d4a4c33858d': 30,
        '67eeb48c5068cafed2a893b920eb6c9dcb5c46cc4da445ed365366846d8dc999': 30,
        '2fadf6d7073074bf50ef26c7a75771b5e9bbddc8d33f86d94aea55357dade474': 12,
    },
)
PICKER_MAX_BUNDLE = 'ascent-picker-1.2.1-bundle.zip'
PICKER_MAX_ROOT = '/usrdata/ascent/widgets/picker'
PICKER_RELEASE = PairedRelease(
    'picker', 'max', '1.2.9', '1.2.1', PICKER_MAX_LOAD.archive_digest,
    '5731ec078c88fbae460a29070f00e18f585c89728ca7b5100c18b9604097fe7a', PICKER_MAX_FILES,
)


# Keep old views identifiable, but never give a legacy unload provider write access.
_PICKER_MAX_PRESENTATIONS = {
    'ascent-picker-bench-561a97e.zip': '4434d3d7642f91c1cf6c33995af8131b081cc13a166d3913c36a93189f72b898',
    'ascent-picker-bench-ac42867.zip': 'de5c188e64eb99752b063076e6bd215cbc533084c06f9e8e0a4b1993dd030e3e',
    'ascent-picker-bench-00540ac.zip': '351558ae99faa4424dcf92fb37df9c71ba8652a05c8c4004d6a3ccf53a7fcfa1',
    'ascent-picker-bench-fada315.zip': '99d976beccc28a1c414037c889001bf3f5a142e361c19cacd8346b0042208ec7',
    'ascent-picker-bench-649f350.zip': '663d06682f9f1e35f398fa64f5ce01ccac9e6de5328857891f3302841fb917a5',
    'ascent-picker-bench-f42db90.zip': 'ff5ef33975f54f947d9c72bc23257958b2b5dfc031a40422058fdcb5d75f1ca7',
    'ascent-picker-bench-d1eb173.zip': '93aeeac28a9ef3ea97b1ed1286e3cdc77acb8724e10677c4b803d6fd078f868a',
    'ascent-picker-bench-0a901ec.zip': 'b9faa066e2b43b3ab7fd6479291b6c5d8b25a0c4d2bd41854749d270547dbfb3',
    'ascent-picker-bench-c92487b.zip': 'f91dee4131dbb85046faf602ae99fc586efbb530e8e42383dafcd4d9979b8daf',
    'ascent-picker-bench-cc430a4.zip': 'abf8508f12cd4a49458e9d641fa83aa466dcd1982c90e992e0440b03b5912f9d',
    'ascent-picker-bench-66b9850.zip': '80fb0e80c856dd683f2511d443070a5cc882ac2721575980628fda860b993246',
    'ascent-picker-bench-2f9a278.zip': '075f3e5ee752c479580da9fa8354cbbf52008e81e13eab56b9c7caa9efab3587',
    'ascent-picker-bench-3f2ca29.zip': '8724a6f30e570682cb663ad8378f49986555f5d67f0badfa81afedbc2fd050e0',
    'ascent-picker-bench-94ba4e3.zip': 'a57a57d6cf6ae718ef6722bfcf66cf1fce3cb1367ac6cdc591ded1a654ba4b69',
    'ascent-picker-bench-7b8ab1f.zip': '0e7fd0d3559cc2720f40ffd36c6a5408c6b3faa704e66977ac6942363073510e',
    'ascent-picker-bench-160ebda.zip': 'e2a3a3c9239f99d238c342b0eaf66b938c26570176259ebc5c9d0a26f8d1a2b0',
}
PICKER_MAX_PROVIDERS = tuple(_PICKER_MAX_PRESENTATIONS)


# Same-adapter desktop updates may not replace either receiver worker module.
WORKER_DIGESTS = {
    'host/caddx_picker_runtime.py': 'c07dcf1d2ef3ceb751286217101546f70c98eb0d19145886b60d3d5bce55ae6b',
    'host/picker_deploy.py': 'a1aee2dde144d5f24b4ab71b251e42b3972bfce55e31adbdcc5f58547a336386',
}
EXTRA_RELEASES = {}


def releases():
    return {PICKER_RELEASE.version: PICKER_RELEASE,
            '1.2.20': replace(PICKER_RELEASE, version='1.2.20',
                                     provider_sha256=_PICKER_MAX_PRESENTATIONS['ascent-picker-bench-561a97e.zip']),
            CLASSIC_VERSION: replace(PICKER_RELEASE, version=CLASSIC_VERSION,
                                     provider_sha256=_PICKER_MAX_PRESENTATIONS['ascent-picker-bench-ac42867.zip']),
            '1.2.18': replace(PICKER_RELEASE, version='1.2.18',
                                     provider_sha256=_PICKER_MAX_PRESENTATIONS['ascent-picker-bench-00540ac.zip']),
            '1.2.17': replace(PICKER_RELEASE, version='1.2.17',
                                     provider_sha256=_PICKER_MAX_PRESENTATIONS['ascent-picker-bench-fada315.zip']),
            '1.2.15': replace(PICKER_RELEASE, version='1.2.15',
                                     provider_sha256=_PICKER_MAX_PRESENTATIONS['ascent-picker-bench-649f350.zip']),
            '1.2.14': replace(PICKER_RELEASE, version='1.2.14',
                                     provider_sha256=_PICKER_MAX_PRESENTATIONS['ascent-picker-bench-f42db90.zip']),
            '1.2.13': replace(PICKER_RELEASE, version='1.2.13',
                                     provider_sha256=_PICKER_MAX_PRESENTATIONS['ascent-picker-bench-d1eb173.zip']),
            '1.2.12': replace(PICKER_RELEASE, version='1.2.12',
                                     provider_sha256=_PICKER_MAX_PRESENTATIONS['ascent-picker-bench-0a901ec.zip']),
            '1.2.11': replace(PICKER_RELEASE, version='1.2.11',
                                     provider_sha256=_PICKER_MAX_PRESENTATIONS['ascent-picker-bench-7b8ab1f.zip']),
            '1.2.10': replace(PICKER_RELEASE, version='1.2.10',
                                     provider_sha256=_PICKER_MAX_PRESENTATIONS['ascent-picker-bench-160ebda.zip']),
            **EXTRA_RELEASES}


def payload_extra_release(version, provider_sha256, payload=None):
    """A retained Max Picker release registered at startup.

    `payload is None` keeps the bundled receiver payload (receipt-only desktop
    update). A signed payload update carries a newer receiver component: its exact
    deployed-file digests and bundle digest come from the catalog-authenticated
    package, so the receiver really evolves while the deploy contract (file set)
    is unchanged.
    """
    if payload is None:
        return replace(PICKER_RELEASE, version=version, provider_sha256=provider_sha256)
    files = {name: payload['files'][name] for name in PICKER_MAX_FILES}
    return replace(PICKER_RELEASE, version=version, provider_sha256=provider_sha256,
                   bundle_sha256=payload['bundle_sha256'],
                   component_version=payload['component_version'], files=files)


def max_bundle_name(version):
    """The receiver bundle a given retained version deploys (payload updates rename it)."""
    if version == PICKER_RELEASE.version or version not in EXTRA_RELEASES:
        return PICKER_MAX_BUNDLE
    from .tracker_bench import UNIFIED_WIDGET_SPECS
    spec = UNIFIED_WIDGET_SPECS.get(f'ascent-picker-{version}.zip')
    return spec[4] if spec else PICKER_MAX_BUNDLE


def version_key(version):
    return tuple(map(int, version.split('.')))


def provider_names(version):
    from .tracker_bench import UNIFIED_WIDGET_SPECS
    return (UNIFIED_WIDGET_SPECS[f'ascent-picker-{version}.zip'][3],)


def provider_release(digest):
    return next((r for r in releases().values() if r.provider_sha256 == digest), None)


def picker_max_program(archive, *, loading):
    program = PICKER_MAX_LOAD if loading else PICKER_MAX_UNLOAD
    if not isinstance(archive, bytes):
        raise AccessDenied('WIDGET_PROVIDER_ARCHIVE_UNVERIFIED')
    digest = sha256(archive).hexdigest()
    if digest == program.archive_digest:
        return program
    if provider_release(digest) is None or set(program.files) != WORKER_DIGESTS.keys():
        raise AccessDenied('WIDGET_PROVIDER_ARCHIVE_UNVERIFIED')
    # Approval was bound to the complete archive, including the original
    # workers. Keep the existing command fingerprints and limits unchanged.
    release = provider_release(digest)
    return replace(program, archive_digest=digest,
                   picker_version=release.version if release.bundle_sha256 != PICKER_RELEASE.bundle_sha256 else '')


def bind_picker_worker(program, payload):
    """Allow only substitutions of exact file hashes and their manifest in pinned scripts."""
    from base64 import b64encode
    release = releases().get(program.picker_version)
    expected = PICKER_MAX_LOAD if program.function == 'managed_load' else PICKER_MAX_UNLOAD
    if (not release or program != replace(expected, archive_digest=release.provider_sha256,
                                         picker_version=release.version)
            or (expected is PICKER_MAX_LOAD and
                (not isinstance(payload, bytes) or sha256(payload).hexdigest() != release.bundle_sha256))
            or (expected is PICKER_MAX_UNLOAD and payload is not None)):
        raise AccessDenied('PICKER_PAYLOAD_UNVERIFIED')

    def manifest(files):
        rows = ''.join(f'{files[name]}  {name}\n' for name in PICKER_MAX_FILES)
        return b64encode(rows.encode()).decode()

    changes = [(old, release.files[name]) for name, old in PICKER_MAX_FILES.items()
               if old != release.files[name]]
    changes.append((manifest(PICKER_MAX_FILES), manifest(release.files)))

    def canonicalize(command):
        canonical = command
        for old, new in changes:
            canonical = canonical.replace(new, old)
        wanted = canonical
        for old, new in changes:
            wanted = wanted.replace(old, new)
        if wanted != command:
            raise AccessDenied('WIDGET_PROGRAM_COMMAND_UNAPPROVED')
        return canonical

    return dict(files=dict(release.files), bundle=release.bundle_sha256), canonicalize


def picker_max_load_assets(bundle):
    """Return the exact upload assets from the reviewed receiver bundle.

    The bundle digest selects its own release (the bundled baseline, a receipt-only
    desktop update sharing that payload, or a signed payload update with new bytes).
    The payload is always checked against that release's own deployed-file digests;
    no payload is trusted on its name alone.
    """
    release = next((r for r in releases().values()
                    if r.bundle_sha256 == sha256(bundle).hexdigest()), None)
    if release is None:
        raise AccessDenied('PICKER_PAYLOAD_UNVERIFIED')
    try:
        with ZipFile(BytesIO(bundle)) as outer:
            entry = outer.read('variants/max.zip')
        with ZipFile(BytesIO(entry)) as variant:
            files = {name: variant.read('payload/' + name) for name in release.files}
    except (BadZipFile, KeyError):
        raise AccessDenied('PICKER_PAYLOAD_UNVERIFIED') from None
    if any(sha256(data).hexdigest() != release.files[name] for name, data in files.items()):
        raise AccessDenied('PICKER_PAYLOAD_UNVERIFIED')
    return {'picker-' + name: data for name, data in files.items()}


def verify_picker_pair(folder, provider, bundle):
    """Do not pair orphaned components from an interrupted import."""
    from .tracker_bench import MAX_CONSOLIDATED_BYTES, _unified_widget

    release = provider_release(sha256(provider).hexdigest())
    if release is None:
        raise AccessDenied('WIDGET_PROVIDER_ARCHIVE_UNVERIFIED')
    name = f'ascent-picker-{release.version}.zip'
    bundle_name = max_bundle_name(release.version)
    try:
        package = folder.read(name, folder.stat(name), MAX_CONSOLIDATED_BYTES)
        info, components = _unified_widget(package, name, {})
        if (info['id'] != PICKER_RELEASE.widget or info['version'] != release.version
                or components.get(info['desktop_name']) != provider
                or components.get(bundle_name) != bundle):
            raise ValueError('Component mismatch')
    except (OSError, ValueError):
        raise AccessDenied('PICKER_REVIEWED_PACKAGE_REQUIRED') from None


def picker_max_load_available(library, version=None):
    """Check the reviewed desktop provider and receiver bundle without contacting either."""
    from .widget_catalog_io import open_folder
    from .widget_sdk import MAX_ARCHIVE_BYTES

    version = version or PICKER_RELEASE.version
    if version not in releases():
        return False
    bundle_name = max_bundle_name(version)
    try:
        with open_folder(library) as folder:
            provider = read_receiver_provider(folder, provider_names(version))
            bundle = folder.read(bundle_name, folder.stat(bundle_name), MAX_ARCHIVE_BYTES)
            verify_picker_pair(folder, provider, bundle)
        picker_max_program(provider, loading=True)
        return bool(picker_max_load_assets(bundle))
    except (OSError, AccessDenied):
        return False


# The receiver clock is monotonic within a boot. The worker has a 240s
# deadline and at most one final 60s command. Leave another minute for teardown.
_LOCK_ROOT = '/usrdata/ascent/widgets/picker'
_LOCK = _LOCK_ROOT + '/.install-lock'
RELEASE_LOCK = 'rmdir ' + _LOCK


def acquire_lock(token, loading):
    """Recover expired AC leases or an unchanged empty legacy lock across boots."""
    import re
    if not re.fullmatch('[0-9a-f]{32}', token):
        raise ValueError('Invalid operation identifier')
    return LAYOUT_GUARD + JOURNAL_GUARD + _claim(token, loading) + 'printf "%s\\n" "$owner"\n'


def reconcile_claim(token, loading):
    """Resolve a lost SSH reply before the provider has permission to write.

    Recover only this request's live receipt. If the first request never
    acquired the lock, use exclusive creation. Never retire an existing
    lease here, including an expired or empty one.
    """
    import re
    if not re.fullmatch('[0-9a-f]{32}', token):
        raise ValueError('Invalid operation identifier')
    create = 'mkdir -p "$root"' if loading else 'test -d "$root"'
    return LAYOUT_GUARD + JOURNAL_GUARD + rf"""set -eu
root={_LOCK_ROOT}
test ! -L "$root"
{create}
test "$(readlink -f "$root")" = "$root"
lock=$root/.install-lock
boot=$(cat /proc/sys/kernel/random/boot_id)
now=$(cut -d. -f1 /proc/uptime)
case "$now" in ''|*[!0-9]*) exit 7;; esac
if [ ! -e "$lock" ] && [ ! -L "$lock" ]; then
    owner=ac1_${{boot}}_$((now+360))_{token}
    mkdir "$lock" || exit 8
    mkdir "$lock/$owner" || exit 7
else
    test -d "$lock" && test ! -L "$lock" || exit 8
    set -- "$lock"/ac1_${{boot}}_*_{token}
    test "$#" = 1 && test -d "$1" && test ! -L "$1" || exit 8
    owner=${{1##*/}}
    test "$(ls -A "$lock")" = "$owner" || exit 8
    stamp=${{owner#ac1_${{boot}}_}}
    until_s=${{stamp%_*}}
    case "$until_s" in ''|*[!0-9]*) exit 8;; esac
    test "$until_s" -gt "$((now+60))" && test "$until_s" -le "$((now+360))" || exit 8
fi
printf '%s\n' "$owner"
"""


def inline_claim():
    """Use the same receipt format for one-command writers without a provider."""
    return JOURNAL_GUARD + _claim('$(cat /proc/sys/kernel/random/uuid | tr -d "-")', False) + """
unlock_picker() {
    rmdir "$lock/$owner" && rmdir "$lock"
}
trap unlock_picker EXIT
"""


def provider_claim(loading):
    prefix = f'set -e; test ! -L {_LOCK_ROOT}; '
    if loading:
        prefix += f'mkdir -p {_LOCK_ROOT}; '
    marker = 'PICKER_INSTALL_LOCKED' if loading else 'PICKER_UNLOAD_LOCKED'
    return (prefix + f'test "$(readlink -f {_LOCK_ROOT})" = {_LOCK_ROOT}; '
            f'mkdir {_LOCK}; echo {marker}')


def _claim(token, loading):
    create = 'mkdir -p "$root"' if loading else 'test -d "$root"'
    return rf"""set -eu
root={_LOCK_ROOT}
test ! -L "$root"
{create}
test "$(readlink -f "$root")" = "$root"
lock=$root/.install-lock
boot=$(cat /proc/sys/kernel/random/boot_id)
now=$(cut -d. -f1 /proc/uptime)
printf '%s\n' "$boot" | grep -Eq '^[0-9a-f]{{8}}(-[0-9a-f]{{4}}){{3}}-[0-9a-f]{{12}}$'
case "$now" in ''|*[!0-9]*) exit 7;; esac
if [ -e "$lock" ] || [ -L "$lock" ]; then
    test ! -L "$lock" && test -d "$lock" || exit 7
    # Older single-command writers left no receipt. A running legacy
    # installer is indistinguishable from an abandoned one on this boot.
    # Record an empty directory outside the widget, then require a new boot,
    # the original inode and no modification since the observation.
    entries=$(ls -A "$lock") || exit 7
    if [ -z "$entries" ]; then
        info=$(ls -di "$lock") || exit 7
        set -- $info
        case "$1" in ''|*[!0-9]*) exit 7;; esac
        witness="$root.legacy-lock-$1"
        prior=
        if [ -f "$witness" ] && [ ! -L "$witness" ] && [ "$lock" -ot "$witness" ]; then
            prior=$(head -c 37 "$witness")
        fi
        if [ "$prior" = "$boot" ] || ! printf '%s\n' "$prior" | grep -Eq '^[0-9a-f]{{8}}(-[0-9a-f]{{4}}){{3}}-[0-9a-f]{{12}}$'; then
            if [ ! -e "$witness" ] && [ ! -L "$witness" ]; then
                (umask 077; set -C; printf '%s\n' "$boot" > "$witness") || :
            fi
            exit 8
        fi
        test "$(ls -di "$lock")" = "$info" || exit 8
        rmdir "$lock" || exit 8
        rm -f "$witness"
    else
        set -- "$lock"/ac1_*
        test "$#" = 1 && test -d "$1" && test ! -L "$1" && test "$entries" = "${{1##*/}}" || exit 8
        owner=${{1##*/}}
        printf '%s\n' "$owner" | grep -Eq '^ac1_[0-9a-f]{{8}}(-[0-9a-f]{{4}}){{3}}-[0-9a-f]{{12}}_[0-9]{{1,9}}_[0-9a-f]{{32}}$' || exit 8
        stamp=${{owner#ac1_}}
        prior=${{stamp%%_*}}
        stamp=${{stamp#*_}}
        until_s=${{stamp%%_*}}
        if [ "$prior" = "$boot" ] && [ "$now" -lt "$until_s" ]; then exit 8; fi
        rmdir "$1"
        rmdir "$lock"
    fi
fi
claim_token={token}
printf '%s\n' "$claim_token" | grep -Eq '^[0-9a-f]{{32}}$' || exit 7
owner=ac1_${{boot}}_$((now+360))_${{claim_token}}
mkdir "$lock" || exit 8
mkdir "$lock/$owner" || exit 7
"""


def lock_commands(owner, token):
    """Bind subsequent commands and cleanup to exactly this worker's receipt."""
    import re
    if not re.fullmatch(r'ac1_[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}_[0-9]{1,9}_[0-9a-f]{32}', owner):
        raise AccessDenied('PICKER_LOCK_UNCONFIRMED')
    if owner.split('_')[-1] != token:
        raise AccessDenied('PICKER_LOCK_UNCONFIRMED')
    path = _LOCK + '/' + owner
    present = f'test "$(readlink -f {path})" = {path} && test -d {path} || exit 8\n'
    boot, expires = owner.split('_')[1:3]
    # Reserve the maximum command duration so a new step cannot start
    # immediately before takeover. Expired holders may only release themselves.
    guard = present + (
        f'test "$(cat /proc/sys/kernel/random/boot_id)" = {boot} || exit 8\n'
        f'test "$(cut -d. -f1 /proc/uptime)" -lt {int(expires) - 60} || exit 8\n'
    )
    return guard, present + f'rmdir {path} && {RELEASE_LOCK} && echo PICKER_RELEASED'


# First-generation revision 16. The running owner is a component, never a
# paired desktop version until a receiver receipt and all three files match.
CLASSIC_VERSION = '1.2.19'
OSD_KIT = 'ascent-picker-classic-lifecycle-1.2.19.zip'
OSD_HOST = 'picker-supervisor-1.2.19.zip'
OSD_STAGE = 'picker-transition-1.2.19.zip'
OSD_ARCHIVES = {
    'ascent-picker-classic-lifecycle-1.2.19.zip': '8fcf1094e83eb7da594e2eaf2d932a859d35607b123db285c226a3da2056a8f6',
    'picker-supervisor-1.2.19.zip': '091774a75e5c51c4f01e46df3a347dadfd693666feb94e33a127cd236a934c05',
    'picker-transition-1.2.19.zip': 'd9bc154cf198cba4f80f70c569339302b00edad6f4bb074d2c9b0614cc6a282e',
}
CLASSIC_PACKAGE = f'ascent-picker-{CLASSIC_VERSION}.zip'
CLASSIC_PICKER_RELEASE = f'picker-classic-{CLASSIC_VERSION}'
LEGACY_ARCHIVES = {
    'ascent-picker-classic-lifecycle-1.2.10.zip': 'fae80718f281e2dd64c6eb35d1ff1d4f81c5bb30db8daac2d40bb80033c8aae7',
    'classic-widget-stage-1.2.10.zip': 'c9ddea70fae7ece3f108aa30162555fc4c83017ddc3bfee80457791186f7f3ba',
    'classic-widget-startup-1.2.10.zip': '0d83fda0d79aea8c9468fddee32c495c7cc76eefc56e9a8bd6af84bceda4ff23',
    # The prior shipped shared startup. Retained so a 1.2.12 install can roll back
    # to 1.2.11 and so an existing 1.2.11 receiver is observed read-only.
    'ascent-picker-classic-lifecycle-1.2.11.zip': '01512684522d81dec08e594e4dee083e4bef8e7b97b32646503a821ef3b87162',
    'classic-widget-stage-1.2.11.zip': '39d4b1c517babc9f8ccd344ead2eae690d3023d9272f50481ad5d36eab09d0be',
    'classic-widget-startup-1.2.11.zip': '7259412f0b6379ea79978fe5ce2fdb02071fb74129863b0484091fa7940988ad',
}
CLASSIC_PICKER_KIT = 'ascent-picker-classic-lifecycle-1.2.12.zip'
CLASSIC_STARTUP_WORKER = 'classic-widget-stage-1.2.12.zip'
CLASSIC_STARTUP_KIT = 'classic-widget-startup-1.2.12.zip'
CLASSIC_ARCHIVES = {
    CLASSIC_PICKER_KIT: '108d1973435a45d80b6bb4f960ccc4976771d61aa4c8c09054dfb68f14c64ea5',
    CLASSIC_STARTUP_WORKER: 'e95a1b492333ae47cb4d1eeed8c40c4680c6c0153a9558bdf42b06e11ff889bd',
    CLASSIC_STARTUP_KIT: 'ebddfd79c092f60d6b3b823ef7db1ce69f9ad7ef8408fcfbe604c70b42d39786',
}
PRIOR_FILES = {
    'ascent_picker_rt': '52a7c762d95dc13da22810e6c2b2c745a9d4dc7df02de8d77f38de11541a1ced',
    'ascent_picker_overlay': 'cffb0d28d1ca98ef7f3aecccd9d13459551950deef8ffc2fafa157d881931830',
    'ascent_picker_ipc_client': '88972c8684f66cd860fc30bd0f271686e44e1e8b0597df8615cae6eea1c99302',
}


CLASSIC_FILES = {
    **PRIOR_FILES,
    'ascent_picker_rt': '3701136b25f2a0c0fe997d4c43f7e9416f8a958042c51696398bd806b016b50c',
    'ascent_picker_overlay': '37865b2eb3b5b5c327d087d270889c25370dc4807a8af899cb2c9f2e57f5dfa5',
}

#: The shared startup lifecycle each supported Picker widget version ships.
_CLASSIC_LIFECYCLE = {
    CLASSIC_VERSION: OSD_KIT,
    '1.2.18': CLASSIC_PICKER_KIT,
    '1.2.17': CLASSIC_PICKER_KIT,
    '1.2.15': CLASSIC_PICKER_KIT,
    '1.2.14': CLASSIC_PICKER_KIT,
    '1.2.13': CLASSIC_PICKER_KIT,
    '1.2.12': 'ascent-picker-classic-lifecycle-1.2.11.zip',
    '1.2.11': 'ascent-picker-classic-lifecycle-1.2.10.zip',
    '1.2.10': 'ascent-picker-classic-lifecycle-1.2.10.zip',
}


def classic_pair(version=CLASSIC_VERSION):
    from .tracker_bench import UNIFIED_WIDGET_SPECS
    spec = UNIFIED_WIDGET_SPECS.get(f'ascent-picker-{version}.zip')
    if version not in _CLASSIC_LIFECYCLE or not spec or spec[:2] != ('picker', version):
        raise AccessDenied('PICKER_REVIEWED_PACKAGE_REQUIRED')
    name = _CLASSIC_LIFECYCLE[version]
    lifecycle = OSD_ARCHIVES[name] if name == OSD_KIT else CLASSIC_ARCHIVES[name] if name in CLASSIC_ARCHIVES else LEGACY_ARCHIVES[name]
    return PairedRelease('picker', 'classic', version, '1.2.0', spec[2].digest, lifecycle, CLASSIC_FILES if version == CLASSIC_VERSION else PRIOR_FILES)


def _classic_assets(library, *, observation_only=False):
    from . import tracker_bench
    if CLASSIC_PACKAGE not in tracker_bench.UNIFIED_WIDGET_SPECS:
        raise FileNotFoundError(CLASSIC_PACKAGE)
    try:
        source = tracker_bench.support_source(library, CLASSIC_PACKAGE)
        if observation_only:
            # Older verified libraries may contain the identical observation kit.
            # Never route a write through a predecessor or ignore a broken current import.
            from pathlib import Path
            try:
                (Path(library) / source).lstat()
            except FileNotFoundError:
                for prior in ('ascent-picker-1.2.18.zip', 'ascent-picker-1.2.17.zip', 'ascent-picker-1.2.15.zip', 'ascent-picker-1.2.14.zip', 'ascent-picker-1.2.13.zip', 'ascent-picker-1.2.12.zip', 'ascent-picker-1.2.11.zip', 'ascent-picker-1.2.10.zip'):
                    try:
                        (Path(library) / prior).lstat()
                    except FileNotFoundError:
                        continue
                    legacy = tracker_bench.verified_support_files(library, prior)
                    return {CLASSIC_PICKER_KIT: legacy[_CLASSIC_LIFECYCLE[prior[len('ascent-picker-'):-len('.zip')]]]}
        assets = tracker_bench.verified_support_files(library, source)
    except ValueError as exc:
        raise AccessDenied('PICKER_PAYLOAD_UNVERIFIED') from exc
    if any(sha256(assets.get(name, b'')).hexdigest() != pin for name, pin in CLASSIC_ARCHIVES.items()):
        raise AccessDenied('PICKER_PAYLOAD_UNVERIFIED')
    return assets


def read_classic_picker_kit(library):
    return _classic_assets(library)[OSD_KIT]


def read_prior_classic_status_kit(library):
    return _classic_assets(library, observation_only=True)[CLASSIC_PICKER_KIT]


def read_classic_picker_startup(library):
    assets = _classic_assets(library)
    return assets[CLASSIC_STARTUP_KIT], assets[CLASSIC_STARTUP_WORKER]


#: The payload.sha256 file digest a receiver reports for each installed shared
#: startup version. A partial transition keeps its pre-transition payload, so
#: this routes an interrupted prefix to the worker that completes it.
CLASSIC_STARTUP_PAYLOADS = {
    '71baf3022c331b48b9c3cb79cd408b8c0f40d576ade8f97a03f435c3e40a6df8': '1.2.13',
    '7e8a64af122a603e03a784a9c3865ef8c61fbd65145f8af304b47077b9aedc41': '1.2.10',
    'e3cf653ec7b2e79124b072eee8d1c40e37580f9bc06038f3d04256b6d24e5347': '1.2.11',
    '84c66b1f4619e5714a41d0c2f651b8eebd1cc3c69179e8ab58658c3626ba19e3': '1.2.12',
}


def read_classic_picker_transitions(library):
    """Startup kits and stage workers for routing 1.2.10 -> 1.2.11 -> 1.2.12.

    Each worker stays paired with its own pinned kit: the 1.2.11 observer worker
    advances/rolls back 1.2.10<->1.2.11, the 1.2.12 display worker 1.2.11<->1.2.12.
    """
    assets = _classic_assets(library)
    return {
        'osd': (assets[OSD_HOST], assets[OSD_STAGE]),
        'kit': {'1.2.10': assets['classic-widget-startup-1.2.10.zip'],
                '1.2.11': assets['classic-widget-startup-1.2.11.zip'],
                '1.2.12': assets[CLASSIC_STARTUP_KIT]},
        'stage': {'1.2.11': assets['classic-widget-stage-1.2.11.zip'],
                  '1.2.12': assets[CLASSIC_STARTUP_WORKER]},
    }


def classic_startup_steps(current, direction, pieces):
    """Ordered (kit, stage-worker) steps to reach 1.2.12, or roll back toward 1.2.10.

    The final step always re-runs the destination worker, which verifies the full
    state without reapplying when the host already matches it.
    """
    kit, stage = pieces['kit'], pieces['stage']
    if direction == 'upgrade':
        order = ['1.2.11', '1.2.12']
        start = {'1.2.10': 0, '1.2.11': 1, '1.2.12': 1}[current]
        return [(kit[v], stage[v]) for v in order[start:]]
    plan = [('1.2.11', '1.2.12'), ('1.2.10', '1.2.11')]
    start = {'1.2.12': 0, '1.2.11': 1, '1.2.10': 1}[current]
    return [(kit[k], stage[s]) for k, s in plan[start:]]
