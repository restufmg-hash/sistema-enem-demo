"""Offline compatibility checks; browser validation uses the Maestri portal."""
from html.parser import HTMLParser
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
DESTINATION = "https://sistema-enem-restufmg.onrender.com/"


class Page(HTMLParser):
    def __init__(self, source):
        super().__init__()
        self.tags = []
        self.feed(source)

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))


class RedirectContract(unittest.TestCase):
    def test_all_historical_html_addresses_and_missing_page_remain_available(self):
        expected = {'index.html', 'questao.html', '404.html'}
        expected.update(f'enem2024-q{n:03}.html' for n in range(91, 124))
        expected.update(f'enem2025-q{n:03}.html' for n in range(6, 19))
        expected.update(f'enem2025-q{n:03}-{language}.html'
                        for n in range(1, 6) for language in ('en', 'es'))
        self.assertEqual({p.name for p in ROOT.glob('*.html')}, expected)

    def test_every_page_redirects_to_the_fixed_https_app_without_scripts_or_forms(self):
        for path in ROOT.glob('*.html'):
            with self.subTest(page=path.name):
                page = Page(path.read_text(encoding='utf-8'))
                metas = [attrs for tag, attrs in page.tags if tag == 'meta']
                self.assertEqual([m['content'] for m in metas
                                  if m.get('http-equiv') == 'refresh'],
                                 ['0; url=' + DESTINATION])
                self.assertIn({'name': 'referrer', 'content': 'no-referrer'}, metas)
                self.assertIn({'name': 'robots', 'content': 'noindex, follow'}, metas)
                self.assertIn(('link', {'rel': 'canonical', 'href': DESTINATION}), page.tags)
                links = [attrs for tag, attrs in page.tags if tag == 'a']
                self.assertEqual(links, [{'href': DESTINATION, 'referrerpolicy': 'no-referrer'}])
                self.assertFalse({'script', 'form', 'input', 'iframe', 'img'} &
                                 {tag for tag, _ in page.tags})

    def test_local_reader_and_browser_dependencies_are_retired(self):
        self.assertFalse((ROOT / 'leitura.js').exists())
        self.assertFalse((ROOT / 'requirements-dev.txt').exists())
        workflow = (ROOT / '.github/workflows/demo-regression.yml').read_text(encoding='utf-8')
        self.assertNotIn('pip install', workflow)
        self.assertNotIn('playwright', workflow)
        self.assertIn('python -m unittest discover', workflow)


if __name__ == '__main__':
    unittest.main()
