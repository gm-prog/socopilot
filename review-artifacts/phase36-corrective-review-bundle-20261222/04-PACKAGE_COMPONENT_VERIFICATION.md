# Package Component Verification

## Package metadata

- Magic: `P36PKG1`
- Version: 1
- Component count: 5
- Total package size: 154140 bytes
- Trailing bytes: 0
- Package SHA-256: `918e13945f45056b72e116c24d283d744d23250591802a12c6c8b71b3a1cc066`
- Expected hash (embedded in launcher): `918e13945f45056b72e116c24d283d744d23250591802a12c6c8b71b3a1cc066`
- Hash match: YES

## Component comparison (embedded vs standalone)

| Component | Embedded size | Embedded SHA-256 | Standalone SHA-256 | Match |
|---|---|---|---|---|
| interop.cs | 24367 | `8598107d5a460988145df5273e4b3de119f09a76759a52bfc021c1e43cb054f4` | `8598107d5a460988145df5273e4b3de119f09a76759a52bfc021c1e43cb054f4` | YES |
| shared-capability-parser.ps1 | 28381 | `0057f06a3c5283fe2b80955b1ab9e282749d9028f2d29c6669a8de464aaf52a3` | `0057f06a3c5283fe2b80955b1ab9e282749d9028f2d29c6669a8de464aaf52a3` | YES |
| manifest.json | 36339 | `31c1caed62c515678a2f387ba93d6b5023bb8e62d57b2b990833167c2a5dc45e` | `31c1caed62c515678a2f387ba93d6b5023bb8e62d57b2b990833167c2a5dc45e` | YES |
| parent-source.ps1 | 32921 | `27e556d12105452f9537cf0ec10c84c75a6dc1ce180591dd7a27649fe65e58a1` | `27e556d12105452f9537cf0ec10c84c75a6dc1ce180591dd7a27649fe65e58a1` | YES |
| child-source.ps1 | 31996 | `e0ed95688590491e7754d0c678bfc218d691e78f2ae02ad2b9b192c3fcb7224d` | `e0ed95688590491e7754d0c678bfc218d691e78f2ae02ad2b9b192c3fcb7224d` | YES |

## Result

- All components match standalone files: YES
- Package is well-formed (no trailing bytes): YES
- Hash verification: PASS

## Verification method

1. Decode the P36PKG1 payload from `launcher.ps1` (base64-encoded, gzip-compressed).
2. Parse the header: 7-byte magic `P36PKG1`, 1-byte version, 4-byte component count.
3. For each component: read 4-byte name length, name, 4-byte data length, data.
4. Compare each component's bytes against the standalone file on disk.
5. Verify the package SHA-256 against the embedded expected hash.
6. Verify zero trailing bytes after the last component.
