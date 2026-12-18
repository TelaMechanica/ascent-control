#!/usr/bin/env python3
"""Offline, exact-stock Sky 19.2.14 LED blackout candidate. Never contacts devices."""
from pathlib import Path
import argparse
import copy
import json
import struct
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'mode_a'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import mode_a_build as M
import ubifs_inventory as INV
import fextent as FE
from arm_tools import tool

DONOR_SHA = 'f166927ff1e0090666236f6003bdd306961304e7dec606d347a63d3894fbd7d0'
APP_SHA = '8aef873e2a3f9893ae6462c4daa9e5700c1deb53d2a92c6d6066b9c415213ece'
LED = 0x60cdc
TIMER_CALL = 0x6104e
GAP_OFF, GAP_VA, GAP_END = 0x251eb4, 0x261eb4, 0x252294

ASM = r'''
.syntax unified
.cpu cortex-a7
.thumb
.section .text
.global led_gate, timer_gate, expired, force_off
.thumb_func
expired:
    push {r4, lr}
    sub sp, sp, #16
    movs r0, #1             /* CLOCK_MONOTONIC: time since boot, not app start */
    mov r1, sp              /* musl time64 timespec: s64 seconds, s64 ns */
    blx clock64
    cmp r0, #0
    bne is_expired
    ldr r1, [sp, #4]
    cmp r1, #0
    bne is_expired
    ldr r1, [sp]
    cmp r1, #60
    bhs is_expired
clock_failed:
    movs r0, #0
    b clock_done
is_expired:
    movs r0, #1
clock_done:
    add sp, sp, #16
    pop {r4, pc}
.thumb_func
led_gate:
    push {r0-r3, r12, lr}
    bl expired
    cmp r0, #0
    pop {r0-r3, r12, lr}
    beq led_normal
    movs r1, #0             /* MAX HF operator evidence: high lights the status LED */
led_normal:
    push {r3, r4, r5, lr}   /* replay displaced entry instructions */
    mov r4, r0
    b.w led_resume
.thumb_func
force_off:
    push {r4, lr}
    bl project_type
    cmp r0, #8
    ite eq
    moveq r4, #11
    movne r4, #8
    movs r0, #63
    movs r1, #0
    bl gpio_write
    mov r0, r4
    movs r1, #0
    bl gpio_write
    pop {r4, pc}
.thumb_func
timer_gate:
    push {r0-r3, r12, lr}
    bl expired
    cbz r0, timer_normal
    bl force_off           /* extinguish even a steady LED with no new requests */
timer_normal:
    pop {r0-r3, r12, lr}
    b.w get_context        /* preserve original callback and all state updates */
'''


def assemble(work, source, base, symbols):
    asm, obj, elf, raw = (work / ('hook' + x) for x in ('.s', '.o', '.elf', '.bin'))
    header = '.syntax unified\n.thumb\n' + ''.join(f'.thumb_set {n}, {v & ~1:#x}\n' for n,v in symbols.items() if v & 1)
    asm.write_text(header + source)
    subprocess.run([tool('as'), '-mthumb', '-o', str(obj), str(asm)], check=True)
    subprocess.run([tool('ld'), '-Ttext', hex(base), '-e', hex(base),
                    *[f'--defsym={n}={hex(v)}' for n, v in symbols.items() if not v & 1],
                    '-o', str(elf), str(obj)], check=True)
    subprocess.run([tool('objcopy'), '-O', 'binary', '-j', '.text', str(elf), str(raw)], check=True)
    return raw.read_bytes()


def patch_app(stock, work):
    if not (M.sha(stock.read_bytes()) == APP_SHA):
        raise ValueError('unexpected application')
    x = FE.Image(stock)
    if not (x.syms['fpv_led_ctl'][0] & ~1 == LED):
        raise ValueError('Firmware patch boundary differs')
    if not (x.data[x.off(LED):x.off(LED) + 4] == bytes.fromhex('38b50446')):
        raise ValueError('Firmware patch boundary differs')
    if not (x.data[x.off(TIMER_CALL):x.off(TIMER_CALL) + 4] == bytes.fromhex('01f09ffc')):
        raise ValueError('Firmware patch boundary differs')
    if not (not any(x.data[GAP_OFF:GAP_END])):
        raise ValueError('code gap is occupied')
    for s in x.elf.iter_sections():
        if not (not (s['sh_size'] and s['sh_type'] != 'SHT_NOBITS' and (s['sh_offset'] < GAP_END) and (s['sh_offset'] + s['sh_size'] > GAP_OFF))):
            raise ValueError('Firmware patch boundary differs')
    targets = {'clock64': 0x59dec, 'project_type': 0x5aaa1,
               'gpio_write': 0x609dd, 'led_resume': LED+5, 'get_context': 0x62991}
    code = assemble(work, ASM, GAP_VA, targets)
    from elftools.elf.elffile import ELFFile
    with (work / 'hook.elf').open('rb') as stream:
        hook_symbols = {s.name: s['st_value'] for s in ELFFile(stream).get_section_by_name('.symtab').iter_symbols()}
    if not (len(code) <= GAP_END - GAP_OFF):
        raise ValueError('Firmware patch boundary differs')
    out = bytearray(x.data)
    out[GAP_OFF:GAP_OFF+len(code)] = code
    patches = []
    for name, site, instruction in [('led_gate', LED, 'b.w'), ('timer_gate', TIMER_CALL, 'bl')]:
        target = hook_symbols[name]
        sub = work / name
        sub.mkdir()
        enc = assemble(sub, f'.syntax unified\n.thumb\n.text\n{instruction} target\n',
                       site, {'target': target})
        if not (len(enc) == 4):
            raise ValueError('Firmware patch boundary differs')
        off = x.off(site)
        patches.append({'site': hex(site), 'before': out[off:off+4].hex(), 'after': enc.hex()})
        out[off:off+4] = enc
    # Extend only the existing read/execute segment into verified unused padding.
    ph = x.elf['e_phoff']
    for i, s in enumerate(x.elf.iter_segments()):
        if s['p_type'] == 'PT_LOAD' and s['p_offset'] == 0:
            if not (s['p_filesz'] == s['p_memsz'] == GAP_OFF):
                raise ValueError('Firmware patch boundary differs')
            struct.pack_into('<II', out, ph+i*x.elf['e_phentsize']+16,
                             GAP_OFF+len(code), GAP_OFF+len(code))
            ph_span = (ph+i*x.elf['e_phentsize']+16, ph+i*x.elf['e_phentsize']+24)
            break
    else:
        raise AssertionError('missing RX segment')
    spans = [(x.off(LED), x.off(LED)+4), (x.off(TIMER_CALL), x.off(TIMER_CALL)+4),
             (GAP_OFF, GAP_OFF+len(code)), ph_span]
    changed = [i for i,(a,b) in enumerate(zip(x.data,out)) if a != b]
    if not (all((any((lo <= i < hi for lo, hi in spans)) for i in changed))):
        raise ValueError('Firmware patch boundary differs')
    path = work / 'blackout_ar_ldyhs_sky.elf'
    path.write_bytes(out)
    return path, {'stock_sha256': APP_SHA, 'patched_sha256': M.sha(out),
                  'patches': patches, 'code_bytes': len(code), 'changed_bytes': len(changed),
                  'allowed_file_spans': spans}


def build(donor, work, mkfs, output, report_path, verifier, policy):
    if work.exists():
        raise ValueError('Use a fresh build directory')
    if output.exists() or report_path.exists():
        raise ValueError('Build output already exists')
    if policy not in ('normal', 'blackout_60s'):
        raise ValueError('Unknown LED policy')
    data = donor.read_bytes()
    if M.sha(data) != DONOR_SHA:
        raise ValueError('Only exact stock Sky 19.2.14 is supported')
    work.mkdir(parents=True)
    T,_ = M.load_verifier(str(verifier))
    # Keep a private immutable donor donor_copy: all stages use these checked bytes.
    donor_copy = work / 'donor.img'
    donor_copy.write_bytes(data)
    stock_inv = INV.inventory(M.volume_of(T, data, 5)[0], with_content=True)
    stock = work / 'stock_ar_ldyhs_sky.elf'
    stock.write_bytes(stock_inv['entries']['/fpv/ar_ldyhs_sky']['content'])
    noop = work / 'noop'
    gate1 = M.gate1(donor_copy, noop, mkfs, str(verifier), work / 'noop.img')
    (work / 'gate1.json').write_text(json.dumps(gate1, indent=2))
    patch_report, checks, meta = None, [], None
    if policy == 'normal':
        image = data
    else:
        app, patch_report = patch_app(stock, work)
        from led_blackout_verify import verify_app
        checks = verify_app(stock, app, work / 'hook.elf')
        inv = copy.deepcopy(stock_inv)
        r = inv['entries']['/fpv/ar_ldyhs_sky']
        r['content'] = app.read_bytes()
        r['size'],r['sha256'] = len(r['content']),M.sha(r['content'])
        fswork = work / 'blackout_fs'
        fswork.mkdir()
        component,meta = M._regen_fs_component(T,data,5,inv,fswork,mkfs)
        image = M.assemble_asw(T,data,{5:component})
        final_inv = INV.inventory(M.volume_of(T,image,5)[0],with_content=True)
        if M.compare_inventories(inv,final_inv):
            raise ValueError('Output inventory differs from the declared LED change')
    # Verify the final bytes before making an image available to AC+.
    structural = T.verify(image, donor=T.characterize(donor_copy))
    M.check_asw_seal(image)
    final_inv = INV.inventory(M.volume_of(T,image,5)[0],with_content=True)
    delta = M.compare_inventories(stock_inv,final_inv)
    if policy == 'normal':
        if image != data or delta:
            raise ValueError('Normal LED mode changed stock bytes')
    elif len(delta) != 1 or '/fpv/ar_ldyhs_sky' not in delta[0]:
        raise ValueError('Unexpected firmware semantic delta')
    M.check_window(M.volume_of(T,image,5)[0],5)
    da,na = T.parse_asw(data),T.parse_asw(image)
    for cid in [c['id'] for c in da['components'] if c['id'] != 5]:
        a=next(c for c in da['components'] if c['id']==cid)
        b=next(c for c in na['components'] if c['id']==cid)
        if a['sha256'] != b['sha256']:
            raise ValueError('Unexpected change outside the application filesystem')
    report = {'gate': 'sky_led_policy_v1', 'PASS': True, 'hardware': 'NOT TESTED',
              'hardware_qualified': False, 'donor_sha256':DONOR_SHA,
              'image_sha256':M.sha(image),'image_bytes':len(image),
              'image':{'sha256':M.sha(image),'bytes':len(image)},'patch':patch_report,
              'arm_checks':checks,'semantic_delta':delta,'filesystem':meta,
              'structure':structural,'options':{'led_policy':policy},
              'timeout_seconds':60 if policy == 'blackout_60s' else None,
              'clock':'CLOCK_MONOTONIC since kernel boot',
              'off_gpio_level':0, 'callback_interval_ms':100,
              'scope':'Application status LEDs; bootloader, updater, crashes and hardware power LEDs are outside this policy.'}
    # Exclusive creation preserves all prior output/evidence.
    with report_path.open('x', encoding='utf-8') as stream:
        json.dump(report,stream,indent=2)
    with output.open('xb') as stream:
        stream.write(image)
    print(json.dumps({'pass':True,'image_sha256':M.sha(image),'arm_checks':len(checks)}))


if __name__ == '__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('donor',type=Path)
    p.add_argument('--work',type=Path,required=True)
    p.add_argument('--out',type=Path,required=True)
    p.add_argument('--report',type=Path,required=True)
    p.add_argument('--verifier',type=Path,required=True)
    p.add_argument('--led-policy',choices=('normal','blackout_60s'),required=True)
    p.add_argument('--mkfs',type=Path,required=True)
    a=p.parse_args()
    build(a.donor.resolve(),a.work.resolve(),a.mkfs.resolve(),a.out.resolve(),
          a.report.resolve(),a.verifier.resolve(),a.led_policy)
