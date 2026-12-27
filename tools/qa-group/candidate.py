"""Read local files only. No release, signing or store actions."""
import json
import re
import subprocess
from pathlib import Path

from tools.release.versions import release_version, repository_versions


def git(*args):
    return subprocess.check_output(['git', *args], text=True).strip()


def check_notes(locale, text, prefix):
    lines = [line for line in text.splitlines() if line.startswith(prefix)]
    assert lines and all(line[len(prefix):].strip() for line in lines), locale
    assert len(set(lines)) == len(lines), f'{locale}: duplicate bullets'
    if locale != 'Mac':
        assert 0 < len(text) <= 500 and '\n'.join(lines) == text, locale
    # An English map-label claim is distinct from the unsupported History claim.
    for line in text.splitlines():
        if re.search(r'English|英語|영어|영문|英文|英语', line, re.I):
            assert re.search(r'\bmaps?\b|地図|지도|地图', line, re.I), f'{locale}: English names outside maps'
            assert not re.search(r'histor(?:y|ies)|履歴|내역|记录', line, re.I), f'{locale}: English History claim'
    print(f'{locale}: {len(lines)} bullets, {len(text)} characters')


assert not Path('data/development').exists(), 'Development wallets must not be checked out'
parent, = git('show', '-s', '--format=%P', 'HEAD').split()
print(f'Unsigned QA: {git("rev-parse", "HEAD")} / candidate: {parent}')
assert parent == 'f1522cd56e84eb8aaf3cd0aeb709e90039eab26f', 'Unexpected QA parent'
paths = git('diff', '--name-only', parent, 'HEAD').splitlines()
assert paths and all(p == '.github/workflows/qa-group.yml' or p.startswith('tools/qa-group/') for p in paths), paths
assert release_version('2.8.2', repository_versions()) == '2.8.2'
assert json.loads(Path('data/stations/card-stations.lock.json').read_text()) == {
    'repository': 'https://github.com/iebb/card-stations.git',
    'revision': '1aaa33279206807f82a54d2a102259240fdd832b',
}, 'Station revision changed: review against master before proceeding'

base = Path('docs/release-notes')
notes = json.loads((base / '2.8.2.json').read_text())
assert set(notes) == {'en-GB', 'ja', 'ko', 'zh-Hans'}
for key, value in notes.items():
    check_notes(key, value, '• ')
assert not (base / 'android-2.8.2.md').exists(), 'Override masks four-language GitHub notes'
mac = (base / 'macos-2.8.2.md').read_text()
check_notes('Mac', mac, '- ')
assert all(s in mac for s in ('CardBal-2.8.2-macOS.zip', 'SHA256SUMS.txt', 'macOS 13', 'USB', 'CCID', 'Taigong'))
assert re.search(r'ferr(?:y|ies)', mac, re.I) and not re.search(r'iPhone|iPad|Android|TestFlight', mac, re.I)
for text in (mac, notes['en-GB']):
    assert all(word in text.lower() for word in ('shanghai', 'taiyuan', 'route', 'preset'))

credits = Path('docs/licenses/README.md').read_text()
assert any(all(s in line for s in ('Shanghai and Taiyuan', 'Domosekai', 'CC BY 4.0')) for line in credits.splitlines())
source = Path('docs/data/tripreader.md').read_text()
for folder in ('Shanghai', 'Shanxi/Taiyuan'):
    assert 'domosekai/tripreader-data/tree/c5584d6b8d9a39d7162b7b9781134be52db66186/' + folder in source
