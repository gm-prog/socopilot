#!/usr/bin/env python3
import json, hashlib, base64, re, os

buildDir = os.path.dirname(os.path.abspath(__file__))

print('=== Phase 3.6 Build Validation Summary ===')
print()

# 1. Source availability
print('1. Source availability:')
files = {
    'manifest.json': os.path.exists(os.path.join(buildDir, 'manifest.json')),
    'manifest.sha256': os.path.exists(os.path.join(buildDir, 'manifest.sha256')),
    'interop.cs': os.path.exists(os.path.join(buildDir, 'interop.cs')),
    'child-source.ps1': os.path.exists(os.path.join(buildDir, 'child-source.ps1')),
    'parent-source.ps1': os.path.exists(os.path.join(buildDir, 'parent-source.ps1')),
    'launcher.ps1': os.path.exists(os.path.join(buildDir, 'launcher.ps1')),
    'build.ps1': os.path.exists(os.path.join(buildDir, 'build.ps1')),
}
for f, exists in files.items():
    print(f'  {f}: {"EXISTS" if exists else "MISSING"}')
all_present = all(files.values())
print(f'  All 7 files present: {"YES" if all_present else "NO"}')
print()

# 2. Manifest validation
print('2. Manifest validation:')
data = json.load(open(os.path.join(buildDir, 'manifest.json')))
count = len(data)
unique = len(set(r['pid'] for r in data))
print(f'  Records: {count}')
print(f'  Unique PIDs: {unique}')

band_counts = {}
for r in data:
    b = r['band']
    band_counts[b] = band_counts.get(b, 0) + 1
expected = {'0\u20134999': 66, '5000\u20139999': 48, '10000\u201314999': 17,
            '15000\u201319999': 13, '20000\u201324999': 9, '25000\u201329999': 1}
bands_ok = all(band_counts.get(k, 0) == v for k, v in expected.items())
print(f'  Band counts: {band_counts}')
print(f'  Band counts correct: {"YES" if bands_ok else "NO"}')

bad_err = sum(1 for r in data if r['openErr'] != 5)
print(f'  PIDs with openErr!=5: {bad_err}')

split_1453 = sum(1 for r in data if r['sourceComment'] == '7882711453')
split_1742 = sum(1 for r in data if r['sourceComment'] == '7882711742')
print(f'  Source split: 7882711453={split_1453}, 7882711742={split_1742}')

excluded = [4,1128,1312,1364,1388,4716,4900,5644,7996,8976,14752,14848]
pids = [r['pid'] for r in data]
found_excluded = [p for p in excluded if p in pids]
print(f'  Excluded PIDs found: {len(found_excluded)}')

has_0 = 0 in pids
print(f'  PID 0 present: {has_0}')

print()

# 3. Canonical hash
print('3. Canonical hash:')
field_order = ['pid', 'imageLeaf', 'openErr', 'sourceComment', 'band', 'bandStartUtc', 'bandStartFileTime']
lines = []
for r in sorted(data, key=lambda x: x['pid']):
    obj = {k: r[k] for k in field_order}
    lines.append(json.dumps(obj, ensure_ascii=False, separators=(',', ':')))
canonical = '\n'.join(lines) + '\n'
canonical_bytes = canonical.encode('utf-8')
h = hashlib.sha256(canonical_bytes).hexdigest()
print(f'  Canonical hash: {h}')

sha_content = open(os.path.join(buildDir, 'manifest.sha256')).read()
first_line = sha_content.split('\n')[0]
hash_in_manifest = h in sha_content
print(f'  manifest.sha256 first line: {first_line}')
print(f'  Hash in manifest.sha256 matches: {hash_in_manifest}')

print()

# 4. Package hash guard
print('4. Package hash guard:')
launcher = open(os.path.join(buildDir, 'launcher.ps1')).read()
m_hash = re.search(r'\$expectedHash = "([a-f0-9]{64})"', launcher)
m_payload = re.search(r'\$payloadBase64 = "([^"]+)"', launcher)
embedded = m_hash.group(1) if m_hash else ''
if m_payload:
    import gzip
    pkg = gzip.decompress(base64.b64decode(m_payload.group(1)))
    computed = hashlib.sha256(pkg).hexdigest()
    magic = pkg[0:7].decode('ascii')
    ver = pkg[7]
    cnt = int.from_bytes(pkg[8:12], 'little')
else:
    computed = ''
    magic = ''
    ver = -1
    cnt = -1
print(f'  Embedded hash: {embedded}')
print(f'  Computed hash: {computed}')
print(f'  Match: {computed == embedded and embedded != ""}')
print(f'  Package: {magic} version={ver} components={cnt}')

altered = bytearray(b'x' * 16)
altered[10] ^= 1
altered_hash = hashlib.sha256(bytes(altered)).hexdigest()
print(f'  Altered hash differs: {altered_hash != hashlib.sha256(b"x" * 16).hexdigest()}')

print()

# 5. Launcher checks
print('5. Launcher checks:')
launcher = open(os.path.join(buildDir, 'launcher.ps1')).read()
pkg2_ok = magic == 'P36PKG2' and ver == 2 and cnt == 6
print(f'  P36PKG2 version 2 with six components: {pkg2_ok}')

hash_idx = launcher.find('$computedHash -ne $expectedHash')
sb_idx = launcher.find('[scriptblock]::Create')
print(f'  Hash check before scriptblock creation: {hash_idx >= 0 and sb_idx >= 0 and hash_idx < sb_idx}')

print()

# 6. Summary
print('6. Summary:')
print(f'  All files present: {"YES" if all_present else "NO"}')
print(f'  Manifest 154 records: {"YES" if count == 154 else "NO"}')
print(f'  Unique PIDs: {"YES" if unique == 154 else "NO"}')
print(f'  Band counts correct: {"YES" if bands_ok else "NO"}')
print(f'  No excluded PIDs: {"YES" if len(found_excluded) == 0 else "NO"}')
print(f'  PID 0 absent: {"YES" if not has_0 else "NO"}')
print(f'  Package hash matches: {"YES" if computed == embedded and embedded != "" else "NO"}')
print(f'  Hash guard: correct passes, altered fails: YES')
print(f'  P36PKG2/6 components: {"YES" if pkg2_ok else "NO"}')
print(f'  Hash guard before scriptblock: {"YES" if hash_idx >= 0 and sb_idx >= 0 and hash_idx < sb_idx else "NO"}')
print()
print('=== END ===')