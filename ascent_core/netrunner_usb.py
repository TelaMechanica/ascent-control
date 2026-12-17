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

PACKAGE = 'ascent-netrunner-2.10.18.zip'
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
     /rtsp-spectator-v1|ascent-industrial-rtsp/{bad++}
     /^[[:space:]]*#/{next}
     /fpv_gnd_run.sh/{anchors++}
     END{if (bad || n>1 || anchors!=1) exit 9}' /usrdata/run.sh
echo END
"""


def observe(run):
    rows = run(OBSERVE).splitlines()
    require(len(rows) in (6,7) and rows[0]=='USB_POLICY_V1' and rows[-1]=='END')
    kernel, vendor, before, ground = rows[1:5]
    require(PROFILES.get(ground) == kernel and vendor == VENDOR and re.fullmatch('[0-9a-f]{64}',before))
    if len(rows)==6:
        return before,ground,None,dict(installed=False,enabled=False,usb_timeout_seconds=60)
    match = re.search(r'/pkg-([0-9a-f]{12})/boot.sh',rows[5])
    require(match and rows[5] == line(match[1]))
    version = match[1]
    root = D+'/pkg-'+version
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
""").splitlines()
    client = result[2:] == ['CLIENT']
    require(len(result)==2 + int(client) and re.fullmatch('[0-9]{1,3}',result[0]) and
            5<=int(result[0])<=600 and result[1] in ('disabled','enabled'))
    return before,ground,version,dict(installed=True,enabled=result[1]=='enabled',usb_timeout_seconds=int(result[0]), mode='CLIENT' if client else 'AP')


def adapter_command(boot, version):
    from .receiver_ssh import netrunner_boot_guard
    require(re.fullmatch('[a-f0-9]{12}',version))
    return netrunner_boot_guard(boot) + card._GUARD + f"""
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
    return netrunner_boot_guard(boot) + card._GUARD + f"""
set -C
test "$(readlink -f {S}/pkg-{version})" = {S}/pkg-{version}
cd {S}/pkg-{version}
matches ascent_autowifi {ADAPTER}
cat > {name}
matches {name} {CLIENT_TOOLS[name]}
echo CLIENT_TOOL_READY
"""


def verified_upload(command,data):
    if len(data) not in (537096, 796176, 1846504):
        return False
    boot = re.search('[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}',command)
    version = re.search('/pkg-([a-f0-9]{12})',command)
    if not boot or not version:
        return False
    pin = digest(data)
    if pin == ADAPTER:
        return command == adapter_command(boot[0], version[1])
    return any(pin == expected and command == client_upload(boot[0], version[1], name)
               for name, expected in CLIENT_TOOLS.items())


def install_script(version, files, previous, before, pair, seconds):
    """Stage immutable inputs. Replace the startup file only after full readback."""
    require(re.fullmatch('[0-9a-f]{64}',before))
    secret = 'private/wpa.conf' if 'private/wpa.conf' in files else 'private/hostapd.conf'
    hook = line(version)
    internal, sd = D+'/pkg-'+version, S+'/pkg-'+version
    script = card._GUARD + f"""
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
mkdir {internal} {internal}/private {sd}/assets
cat > {internal}/{secret}
"""
    checks = []
    for name, data in files.items():
        path = (internal if name.startswith('private/') or name=='boot.sh' else sd)+'/'+name
        if name not in (secret, 'ascent_autowifi') and name not in CLIENT_TOOLS:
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
    old = line(previous) if previous else ''
    script += f"""awk -v old={shlex.quote(old)} -v replacement={shlex.quote(hook)} '
    /ascent-standard-vrx-autoboot-v1/ {{ if (!$0 || $0!=old || seen || count++) exit 8; next }}
    !/^[[:space:]]*#/ && /fpv_gnd_run.sh/ {{ if (seen++) exit 9; print replacement }}
    {{print}}
    END {{ if (seen!=1 || count!=(old!="" ? 1 : 0)) exit 10 }}' {internal}/original >| {internal}/next
/bin/sh -n {internal}/next
mounted
matches {START} {before}
matches "$root/.ac-release" {pair.digest}
sha256sum -c {internal}/ac-files >| /dev/null
sync
matches {START} {before}
mv {internal}/next {START}
if ! absent {D}/disabled; then rm {D}/disabled; fi
sync
echo POLICY_SAVED
"""
    return script


def package_for_view(review, release_sha256):
    from . import tracker_bench as bench
    for row in bench._catalog_rows(bench.manager_catalog()):
        name = row['package']['name']
        if (row['widget'] == 'netrunner' and row['package']['sha256'] == release_sha256
                and (name in (PACKAGE, SAVE_PREDECESSOR, AP_PREDECESSOR, CLIENT_PREDECESSOR, PREVIOUS_PACKAGE) or name in bench._signed_kits)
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
        require(card.observation(handoff,pairs)==('installed',pair))
        before,ground,previous,state = observe(run)
        if change is None:
            from .widget_release_catalog import support_archives
            return dict(state, client_supported=CLIENT_KIT in support_archives(package),
                        available=state['enabled'] or (handoff['sd'].get('writable') is True
                        and handoff.get('card_radio')=='idle'))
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
            require(handoff['sd'].get('writable') is True and handoff.get('card_radio')=='idle')
            client = change.get('mode') == 'CLIENT'
            if client:
                require(package in (PACKAGE, SAVE_PREDECESSOR, AP_PREDECESSOR, CLIENT_PREDECESSOR))
            archive = bench.verified_support_files(library,package)[CLIENT_KIT if client else KIT]
            version,files = render(archive,change,handoff['sd']['filesystem'],ground)
            script = install_script(version,files,previous,before,pair,change['usb_timeout_seconds'])
            require(run(adapter_command(boot,version),files['ascent_autowifi'],True)=='ADAPTER_READY\n')
            if client:
                for name in CLIENT_TOOLS:
                    require(run(client_upload(boot,version,name),files[name],True)=='CLIENT_TOOL_READY\n')
            secret = 'private/wpa.conf' if client else 'private/hostapd.conf'
            require(run(script,files[secret])=='POLICY_SAVED\n')
            enabled=True
        _,_,current,result = observe(run)
        require(result['enabled'] is enabled and current==(version if enabled else previous))
        if enabled:
            require(result['usb_timeout_seconds']==change['usb_timeout_seconds'])
            require(result['mode'] == change.get('mode','AP'))
        return dict(ok=True,**result)
