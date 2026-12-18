"""Entry point of the AC+ private receiver service."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from panel_startup import start
from panel_mode import BOOT

def run():
    root=Path('/usrdata/ascent/panel-service-v1')
    pins=(Path(__file__).parent/'approved').read_text().splitlines()
    if len(pins)!=1:
        raise ValueError('Missing image approval')
    selection=root/'selected'
    def selected():
        if not selection.is_file() or selection.is_symlink():
            return None
        profile,factory=selection.read_text().strip().split()
        return BOOT.read_text().strip(),profile,'C01',factory,pins[0]
    start(selected, frozenset(('C01',v,pins[0]) for v in ('1.18.4','1.18.5')))

if __name__=='__main__':
    run()
