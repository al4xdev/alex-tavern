# Frozen Director system text: Source S8

These four synthetic UTF-8 files are lossless copies of the actual system-function
return strings observed in Source task153r2. They are independent test inputs,
not generated from the Destination renderer. Destination tests need no Source
checkout, runtime, imports, credentials, or network.

Provenance in the original workspace: `.dumps/rewrite2/send-debug/segment08-observations.md`
and `s8-system-{base,single,mixed,wrapped}.txt`. The sealed actual result02 SHA256 is
`8b87a13419e791514d458b10543c1ad5a8ebfa8750c89281a912fb7ed4ad00d1`.
Task154r1 authorizes their synthetic-text copy and comparison. No Source code was
executed to implement or test Destination S8.

| File | Bytes | SHA256 |
| --- | ---: | --- |
| base.txt | 14226 | `4a43eb82d17326c4c070fe8479ab2da4e0e3428d80979b7793de1b467958aa02` |
| single.txt | 14212 | `fe15e9c28d9be052ebedf17fdb482441e4ed7a75569ea2d42fe626f57fc037b2` |
| mixed.txt | 14318 | `274cf4902283267117cb61cff5293c48ec245f6cbc69119e7f8400a63313b41d` |
| wrapped.txt | 14318 | `4485e2799d9a57116bddad5be4923b6261c657b4a029be9d733815e77b46d485` |

The ten frozen observations cover seven S7 fixtures plus three control-fixture
directive variants. Base covers no-front, populated-control, forced-other,
skip-first, enriched-focused-A, explicit empty directives, and whitespace-only
`' \t\n'`. Single is enriched-no-front (only Synthetic Ada present). All other
rosters are Synthetic Ada, Synthetic Bo in cast order. Mixed adds
`Synthetic private direction`; wrapped receives raw
`' \tSynthetic wrapped direction \n'` and renders its stripped block. The closing
PRIVATE THOUGHTS/CANON, blocking, attention/status and time-compression rules
follow the optional directive block. Trailing newlines are significant.

The shared Destination S7 state helper inherits `A quiet encounter.` from its
generic seed. Earlier S7 parity concerned physical/local captures, not system
text or directives. The new S8 integration test explicitly binds the frozen raw
S8 directives before its canonical baseline (first six empty, mixed private,
then the three control variants); shared S7 fixtures remain untouched. This is
fixture preparation, not production normalization or a fallback.

The Source evidence stopped after actual getter64/systemCALL86 and at
userCALL140 -> RESUME2 / line447, with zero user-body execution and no completed
builder return. Failed attempt01's VM-cell assumption was preserved; corrected
r2 is the evidence used here. Static template scope is narrator.py54–288,
not schema291–444. Historical model-quality comments are not new measurements.

Tests compare the exact system string, not full messages, user prompts, schemas,
whole-state parity, provider behavior or model quality. Source S7/D differences
remain: stable ActorId instead of legacy Player remapping; whole-input anchors;
Destination clock9 rather than Source0; mixed excluded historical absence in
input3/prefix2 rather than Source input4/prefix3. Synthetic thought-audience and
actor-narration diagnostics do not establish producer reachability. Empty-roster
coverage is a standalone helper case, not an admitted whole Send fixture.
