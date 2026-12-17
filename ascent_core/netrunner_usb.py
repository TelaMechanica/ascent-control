"""Ascent VRX USB timeout. Reuse the Industrial boot template and persistent guardian.

The desktop only provisions the next boot. The receiver policy owns the clock,
USB presence sampling and restoration. No desktop action starts the radio.
"""
from datetime import datetime, timezone
from hashlib import sha256
from io import BytesIO
import json
import re
import secrets
import shlex
from zipfile import ZipFile

from . import netrunner_card as card
from .service_access import AccessDenied

PACKAGE = 'ascent-netrunner-2.10.20.zip'
STREAM_PREDECESSOR = 'ascent-netrunner-2.10.19.zip'
STARTUP_PREDECESSOR = 'ascent-netrunner-2.10.18.zip'
SAVE_PREDECESSOR = 'ascent-netrunner-2.10.17.zip'
AP_PREDECESSOR = 'ascent-netrunner-2.10.16.zip'
CLIENT_PREDECESSOR = 'ascent-netrunner-2.10.15.zip'
PREVIOUS_PACKAGE = 'ascent-netrunner-2.10.14.zip'
CLIENT_KIT = 'classic-usb-client-v1.zip'
CLIENT_TOOLS = {
    'wpa_cli': '74fa9f074a98d0e7ac8beea88161ef5634e99246404778553a4486d8a96f7b71',
    'wpa_supplicant': '9766ad9af2589da45b89e0373df44dca10c1d1391107957485580b55a1e5016a',
}
KIT = 'classic-usb-policy-v1.zip'
ADAPTER = '1af95d6e189d93a46c31c79f5302713964e2560a723bb29c22b40d392d07d5c4'
START = '/usrdata/run.sh'
D = '/usrdata/ascent/netrunner-autoboot-v1'
S = '/usrdata/record/ascent/netrunner-autoboot-v1'
MARKER = '# ascent-standard-vrx-autoboot-v1'
VENDOR = 'fcb312c6e0fc19c5e438f6d9c797ca551c0b9cdb2e270b76ba4df2f08db4d922'
# Kernel notes and running Ground executable, paired by observation.
PROFILES = {
    '1abc70673b05110c79833d85e9e066193f4c10f962c18e26805f1fe88699ae19':
        'caf452e4859e4d97fc78c684c82bc855b6fedad40432183a49724768adf92af7',
    '28d82894a1e11f3ae59b69b1ee6d53e975bce725e0283c25e55269c620a7b99d':
        'b9a4cda2d59d17d8412c08d5ae352a81973b9bf9f3003006712ae6f3c88f9f74',
}


def require(condition):
    if not condition:
        raise AccessDenied('NETRUNNER_USB_POLICY_UNVERIFIED')


def digest(data):
    return sha256(data).hexdigest()



# First-generation Ascent VRX. Only the verified 19.2.17 spectator profile.
# No vendor application in the distribution. Read stock from the pinned
# session and prepare a separate, complete application on the desktop.
STREAM_KIT = 'classic-stream-19.2.17.zip'
GROUND17 = '28d82894a1e11f3ae59b69b1ee6d53e975bce725e0283c25e55269c620a7b99d'
SPECTATOR17 = 'f0eacb71e4d954c939ecacd16a77bacad68658f11f93fcde4e7efbfccae3cf54'
SIZE17 = 4249400
GROUND_LAUNCH = '4702a8049dfe33956610913d96b6f55386216333a419a991c58ceae3a2c818d7'
GROUND_ARGS = '$board_type $board_ver $RF_BOARD $HW_VER'
GROUND_LINE = './fpv_gnd_run.sh ' + GROUND_ARGS + ' &'
STREAM_MARK = '# ascent-netrunner-stream-v1'


def stream_line(version):
    require(isinstance(version,str) and re.fullmatch('[0-9a-f]{12}', version))
    root = f'{D}/pkg-{version}'
    return (f'if [ ! -e {D}/stream-off ] && [ ! -L {D}/stream-off ] && '
            f'[ -x {root}/stream.sh ] && {root}/stream.sh; then '
            f'/bin/sh {root}/ground.sh {GROUND_ARGS} & else {GROUND_LINE} fi {STREAM_MARK}')


def stream_package(stock, archive, filesystem, version):
    import gzip
    import struct
    from .widget_release_catalog import support_archives
    stream_line(version)
    require(filesystem in ('exfat','vfat') and digest(archive)==support_archives(PACKAGE)[STREAM_KIT])
    stock, launcher = stock
    require(digest(launcher)==GROUND_LAUNCH)
    start = b'nice -n -2 ./ar_ldy_gnd --board_type '
    require(launcher.count(start)==1)
    launcher = launcher.replace(start, f'nice -n -2 /bin/sh {D}/pkg-{version}/observer.sh --board_type '.encode())
    require(len(stock)==SIZE17 and digest(stock)==GROUND17)
    with ZipFile(BytesIO(archive)) as z:
        hook=z.read('hook.sh.in').decode('ascii')
        observer=z.read('observer.sh')
        changes=json.loads(z.read('spectator60.json'))
    result=bytearray(stock)
    for address, word in changes:
        struct.pack_into('<I', result, address-0x400000, word)
    require(digest(result)==SPECTATOR17)
    payload=gzip.compress(bytes(result), mtime=0)
    hook=hook.replace('@INTERNAL@',f'{D}/pkg-{version}').replace('@SD@',f'{S}/pkg-{version}')
    hook=hook.replace('@GZIP_SHA256@',digest(payload)).replace('/usrdata/record vfat ', '/usrdata/record '+filesystem+' ')
    hook=hook.replace('@GROUND_SHA@',digest(launcher)).replace('@OBSERVER_SHA@',digest(observer))
    require('@' not in hook)
    return {'stream.sh':hook.encode(),'stream.gz':payload,'ground.sh':launcher,'observer.sh':observer}


def stream_upload(boot, version, pin):
    from .receiver_ssh import netrunner_boot_guard
    stream_line(version)
    require(boot and re.fullmatch('[0-9a-f]{64}', pin))
    return netrunner_boot_guard(boot) + card.write_guard(permit_held=True) + f"""
set -C
test "$(readlink -f {S}/pkg-{version})" = {S}/pkg-{version}
cd {S}/pkg-{version}
matches ascent_autowifi {ADAPTER}
cat > stream.gz
matches stream.gz {pin}
echo STREAM_READY
"""


def valid_stream(data):
    import zlib
    if not data.startswith(b'\x1f\x8b') or len(data)>SIZE17:
        return False
    try:
        z=zlib.decompressobj(31)
        raw=z.decompress(data,SIZE17+1)
        return z.eof and not z.unused_data and len(raw)==SIZE17 and digest(raw)==SPECTATOR17
    except zlib.error:
        return False


def stream_observation(run):
    rows=run("""
set -eu
echo STREAM_STATUS
p=$(pidof ar_ldy_gnd)
case "$p" in ''|*[!0-9]*) exit 8;; esac
test -r /proc/net/tcp
listening=no
for inode in $(awk '$2 ~ /:022A$/ && $4=="0A"{print $10}' /proc/net/tcp); do
    for fd in /proc/$p/fd/*; do
        if [ "$(readlink "$fd" 2>/dev/null)" = "socket:[$inode]" ]; then listening=yes; fi
    done
done
echo "$listening"
""").splitlines()
    require(len(rows)==2 and rows[0]=='STREAM_STATUS' and rows[1] in ('yes','no'))
    return rows[1]=='yes'


def line(version):
    require(isinstance(version, str) and re.fullmatch('[0-9a-f]{12}', version))
    path = f'{D}/pkg-{version}/boot.sh'
    return f'[ -x {path} ] && {path} </dev/null >/dev/null 2>&1 & {MARKER}'


def settings(change):
    common = {'enabled','expected_boot_id','usb_timeout_seconds','ssid_hex','psk'}
    if change.get('mode') == 'CLIENT':
        require(set(change) == common | {'mode', 'hidden'} and type(change['hidden']) is bool)
    else:
        require(set(change) == common | {'channel'})
        require(type(change['channel']) is int and change['channel'] == 6)
    timeout = change['usb_timeout_seconds']
    require(type(timeout) is int and 5 <= timeout <= 600 and change['enabled'] is True)
    require(isinstance(change['ssid_hex'], str) and re.fullmatch('(?:[0-9a-f]{2}){1,32}', change['ssid_hex']))
    require(isinstance(change['psk'], str) and re.fullmatch('[0-9a-f]{64}', change['psk']))
    return timeout


def render(archive, change, filesystem, ground):
    """Bind the reviewed guard to this package, kernel, card and private AP settings."""
    from .widget_release_catalog import support_archives
    client = change.get('mode') == 'CLIENT'
    require(digest(archive) == support_archives(PACKAGE)[CLIENT_KIT if client else KIT])
    require(ground in PROFILES and filesystem in ('exfat', 'vfat'))
    timeout = settings(change)
    with ZipFile(BytesIO(archive)) as z:
        files = {n:z.read(n) for n in z.namelist()}
    require(digest(files['ascent_autowifi']) == ADAPTER)
    cfg = json.loads(files.pop('defaults.json'))
    template = files.pop('boot.sh.in').decode()
    nonce = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-' + secrets.token_hex(4)
    ram = '/tmp/ascent-ap-mode/scripts-' + nonce
    tx = '/tmp/ascent-ap-mode/ap-' + nonce + '/private'
    if client:
        for tool, pin in CLIENT_TOOLS.items():
            require(digest(files[tool]) == pin)
        files['private/wpa.conf'] = (
            'ctrl_interface=' + tx + '/ctrl\nupdate_config=0\nnetwork={\n'
            'ssid=' + change['ssid_hex'] + '\nscan_ssid=' + str(int(change['hidden'])) +
            '\nkey_mgmt=WPA-PSK\nproto=RSN\npairwise=CCMP\npsk=' + change['psk'] + '\n}\n').encode()
        cfg.update(MODULE_SHA=card.FILES['8188fu.ko'], HOSTAPD=ram+'/wpa_supplicant',
                   HOSTAPD_CLI=ram+'/wpa_cli', HOSTAPD_SHA=CLIENT_TOOLS['wpa_supplicant'],
                   HOSTAPD_CLI_SHA=CLIENT_TOOLS['wpa_cli'], DHCP_BUSYBOX='/bin/busybox',
                   DHCP_SHA='fa4bf4275c634c6a532b5840d93a9fe50ac127a04c23504a4d143abe3884c52e'
                       if ground.startswith('1abc7067') else 'bf6d90dc809a11a5e1c34b9b72cb1e1928fcdaf87ecb6c92efaa18f9cd6322bf',
                   HOSTAPD_CONFIG_SHA=digest(files['private/wpa.conf']),
                   DHCP_CONFIG_SHA=digest(files['private/lease.sh']))
    else:
        files['private/hostapd.conf'] = (
            'interface=wlan0\ndriver=nl80211\nssid2=' + change['ssid_hex'] +
            '\nhw_mode=g\nchannel=6\nignore_broadcast_ssid=0\nauth_algs=1\nwpa=2\nwpa_psk=' +
            change['psk'] + '\nwpa_key_mgmt=WPA-PSK\nrsn_pairwise=CCMP\nctrl_interface=' +
            tx + '/ctrl\nieee80211n=1\nwmm_enabled=1\n').encode()
        files['private/udhcpd.conf'] = (
            'interface wlan0\nstart 192.168.0.20\nend 192.168.0.254\noption subnet 255.255.255.0\n'
            'opt router 192.168.0.1\noption lease 864000\noption domain local\nlease_file ' +
            tx + '/udhcpd.leases\npidfile ' + tx + '/udhcpd.pid\n').encode()
        cfg.update(MODULE_SHA=card.FILES['8188fu.ko'], HOSTAPD_CONFIG_SHA=digest(files['private/hostapd.conf']),
                   DHCP_CONFIG_SHA=digest(files['private/udhcpd.conf']))
    common = files['common.sh'].decode()
    for key, value in cfg.items():
        common = common.replace('@'+key+'@', shlex.quote(str(value)))
    require('@' not in common and common.count('/usrdata/record/ascent/netrunner-vrx-v1/') == (1 if client else 4))
    files['common.sh'] = common.replace('/usrdata/record/ascent/netrunner-vrx-v1/', ram+'/assets/').encode()
    # As in Industrial, the SD card holds only public files. Credentials stay
    # on internal storage. Every source and RAM copy is verified before use.
    sums = {n:digest(data) for n,data in files.items()}
    sums.update({'assets/'+n:h for n,h in card.FILES.items()})
    template = template.replace('/usrdata/record vfat ', '/usrdata/record '+filesystem+' ')
    fingerprint = digest(json.dumps(dict(nonce=nonce, timeout=timeout,
        boot_template_sha256=digest(template.encode()), files=sums), sort_keys=True).encode())
    version = fingerprint[:12]
    internal, sd = D+'/pkg-'+version, S+'/pkg-'+version
    checks, copies, readback = [], [], []
    for name, sha in sorted(sums.items()):
        private = name.startswith('private/')
        path = (internal if private else sd)+'/'+name
        checks.append('check '+path+' '+sha)
        copies.append('copy '+path+' '+ram+'/'+name+(' 600' if private else ' 700'))
        readback.append('check '+ram+'/'+name+' '+sha)
    values = dict(INTERNAL=internal, SD=sd, RAM=ram, ROOT=D, NONCE=nonce, TIMEOUT=str(timeout),
                  KERNEL=PROFILES[ground], APP=ground, SOURCE_CHECKS='\n'.join(checks),
                  COPIES='\n'.join(copies), RAM_CHECKS='\n'.join(readback))
    for key,value in values.items():
        template = template.replace('@'+key+'@',value)
    if ground == GROUND17:
        # Either exact image may run after a change or stock fallback.
        check = '[ "$(sha "/proc/$p/exe")" = '+GROUND17+' ]'
        require(template.count(check)==1)
        template=template.replace(check, 'case "$(sha "/proc/$p/exe")" in '+GROUND17+'|'+SPECTATOR17+') return 0;; *) return 1;; esac')
    require('@' not in template and 'UDC_CARRIER' in template)
    if client:
        template = template.replace('TIMEOUT=', 'WIFI_MODE=CLIENT\nTIMEOUT=', 1)
    files['boot.sh'] = template.encode()
    return version, files

# Query only the managed hook and its receipt. Never read a private configuration
# or return the rest of the receiver startup script to a view.
OBSERVE = r"""
set -eu
test -f /usrdata/run.sh && test ! -L /usrdata/run.sh
echo USB_POLICY_V1
sha256sum /sys/kernel/notes /usrdata/fpv/usb_cx485_sw.sh /usrdata/run.sh | cut -d' ' -f1
p=$(pidof ar_ldy_gnd)
case "$p" in ''|*[!0-9]*) exit 8;; esac
sha256sum "/proc/$p/exe" | cut -d' ' -f1
test -r /sys/class/net/usb0/carrier
set -- /sys/class/udc/*/state
test "$#" = 1 && test -r "$1"
awk '/ascent-standard-vrx-autoboot-v1/{print; n++}
     /ascent-netrunner-stream-v1/{if (n!=1 || anchors || count++) bad++; print}
     /rtsp-spectator-v1|ascent-industrial-rtsp/{bad++}
     /^[[:space:]]*#/{next}
     /fpv_gnd_run.sh/{anchors++}
     END{if (bad || n>1 || anchors!=1) exit 9}' /usrdata/run.sh
echo END
"""


def observe(run):
    rows = run(OBSERVE).splitlines()
    require(len(rows) in (6,7,8) and rows[0]=='USB_POLICY_V1' and rows[-1]=='END')
    kernel, vendor, before, ground = rows[1:5]
    running = ground == SPECTATOR17
    if running:
        ground = GROUND17
    require(PROFILES.get(ground) == kernel and vendor == VENDOR and re.fullmatch('[0-9a-f]{64}',before))
    if len(rows)==6:
        return before,ground,None,dict(installed=False,enabled=False,usb_timeout_seconds=60)
    match = re.search(r'/pkg-([0-9a-f]{12})/boot.sh',rows[5])
    require(match and rows[5] == line(match[1]))
    version = match[1]
    root = D+'/pkg-'+version
    stream = len(rows)==8
    if stream:
        require(ground==GROUND17 and rows[6]==stream_line(version))
    result = run(f"""
set -eu
cd {root}
test "$(pwd -P)" = {root}
test ! -L ac-policy && test -f ac-policy
test ! -L boot.sh && test -f boot.sh
read tag seconds expected <ac-policy
test "$tag" = AC_USB_V1
test "$(sha256sum boot.sh | cut -d' ' -f1)" = "$expected"
grep -qx "TIMEOUT=$seconds" boot.sh
sha256sum -c ac-files >/dev/null
echo "$seconds"
if test -e {D}/disabled || test -L {D}/disabled; then
    test ! -L {D}/disabled && test -f {D}/disabled
    grep -qx AC_USB_DISABLED {D}/disabled
    echo disabled
else echo enabled; fi
if grep -qx WIFI_MODE=CLIENT boot.sh; then echo CLIENT; fi
if [ -e stream.sh ] || [ -L stream.sh ]; then
    test -f stream.sh && test ! -L stream.sh && test -x stream.sh
    test -f ground.sh && test -f observer.sh
    echo STREAM
    if test -e {D}/stream-off || test -L {D}/stream-off; then echo OFF
    elif test -e disabled; then echo FAILED; fi
fi
""").splitlines()
    off = result[-1:] == ['OFF']
    if off:
        require(stream)
        result.pop()
    failed = result[-1:] == ['FAILED']
    if failed:
        require(stream)
        result.pop()
    require(stream == (result[-1:] == ['STREAM']))
    if stream:
        result.pop()
    client = result[2:] == ['CLIENT']
    require(len(result)==2 + int(client) and re.fullmatch('[0-9]{1,3}',result[0]) and
            5<=int(result[0])<=600 and result[1] in ('disabled','enabled'))
    state = dict(installed=True,enabled=result[1]=='enabled',usb_timeout_seconds=int(result[0]), mode='CLIENT' if client else 'AP')
    if ground == GROUND17:
        state.update(rtsp_registered=stream, rtsp_enabled=stream and not off and not failed, rtsp_running=running, rtsp_failed=failed)
    return before,ground,version,state


def adapter_command(boot, version):
    from .receiver_ssh import netrunner_boot_guard
    require(re.fullmatch('[a-f0-9]{12}',version))
    return netrunner_boot_guard(boot) + card.write_guard(permit_held=True) + f"""
set -C
test -d ascent && test ! -L ascent
if absent {S}; then mkdir {S}; fi
test "$(readlink -f {S})" = {S}
mkdir {S}/pkg-{version}
cd {S}/pkg-{version}
test "$(pwd -P)" = {S}/pkg-{version}
cat > ascent_autowifi
matches ascent_autowifi {ADAPTER}
echo ADAPTER_READY
"""


def client_upload(boot, version, name):
    from .receiver_ssh import netrunner_boot_guard
    require(name in CLIENT_TOOLS and re.fullmatch('[a-f0-9]{12}', version))
    return netrunner_boot_guard(boot) + card.write_guard(permit_held=True) + f"""
set -C
test "$(readlink -f {S}/pkg-{version})" = {S}/pkg-{version}
cd {S}/pkg-{version}
matches ascent_autowifi {ADAPTER}
cat > {name}
matches {name} {CLIENT_TOOLS[name]}
echo CLIENT_TOOL_READY
"""


def verified_upload(command,data):
    stream = valid_stream(data)
    if len(data) not in (537096, 796176, 1846504) and not stream:
        return False
    boot = re.search('[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}',command)
    version = re.search('/pkg-([a-f0-9]{12})',command)
    if not boot or not version:
        return False
    pin = digest(data)
    if stream:
        return command == stream_upload(boot[0], version[1], pin)
    if pin == ADAPTER:
        return command == adapter_command(boot[0], version[1])
    return any(pin == expected and command == client_upload(boot[0], version[1], name)
               for name, expected in CLIENT_TOOLS.items())


def install_script(version, files, previous, before, pair, seconds, previous_stream=False):
    """Stage immutable inputs. Replace the startup file only after full readback."""
    require(re.fullmatch('[0-9a-f]{64}',before))
    secret = 'private/wpa.conf' if 'private/wpa.conf' in files else 'private/hostapd.conf'
    hook = line(version)
    stream = 'stream.sh' in files
    require(stream == ('stream.gz' in files))
    internal, sd = D+'/pkg-'+version, S+'/pkg-'+version
    script = card.write_guard(permit_held=True) + f"""
set -C
matches {START} {before}
check_dir "$root"
matches "$root/.ac-release" {pair.digest}
test "$(readlink -f {sd})" = {sd}
matches {sd}/ascent_autowifi {ADAPTER}
if absent /usrdata/ascent; then mkdir /usrdata/ascent; fi
test "$(readlink -f /usrdata/ascent)" = /usrdata/ascent
if absent {D}; then mkdir {D}; fi
test "$(readlink -f {D})" = {D}
if ! absent {D}/disabled; then regular {D}/disabled; grep -qx AC_USB_DISABLED {D}/disabled; fi
if ! absent {D}/stream-off; then regular {D}/stream-off; grep -qx AC_STREAM_OFF {D}/stream-off; fi
mkdir {internal} {internal}/private {sd}/assets
cat > {internal}/{secret}
"""
    checks = []
    for name, data in files.items():
        path = (internal if name.startswith('private/') or name in ('boot.sh','stream.sh','ground.sh','observer.sh') else sd)+'/'+name
        if name not in (secret, 'ascent_autowifi', 'stream.gz') and name not in CLIENT_TOOLS:
            script += f"printf %s {shlex.quote(data.decode())} > {path}\n"
        checks.append(digest(data)+'  '+path)
    for name, sha in card.FILES.items():
        script += f'cat "$root/{name}" > {sd}/assets/{name}\n'
        checks.append(sha+'  '+sd+'/assets/'+name)
    inventory = '\n'.join(checks)+'\n'
    script += f"""printf %s {shlex.quote(inventory)} > {internal}/ac-files
sha256sum -c {internal}/ac-files >| /dev/null
chmod 700 {internal}/boot.sh
echo AC_USB_V1 {seconds} {digest(files['boot.sh'])} > {internal}/ac-policy
cp -p {START} {internal}/original
matches {internal}/original {before}
cp -p {internal}/original {internal}/next
"""
    if stream:
        script += f'chmod 700 {internal}/stream.sh\n'
    old_stream = stream_line(previous) if previous_stream else ''
    new_stream = stream_line(version) if stream else ''
    old = line(previous) if previous else ''
    script += f"""awk -v old={shlex.quote(old)} -v replacement={shlex.quote(hook)} -v anchor={shlex.quote(GROUND_LINE)} -v prior={shlex.quote(old_stream)} -v nextstream={shlex.quote(new_stream)} '
    /ascent-netrunner-stream-v1/ {{ if (!prior || $0!=prior || seen || removed++) exit 8; $0=anchor }}
    /ascent-standard-vrx-autoboot-v1/ {{ if (!$0 || $0!=old || seen || count++) exit 8; next }}
    !/^[[:space:]]*#/ && /fpv_gnd_run.sh/ {{ if (seen++) exit 9; print replacement; if (nextstream) {{ if ($0!=anchor) exit 8; print nextstream; next }} }}
    {{print}}
    END {{ if (removed!=(prior!="" ? 1 : 0) || seen!=1 || count!=(old!="" ? 1 : 0)) exit 10 }}' {internal}/original >| {internal}/next
/bin/sh -n {internal}/next
mounted
matches {START} {before}
matches "$root/.ac-release" {pair.digest}
sha256sum -c {internal}/ac-files >| /dev/null
sync
mounted && idle || exit 8
matches {START} {before}
mv {internal}/next {START}
if ! absent {D}/disabled; then rm {D}/disabled; fi
if ! absent {D}/stream-off; then rm {D}/stream-off; fi
sync
echo POLICY_SAVED
"""
    return script


def package_for_view(review, release_sha256):
    from . import tracker_bench as bench
    for row in bench._catalog_rows(bench.manager_catalog()):
        name = row['package']['name']
        if (row['widget'] == 'netrunner' and row['package']['sha256'] == release_sha256
                and (name in (PACKAGE, STREAM_PREDECESSOR, STARTUP_PREDECESSOR, SAVE_PREDECESSOR, AP_PREDECESSOR, CLIENT_PREDECESSOR, PREVIOUS_PACKAGE) or name in bench._signed_kits)
                and name in card.releases() and bench.UNIFIED_WIDGET_SPECS[name][2] == review):
            return name
    return None


def policy(service, binding, library, pins, boot, check_view, change=None, *, package=PACKAGE):
    from . import tracker_bench as bench
    from .receiver_ssh import netrunner_boot_guard
    guard = netrunner_boot_guard(boot)
    target = service._selector.capture()
    service._require()
    require(card.supported(target) and binding == (target.binding,service._widget_target_document(target)))
    pairs = card.releases()
    require(package in pairs)
    pair = pairs[package]
    card.imported(library,pins,package,pair)
    with service.enrolled(target,key_type=None) as lease:
        def check():
            check_view()
            lease.check()
            require(target.binding == service._selector.capture().binding)

        def run(command, source=None, adapter=False):
            check()
            reply = service._transport._run_reviewed_widget_command(
                lease, command if adapter else guard+command, 45, source_data=source)
            check()
            require(reply.get('rc')==0 and isinstance(reply.get('stdout'),str))
            return reply['stdout']

        check()
        handoff = service._read_netrunner_classic_handoff(lease,boot=boot)
        installed, current = card.observation(handoff,pairs)
        require(installed == 'installed')
        upgrade = (current != pair and package == PACKAGE and card.receipt_update(pair, current))
        require(current == pair or (upgrade and change is None))
        before,ground,previous,state = observe(run)
        supported = ground==GROUND17 and package in (PACKAGE, STREAM_PREDECESSOR)
        radio = handoff.get('card_radio')
        writable = handoff['sd'].get('writable') is True and radio in ('idle','usb_held')
        if change is None:
            if supported:
                state['rtsp_supported']=True
                state.setdefault('rtsp_enabled',False)
                state['rtsp']=dict(running=state.pop('rtsp_running',False),
                                   failed=state.pop('rtsp_failed',False),
                                   listening=stream_observation(run))
            from .widget_release_catalog import support_archives
            if upgrade:
                state['message'] = (f'Update NetRunner from {current.version} to {pair.version} in Widget Manager, '
                                    'then refresh Network to edit settings.')
            elif not writable:
                state['message'] = 'Check the microSD card and Wi-Fi state before saving.'
            return dict(state, usb_held=radio=='usb_held', radio_idle=radio=='idle',
                        client_supported=CLIENT_KIT in support_archives(package) and not upgrade and writable,
                        available=not upgrade and writable)
        require(isinstance(change,dict) and change.get('expected_boot_id')==boot)
        if change.get('enabled') is False:
            require(previous and state['enabled'] and set(change)=={'enabled','expected_boot_id'})
            require(run(f"""set -euC
umask 077
test "$(readlink -f {D})" = {D}
test "$(sha256sum {START} | cut -d' ' -f1)" = {before}
ram=$(sed -n 's|^R=||p' {D}/pkg-{previous}/boot.sh)
printf '%s\\n' "$ram" | grep -Eq '^/tmp/ascent-ap-mode/scripts-[0-9]{{8}}T[0-9]{{6}}Z-[0-9a-f]{{8}}$'
echo AC_USB_DISABLED > {D}/disabled
if test -d "$ram"; then
    test "$(readlink -f "$ram")" = "$ram"
    test ! -L "$ram/DISABLE"
    cat /proc/sys/kernel/random/boot_id > "$ram/DISABLE"
fi
sync
echo POLICY_DISABLED
""")=='POLICY_DISABLED\n')
            enabled=False
        else:
            require(writable)
            original = change
            change = dict(change)
            stream = change.pop('rtsp_enabled',False)
            previous_stream = state.get('rtsp_registered',False)
            require(type(stream) is bool and (supported or not (stream or state.get('rtsp_enabled'))))
            if previous_stream and state.get('rtsp_enabled'):
                require('rtsp_enabled' in original)
            client = change.get('mode') == 'CLIENT'
            if client:
                require(package in (PACKAGE, STREAM_PREDECESSOR, STARTUP_PREDECESSOR, SAVE_PREDECESSOR, AP_PREDECESSOR, CLIENT_PREDECESSOR))
            archive = bench.verified_support_files(library,package)[CLIENT_KIT if client else KIT]
            version,files = render(archive,change,handoff['sd']['filesystem'],ground)
            if stream:
                kit=bench.verified_support_files(library,package)[STREAM_KIT]
                check()
                stock=service._transport.read_ground17_for_stream(lease,boot)
                check()
                files.update(stream_package(stock,kit,handoff['sd']['filesystem'],version))
            script = install_script(version,files,previous,before,pair,change['usb_timeout_seconds'],previous_stream)
            require(run(adapter_command(boot,version),files['ascent_autowifi'],True)=='ADAPTER_READY\n')
            if client:
                for name in CLIENT_TOOLS:
                    require(run(client_upload(boot,version,name),files[name],True)=='CLIENT_TOOL_READY\n')
            if stream:
                payload=files['stream.gz']
                require(run(stream_upload(boot,version,digest(payload)),payload,True)=='STREAM_READY\n')
            secret = 'private/wpa.conf' if client else 'private/hostapd.conf'
            require(run(script,files[secret])=='POLICY_SAVED\n')
            enabled=True
        _,_,current,result = observe(run)
        require(result['enabled'] is enabled and current==(version if enabled else previous))
        if enabled:
            if supported:
                require(result.get('rtsp_enabled') is stream)
            require(result['usb_timeout_seconds']==change['usb_timeout_seconds'])
            require(result['mode'] == change.get('mode','AP'))
        return dict(ok=True,**result)
