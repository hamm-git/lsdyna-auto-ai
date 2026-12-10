import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools import lspp_preview


class PreviewTests(unittest.TestCase):
    def test_preview_cache_is_bound_to_the_exact_snapshot(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);deck=root/'model.k';deck.write_bytes(b'*KEYWORD\n*END\n')
            exe=root/'lsprepost.exe';exe.write_bytes(b'fixture')
            sha=hashlib.sha256(deck.read_bytes()).hexdigest()
            def run(*args, **kwargs):
                cwd=Path(kwargs['cwd'])
                (cwd/'preview.png').write_bytes(b'\x89PNG\r\n\x1a\nfixture')
                (cwd/'lspost.msg').write_text('Finished reading model',encoding='utf-8')
                return type('Result',(),{'returncode':0})()
            with patch.object(lspp_preview.subprocess,'run',side_effect=run) as process:
                image=lspp_preview.model_image(deck,sha,exe,root/'cache')
                self.assertTrue(image.is_file())
                self.assertEqual(lspp_preview.model_image(deck,sha,exe,root/'cache'),image)
                self.assertEqual(process.call_count,1)
                deck.write_bytes(b'changed')
                with self.assertRaisesRegex(ValueError,'不一致'):
                    lspp_preview.model_image(deck,sha,exe,root/'cache')

    def test_missing_or_failed_renderer_never_returns_an_image(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);deck=root/'a.k';deck.write_bytes(b'deck')
            sha=hashlib.sha256(deck.read_bytes()).hexdigest()
            with self.assertRaisesRegex(ValueError,'未找到'):
                lspp_preview.model_image(deck,sha,root/'missing.exe',root)
            exe=root/'lspp.exe';exe.write_bytes(b'exe')
            with patch.object(lspp_preview.subprocess,'run',return_value=type('R',(),{'returncode':1})()):
                with self.assertRaisesRegex(ValueError,'未能生成'):
                    lspp_preview.model_image(deck,sha,exe,root)


if __name__=='__main__':unittest.main()
