"""Verify the host routes only recoverable GPU exits past the failure overlay."""
from pathlib import Path
import re


def test_gpu_exit_logs_without_hiding_the_recovered_browser():
    host = (Path(__file__).resolve().parents[1] / 'src/Ascent.Desktop/MainWindow.xaml.cs').read_text()
    handler = host.split('Browser.CoreWebView2.ProcessFailed +=', 1)[1].split('};', 1)[0]
    assert re.search(r'if \(args.ProcessFailedKind == CoreWebView2ProcessFailedKind\.GpuProcessExited\)\s+return;', handler)
    assert handler.index('WriteLine') < handler.index('return;') < handler.index('ShowStartupError(')
    assert handler.count('return;') == 1
    assert 'Reload(' not in handler
