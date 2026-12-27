"""CI-only checks on generated data and the exact bytes packaged for each client."""
import hashlib
import json
import sqlite3
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from contextlib import closing
from pathlib import Path

from tools.maintenance.stations.tunion_bus_routes import OUTPUT, render, snapshot
from tools.paths import CSV_LOCK, IOS_RESOURCES, PORTABLE_OUTPUT
from tools.stations.build import ios_asset_names, platform_asset_names


ANDROID = Path('android/app/build')
DATABASE = 'cardbal_transit.sqlite'
FERRIES = {
    '200030300106': ('2900050500000119', '公平路渡口'),
    '200030300244': ('2900050600000119', '泰同栈渡口'),
    '200030300248': ('2900050600000119', '泰同栈渡口'),
}


def check_catalog(portable, routes):
    pin = json.loads(CSV_LOCK.read_text())['revision']
    csv = json.loads((portable / 'card-stations-manifest.json').read_text())
    assert csv['revision'] == pin and not csv['local_changes'], 'Unexpected station checkout'
    for name, digest in csv['outputs'].items():
        assert hashlib.sha256((portable / name).read_bytes()).hexdigest() == digest, name
    stops = json.loads((portable / 'TUnionLineStations.json').read_text())
    keys = {city + code for city, code, _ in (row.split('\t') for row in routes.decode().splitlines())}
    assert len(keys) == 509
    assert not keys.intersection(code[:8] for code in stops), 'Route overlaps a station prefix'
    assert not any(key.startswith(code) for code in stops if len(code) < 8 for key in keys)

    # Compare the actual logical rows, not SQLite file timestamps or platform-specific headers.
    # This also protects the newer Korean aliases and corrected station coordinates, not just counts.
    with tempfile.TemporaryDirectory() as temp, closing(sqlite3.connect(
            (portable / DATABASE).resolve().as_uri() + '?mode=ro', uri=True)) as db:
        reviewed = Path(temp) / 'reviewed.sqlite'
        with reviewed.open('wb') as out:
            subprocess.run(['git', 'show', f'HEAD^:ios/CardBal/Resources/{DATABASE}'], stdout=out, check=True)
        db.execute('ATTACH DATABASE ? AS reviewed', (reviewed.as_uri() + '?mode=ro',))
        assert db.execute('PRAGMA main.quick_check').fetchall() == [('ok',)]
        for table in ('stations', 'station_identifiers', 'station_names', 'station_line_stops',
                      'cityunion_terminal_prefixes', 'tunion_terminal_stations'):
            for a, b in [('main', 'reviewed'), ('reviewed', 'main')]:
                diff = f'SELECT * FROM {a}.{table} EXCEPT SELECT * FROM {b}.{table} LIMIT 1'
                assert db.execute(diff).fetchone() is None, f'{table}: {a} differs from {b}'
        assert db.execute("SELECT revision, sha256 FROM sources WHERE id='sources.card-stations'").fetchone() == (
            pin, csv['source_sha256'])
        assert db.execute("SELECT 1 FROM sources WHERE id LIKE 'sources.cn.tripreader.%' "
                          "AND revision='c5584d6b8d9a39d7162b7b9781134be52db66186' AND license='CC-BY-4.0'").fetchone()
        assert dict(db.execute("SELECT code, lookup_name FROM station_identifiers "
                               "WHERE namespace='cn.tunion.station_key' AND event_kind='any'")) == stops
        labels = dict(db.execute("SELECT language_code, COUNT(*) FROM station_names n JOIN stations s ON s.id=n.station_id "
                                 "WHERE s.country_code='CN' GROUP BY language_code"))
        assert all(labels[lang] for lang in ('en', 'ja', 'zh-Hant'))
        # Like the previous Shanghai fixture, but check current rows directly rather than
        # treating unknown manifest versions as the older 614-prefix maintenance snapshot.
        rows = db.execute("""
            SELECT t.terminal_prefix, t.station_key, t.station_name, t.source_json, i.station_id, j.station_id
            FROM cityunion_terminal_prefixes t
            LEFT JOIN station_identifiers i ON i.namespace='cn.cityunion.terminal_prefix' AND i.code=t.terminal_prefix
            LEFT JOIN station_identifiers j ON j.namespace='cn.tunion.station_key' AND j.code=t.station_key
            WHERE t.city_id='2000'
        """).fetchall()
        assert len(rows) == 617 and sum(row[1] is not None for row in rows) == 580
        links = {}
        for prefix, key, name, provenance, cu, tu in rows:
            assert json.loads(provenance) == {} and cu == tu, prefix
            if key is not None:
                assert key.startswith('2900') and tu is not None, prefix
            links[prefix] = (key, name)
        assert links['2000110111'] == ('290000010011', '莘庄')
        for prefix, (key, name) in FERRIES.items():
            assert links[prefix] == (key, name) and stops[key] == name, prefix
    print(f'card-stations {pin}: {len(stops)} T-Union keys, map labels {labels}; reviewed station rows unchanged; '
          '617 Shanghai prefixes, 580 safe links including three ferry terminals; 509 collision-free bus codes')


def check_jvm():
    required = {'CardBalNfcReaderOrderTest', 'JapaneseGateHistoryTest', 'ChineseHistoryMergeTest',
                'TUnionTravelRecordTest', 'TUnionBusRoutesTest', 'CardFacePickerTest', 'CatalogSnapshotTest'}
    for variant in ('Debug', 'Release', 'MinifiedCheck'):
        task = f'test{variant}UnitTest'
        suites = [ET.parse(p).getroot() for p in (ANDROID / 'test-results' / task).glob('TEST-*.xml')]
        ran = {s.attrib['name'].split('.')[-1] for s in suites if int(s.attrib['tests']) > 0}
        assert required <= ran, f'{task}: missing {required - ran}'
        tests = sum(int(s.attrib['tests']) for s in suites)
        failed = sum(int(s.get(key, 0)) for s in suites for key in ('skipped', 'errors', 'failures'))
        assert not failed and tests >= 299, f'{task}: incomplete, skipped or failed cases'
        print(f'{task}: {tests} passed, none skipped, reader + picker + travel suites present')


def check_apks(portable, routes):
    assets = ANDROID / 'generated/stationAssets'
    manifest = json.loads((assets / 'manifest.json').read_text())['files']
    assert set(manifest) == set(platform_asset_names('all'))
    for variant in ('debug', 'release'):
        apk, = (ANDROID / 'outputs/apk' / variant).glob('*.apk')
        with zipfile.ZipFile(apk) as archive:
            assert not any(name.startswith('META-INF/') and name.endswith(('.RSA', '.EC', '.DSA'))
                           for name in archive.namelist()), 'Unexpected signed APK'
            with apk.open('rb') as stream:
                stream.seek(archive.start_dir - 16)
                assert stream.read(16) != b'APK Sig Block 42', 'Unexpected APK signing block'
            assert archive.read('assets/manifest.json') == (assets / 'manifest.json').read_bytes()
            for name, metadata in manifest.items():
                data = archive.read('assets/' + name)
                assert hashlib.sha256(data).hexdigest() == metadata['sha256'], name
                assert data == (portable / name).read_bytes(), name
            # AAPT may shorten the raw resource path during shrinking.
            assert any(i.file_size == len(routes) and archive.read(i) == routes for i in archive.infolist()), apk
            assert not any('qa-group-faces' in name for name in archive.namelist())
        print(f'{apk.name}: unsigned, generated SQLite and assets match, 509 route mappings intact')


lane = sys.argv[1]
routes = render(snapshot())
assert OUTPUT.read_bytes() == routes
if lane == 'android':
    check_jvm()
    generated = ANDROID / 'generated/portableStationAssets'
    check_catalog(generated, routes)
    check_apks(generated, routes)
else:
    assert lane in ('tests', 'catalyst')
    check_catalog(PORTABLE_OUTPUT, routes)
    for name in ios_asset_names('all'):
        data = (PORTABLE_OUTPUT / name).read_bytes()
        assert (IOS_RESOURCES / name).read_bytes() == data, name
        if lane == 'catalyst':
            assert (Path(sys.argv[2]) / name).read_bytes() == data, name
    if lane == 'catalyst':
        assert (Path(sys.argv[2]) / OUTPUT.name).read_bytes() == routes
        print('Catalyst archive: all generated station resources and route table match')
