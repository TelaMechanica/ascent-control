"""Max 19.2.17 user setting transaction. Never write board or RF configuration."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile

from panel_actions import read_file
import panel_station as station
from panel_quality import UI_SHA256

FACT=Path('/factory/fact_env.json')
BOOT=Path('/proc/sys/kernel/random/boot_id')
REBOOT=Path('/etc/sys_reboot.sh')
STATE=Path('/usrdata/ascent/panel-settings')
PIN='ae7a1ddcd2125cd9ffe44b7cad41985a31e2b0878ea3062672e157c9b1d19a92'
BOARDS={160:'bb_config_gnd_cx424_v11.json',48:'bb_config_gnd_cx420_6500.json'}

def sha(raw): return hashlib.sha256(raw).hexdigest()
def require(ok, why):
    if not ok: raise ValueError(why)
def pairs(items):
    obj=dict(items)
    require(len(obj)==len(items),'duplicate key')
    return obj
def invalid(_): raise ValueError('nonfinite')
def parse(raw):
    return json.loads(raw.decode('utf-8'), object_pairs_hook=pairs, parse_constant=invalid)
def current(doc):
    bb=doc['stSetBase']['bb_stb']
    role=doc['stSetDev']['cur_mode']
    require(type(bb) is int and bb in (0,7),'unsupported profile')
    require(type(role) is int and role in (0,2,3),'unknown role')
    return role
def patch(raw, target):
    doc=parse(raw)
    old=current(doc)
    require(type(target) is int and target in (0,2) and (old==0)!=(target==0),'invalid transition')
    matches=list(re.finditer(rb'"cur_mode"\s*:\s*([023])(?=\s*[,}])',raw))
    require(len(matches)==1 and int(matches[0][1])==old,'ambiguous role')
    a,b=matches[0].span(1)
    changed=raw[:a]+str(target).encode()+raw[b:]
    doc['stSetDev']['cur_mode']=target
    require(parse(changed)==doc,'unrelated edit')
    return changed


def active():
    role=current(parse(read_file(FACT,1048576)))
    selected=read_file('/tmp/bb_cfg_path',256)
    allowed=[('/usr/lib/firmware/'+v+'\n').encode() for v in BOARDS.values()]
    require(selected in allowed,'unrecognized board')
    configured=parse(read_file(selected.strip(),1048576))['baseband']['basic']['dev']['relay']
    require(configured is (role!=0),'saved and active modes differ')
    return str(role)


def check_profile():
    proc,digest=station.Ground()._profile()
    require(digest==station.MAX_19_2_17_GROUND_SHA256,'unverified Ground')
    args=(proc[0].parent/'cmdline').read_bytes().split(b'\0')
    def number(key):
        require(args.count(key)==1,'ambiguous board')
        return int(args[args.index(key)+1])
    require(number(b'--board_type')==485 and number(b'--subtype')==1,'unsupported device')
    expected='/usr/lib/firmware/'+BOARDS[number(b'--rf_board')]+'\n'
    require(read_file('/tmp/bb_cfg_path',256)==expected.encode(),'board mismatch')
    require(sha(read_file(REBOOT,4096))==PIN,'unknown restart')
    with open('/ar8030soc/GlassesUI','rb') as f:
        require(hashlib.file_digest(f,'sha256').hexdigest()==UI_SHA256,'unknown display')
    require(station.read_ground_status()==(None,0),'disconnect aircraft')


def publish(path,data,mode=0o600,expected=None):
    fd,tmp=tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd,'wb') as f:
            os.fchmod(fd,mode)
            f.write(data)
            f.flush()
            os.fsync(fd)
        if expected is not None:
            require(read_file(path,1048576)==expected,'concurrent settings change')
        os.replace(tmp,path)
        directory=os.open(path.parent,os.O_DIRECTORY|os.O_NOFOLLOW)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        Path(tmp).unlink(missing_ok=True)


def reconcile():
    pending=STATE/'mode-pending'
    if not pending.exists():
        return
    doc=parse(read_file(pending,4096))
    if doc['boot']==BOOT.read_text().strip():
        return
    backup=read_file(STATE/'mode-backup',1048576)
    require(sha(backup)==doc['original'] and sha(patch(backup,doc['target']))==doc['expected'],
            'recovery mismatch')
    doc['verified']=active()==str(doc['target'])
    doc['observed_boot']=BOOT.read_text().strip()
    publish(STATE/'mode-result',json.dumps(doc).encode())
    if doc['verified']:
        pending.unlink()


def change(value, before, boot):
    """Called only for a reviewed, confirmed offer. No repeat after power loss."""
    require(value in ('0','2') and before!=value,'invalid request')
    STATE.mkdir(mode=0o700,exist_ok=True)
    info=STATE.lstat()
    require(STATE.resolve()==STATE and stat.S_ISDIR(info.st_mode)
            and info.st_uid==os.geteuid() and not info.st_mode&0o077,'unsafe settings')
    with (STATE/'mode.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        pending=STATE/'mode-pending'
        require(not os.path.lexists(pending),'check previous change')
        check_profile()
        original=read_file(FACT,1048576)
        meta=FACT.lstat()
        require(meta.st_nlink==1 and meta.st_gid==os.getegid() and FACT.resolve()==FACT,
                'unexpected settings owner')
        require(str(current(parse(original)))==before and active()==before,'changed mode')
        candidate=patch(original,int(value))
        publish(STATE/'mode-backup',original)
        require(read_file(STATE/'mode-backup',1048576)==original,'backup failure')
        require(BOOT.read_text().strip()==boot and station.read_ground_status()==(None,0),
                'receiver changed')
        publish(pending,json.dumps(dict(boot=boot,target=int(value),original=sha(original),
                                        expected=sha(candidate))).encode())
        publish(FACT,candidate,stat.S_IMODE(meta.st_mode),original)
        try:
            require(read_file(FACT,1048576)==candidate and sha(read_file(REBOOT,4096))==PIN
                    and station.read_ground_status()==(None,0),'verification failed')
            subprocess.run([str(REBOOT)],check=True,timeout=8)
        except (ValueError,OSError,subprocess.CalledProcessError):
            if BOOT.read_text().strip()==boot and read_file(FACT,1048576)==candidate:
                publish(FACT,original,stat.S_IMODE(meta.st_mode),candidate)
                pending.unlink()
            raise
