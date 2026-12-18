"""Explicit opt-in, receiver-owned AP only. Call through existing authenticated panel owner.
The only input from a human is a passphrase via a protected local pipe, never argv/logs.
Pass a private, trusted directory descriptor. Do not store under an exported settings tree.
"""
import hashlib, hmac, os, re, secrets, stat
from pathlib import Path

SESSION = '/tmp/ascent-netrunner-ap-v1/hostapd.conf'
STARTUP = '/tmp/ascent_hostapd.conf'
CTRL = {SESSION:'/tmp/ascent-netrunner-ap-v1/control/wlan0', STARTUP:'/tmp/var/run/hostapd/wlan0'}
FILE = 'own-ap.secret'

def check(ok):
    if not ok: raise ValueError('Own AP unavailable')

def identity(config, raw, ssid):
    check(config in CTRL and 1<=len(ssid)<=32)
    fields={}
    for row in raw.split(b'\n'):
        k,sep,v=row.partition(b'=')
        if k in (b'interface',b'ssid',b'ssid2',b'wpa_psk',b'wpa_passphrase',b'wpa_psk_file',b'wpa'):
            check(sep and k not in fields)
            fields[k]=v
    check(fields.get(b'interface')==b'wlan0' and fields.get(b'wpa')==b'2')
    check(b'wpa_passphrase' not in fields and b'wpa_psk_file' not in fields)
    if config==SESSION:
        check(b'ssid' not in fields and fields.get(b'ssid2',b'').lower()==ssid.hex().encode())
    else:
        check(b'ssid2' not in fields and fields.get(b'ssid')==ssid)
    psk=fields.get(b'wpa_psk',b'')
    check(re.fullmatch(rb'[a-fA-F0-9]{64}',psk))
    return ssid,bytes.fromhex(psk.decode('ascii'))

def verify(own, secret):
    ssid,expected=own
    check(re.fullmatch(rb'[ -~]{8,63}',secret))
    actual=hashlib.pbkdf2_hmac('sha1',secret,ssid,4096,32)
    check(hmac.compare_digest(actual,expected))

def private(fd):
    meta=os.fstat(fd)
    check(stat.S_ISDIR(meta.st_mode) and meta.st_uid==os.geteuid() and not meta.st_mode & 0o077)

def forget(fd):
    private(fd)
    try: os.unlink(FILE, dir_fd=fd)
    except FileNotFoundError: pass
    os.fsync(fd)

def remember(fd, active, secret):
    """Explicit save. active() must return (owner PID+generation, identity(...)) on ENABLED owned AP only."""
    private(fd)
    before=active()
    verify(before[1], secret)
    tmp='.save-'+secrets.token_hex(12)
    out=os.open(tmp,os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_WRONLY,0o600,dir_fd=fd)
    try:
        with os.fdopen(out,'wb') as f:
            f.write(secret)
            f.flush()
            os.fsync(f.fileno())
        check(active()==before)
        os.replace(tmp,FILE,src_dir_fd=fd,dst_dir_fd=fd)
        os.fsync(fd)
    finally:
        try: os.unlink(tmp,dir_fd=fd)
        except FileNotFoundError: pass

def reveal(fd,active):
    """Call only for explicit on-panel reveal. Operations must serialize with forget()."""
    private(fd)
    before=active()
    with os.fdopen(os.open(FILE,os.O_RDONLY|os.O_NONBLOCK|os.O_NOFOLLOW,dir_fd=fd),'rb') as f:
        st=os.fstat(f.fileno())
        check(stat.S_ISREG(st.st_mode) and st.st_uid==os.geteuid() and not st.st_mode&0o077 and st.st_nlink==1)
        secret=f.read(64)
    verify(before[1],secret)
    check(before==active())
    return secret
