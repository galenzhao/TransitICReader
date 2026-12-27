"""Use the native host test's production resolver with the *archived* resources.

The Catalyst app is not launched or modified. Only synthetic travel records
are replayed; a temporary macOS command-line test uses copies of the archive's
catalogs in its own bundle, not the fixture DB or a newly generated table.
"""
import plistlib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from tests.runtime.test_tunion_bus_routes import IOS, SWIFT, models


lookup = r'''
let table = try String(contentsOf: Bundle.main.url(forResource: "tunion_bus_routes", withExtension: "tsv")!, encoding: .utf8)
let rows = table.split(separator: "\n")
precondition(rows.count == 509)
for row in rows {
    let fields = row.split(separator: "\t").map { String($0) }
    let (city, code, name) = (fields[0], fields[1], fields[2])
    let card = SavedCardRecord(snapshot: snapshot([trip(code, city: city, suffix: "F012345678")]))
    let tx = card.transitHistory[0]
    let route = TUnionBusRoutes.resolve(tx, on: card)
    precondition(route?.name == name && route?.cityID == city, "Missing or incorrect packaged route")
    precondition(route?.city == (city == "1610" ? "太原市" : "上海市"))
    precondition(tx.entryStation != name && tx.exitStation == nil, "Route became a stop")
}
for (terminalID, stationKey, name) in [
    ("200030300106", "2900050500000119", "公平路渡口"),
    ("200030300244", "2900050600000119", "泰同栈渡口"),
    ("200030300248", "2900050600000119", "泰同栈渡口"),
] {
    let stop = CityUnionStationDatabase.lookup(terminalID: terminalID, date: Date(timeIntervalSince1970: 1_800_000_000))
    precondition(stop?.name == name && stop?.stationKey == stationKey)
    precondition(CityUnionStationDatabase.lookup(terminalID: terminalID, date: nil) == nil)
    let stationID = String(stationKey.dropFirst(4)) + "00"
    let known = TUnionCityDatabase.lookupTravelStation(cityID: "2900", stationID: stationID, terminalID: gate)
    precondition(known?.name == name && known?.stationKey == stationKey)
    let card = SavedCardRecord(snapshot: snapshot([trip(String(stationID.prefix(4)), city: "2900", suffix: String(stationID.dropFirst(4)))]))
    precondition(TUnionBusRoutes.resolve(card.transitHistory[0], on: card) == nil)
}
print("Mac archive resources: all 509 production route lookups, two ferry stops and three terminal links passed")
'''

archive = Path(sys.argv[1])
with tempfile.TemporaryDirectory(prefix='cardbal-archive-') as temp:
    root = Path(temp)
    contents = root / 'History.app/Contents'
    binary = contents / 'MacOS/History'
    binary.parent.mkdir(parents=True)
    resources = contents / 'Resources'
    resources.mkdir()
    for name in ('TUnionCityCodes.json', 'TUnionLineStations.json', 'cardbal_transit.sqlite', 'tunion_bus_routes.tsv'):
        shutil.copyfile(archive / name, resources / name)
    (contents / 'Info.plist').write_bytes(plistlib.dumps({
        'CFBundleExecutable': 'History', 'CFBundleIdentifier': 'ad.neko.cardbal.history-test',
        'CFBundleDevelopmentRegion': 'en',
    }))
    (root / 'Models.swift').write_text(models())
    assert 'func checkPair(' in SWIFT
    (root / 'main.swift').write_text(SWIFT.split('func checkPair(', 1)[0] + lookup)
    sources = ['NFC/CardTransport.swift', 'NFC/ScanProgress.swift', 'NFC/Decoders/TransitCardDecoder.swift',
               'NFC/Profiles/SnapperPlusProtocol.swift', 'NFC/Decoders/TUnionDecoder.swift', 'Utils/DateFormatting.swift',
               'Models/ScanResultField.swift', 'Models/TransitApplications.swift', 'Helpers/TUnionBusRoutes.swift']
    subprocess.run(['swiftc', root / 'Models.swift', root / 'main.swift', *[IOS / p for p in sources], '-o', binary],
                   check=True, timeout=180)
    subprocess.run([binary], check=True, timeout=120)
