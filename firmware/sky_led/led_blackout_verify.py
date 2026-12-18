"""Execute the stock and patched ARM instructions. All hardware boundaries are modeled."""
from pathlib import Path
import struct
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'mode_a'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import fextent as FE
from emu import Emu, SENTINEL, STACK_TOP
from unicorn.arm_const import (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R4,
    UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_R8,
    UC_ARM_REG_R9, UC_ARM_REG_R10, UC_ARM_REG_R11, UC_ARM_REG_SP, UC_ARM_REG_PC)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def verify_app(stock, patched, hook):
    original, new = FE.Image(stock), FE.Image(patched)
    checks = []
    led = original.syms['fpv_led_ctl'][0]
    project_addr = original.syms['fpv_sys_get_prj_type'][0] & ~1
    context_addr = original.syms['get_fpv_gctx'][0] & ~1

    def machine(image, seconds, project, clock_error=False, nanos=0):
        class ClockMachine(Emu):
            def _libc(self, name):
                if name == "__clock_gettime64":
                    return clock(self)
                return super()._libc(name)
        e = ClockMachine(image.path, image.plt)
        e.gpio = []
        def clock(e):
            require(e.reg(UC_ARM_REG_R0) == 1, 'Clock must be monotonic')
            require(e.reg(UC_ARM_REG_SP) % 8 == 0, 'Unaligned clock call')
            e.mu.mem_write(e.reg(UC_ARM_REG_R1), struct.pack('<qQ', seconds, nanos))
            return -1 if clock_error else 0
        e.stubs[0x59dec] = clock
        e.stubs[project_addr] = lambda e: project
        def gpio(e):
            require(e.reg(UC_ARM_REG_SP) % 8 == 0, 'Unaligned GPIO call')
            e.gpio.append((e.reg(UC_ARM_REG_R0), e.reg(UC_ARM_REG_R1)))
            return 0
        e.stubs[0x609dc] = gpio
        return e

    preserved = (UC_ARM_REG_R4, UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7,
                 UC_ARM_REG_R8, UC_ARM_REG_R9, UC_ARM_REG_R10, UC_ARM_REG_R11)
    for project in (0, 5, 8, 9):
        pin = 11 if project == 8 else 8
        for seconds,nanos in ((0,0),(1,0),(59,999999999),(60,0),(61,0),
                              (3600,0),(2**32+5,0)):
            for channel in (0,1,2):
                for value in (0,1,2,0xffffffff):
                    old = machine(original, seconds, project)
                    e = machine(new, seconds, project, nanos=nanos)
                    for i,r in enumerate(preserved):
                        e.mu.reg_write(r, 0x10200000+i)
                    expected_return = old.call(led,channel,value)
                    actual_return = e.call(led,channel,value)
                    expected = old.gpio if seconds < 60 else (
                        [(63 if channel == 0 else pin, 0)] if channel < 2 else [])
                    require(e.gpio == expected, 'LED request escaped blackout or altered pre-deadline behavior')
                    require(actual_return == expected_return, 'LED return value changed')
                    require(all(e.reg(r) == 0x10200000+i for i,r in enumerate(preserved)),
                            'Callee-saved register changed')
                    require(e.reg(UC_ARM_REG_PC) == SENTINEL, 'LED function did not return')
                    require(e.reg(UC_ARM_REG_SP) == STACK_TOP-0x1000, 'LED stack not restored')
                    checks.append({'project':project,'seconds':seconds,'ns':nanos,
                                   'channel':channel,'request':value,'gpio':e.gpio})
        # Call the actual patched callback entry/call site, then stop after its
        # original get_context returns. This proves periodic extinguishing.
        for seconds in (59,60,3600):
            e = machine(new, seconds, project)
            e.stubs[context_addr] = lambda e: 0x12345678
            e.call(0x6104c, stop={0x61052})
            require(e.reg(UC_ARM_REG_PC) == 0x61052 and e.reg(UC_ARM_REG_R0) == 0x12345678,
                    'Original callback continuation changed')
            require(e.gpio == ([] if seconds < 60 else [(63,0),(pin,0)]),
                    'Steady LED not extinguished by timer')
            checks.append({'timer':True,'project':project,'seconds':seconds,'gpio':e.gpio})
        # A transient clock error cannot restore illumination after blackout.
        e = machine(new, 0, project, clock_error=True)
        e.call(led,1,0)
        require(e.gpio == [(pin,0)], 'Clock failure relit an LED')
        checks.append({'clock_failure':'dark','project':project})
    # Test the stock GPIO writer itself, rather than assume API polarity:
    # capture its exact value string for both levels.
    for value in (0,1):
        class Writer(Emu):
            def _libc(self, name):
                if name == 'open':
                    return 7
                if name == 'write':
                    self.written = bytes(self.mu.mem_read(self.reg(UC_ARM_REG_R1),1))
                    return 1
                if name == 'close':
                    return 0
                return super()._libc(name)
        e = Writer(original.path,original.plt)
        e.call(0x609dc,63,value)
        require(e.written == str(value).encode(), 'Stock GPIO level encoding differs')
    return checks
