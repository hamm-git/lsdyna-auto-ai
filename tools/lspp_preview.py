"""Generate a cached static model image with the local LS-PrePost installation."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading

_render_lock = threading.Lock()


def model_image(deck, expected_sha, executable, cache_dir):
    deck, executable, cache_dir = Path(deck), Path(executable), Path(cache_dir)
    if not executable.is_file():
        raise ValueError('未找到 LS-PrePost。')
    if not isinstance(expected_sha, str) or len(expected_sha) != 64 or any(c not in '0123456789abcdef' for c in expected_sha):
        raise ValueError('模型快照校验信息无效。')
    cache = cache_dir / ('lspp-model-' + expected_sha + '.png')
    with _render_lock:
        if cache.is_file() and cache.stat().st_size > 8:
            digest = hashlib.sha256()
            with deck.open('rb') as source:
                for block in iter(lambda: source.read(1024 * 1024), b''):
                    digest.update(block)
            if digest.hexdigest() != expected_sha:
                raise ValueError('模型快照与任务记录不一致，未使用缓存预览。')
            return cache
        with tempfile.TemporaryDirectory(prefix='workbench-lspp-') as scratch:
            tmp = Path(scratch)
            # The deck has already been flattened and archived by the workbench.
            # A fixed ASCII filename also avoids non-ASCII command-file path issues.
            digest = hashlib.sha256()
            with deck.open('rb') as src, (tmp / 'model.k').open('wb') as dst:
                for block in iter(lambda: src.read(1024 * 1024), b''):
                    digest.update(block)
                    dst.write(block)
            if digest.hexdigest() != expected_sha:
                raise ValueError('模型快照与任务记录不一致，未生成预览。')
            (tmp / 'preview.cfile').write_text(
                'open keyword "model.k"\nrx 25\nry 35\nac\n'
                'print png "preview.png" LANDSCAPE nogamma VEC Letter dpi 120 enlisted "OGL1x1"\nexit\n',
                encoding='ascii')
            flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
            try:
                result = subprocess.run([str(executable), 'c=preview.cfile', '-nographics'], cwd=tmp,
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                        timeout=180, creationflags=flags)
            except subprocess.TimeoutExpired as exc:
                raise ValueError('LS-PrePost 模型预览生成超时，请用按钮打开完整模型。') from exc
            output = tmp / 'preview.png'
            log = (tmp / 'lspost.msg').read_text(errors='replace') if (tmp / 'lspost.msg').exists() else ''
            if result.returncode != 0 or not output.is_file() or output.stat().st_size <= 8 or 'Finished reading model' not in log:
                raise ValueError('LS-PrePost 未能生成模型预览，请用按钮打开完整模型。')
            if output.read_bytes()[:8] != b'\x89PNG\r\n\x1a\n':
                raise ValueError('LS-PrePost 预览图片无效。')
            cache_dir.mkdir(parents=True, exist_ok=True)
            pending = cache.with_suffix('.tmp')
            shutil.copyfile(output, pending)
            os.replace(pending, cache)
            return cache
