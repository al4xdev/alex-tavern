"""Compare the ref and D parity runs and write D/.dumps/parity/report.md.

Only justified volatile values are normalized (each listed in the report). LLM
calls are compared in order: count, step/schema sequence, then per paired call
the exact top-level request keys, model, max_tokens, response_format and every
message. HTTP bodies are compared per scripted step. Divergences are classified
from tools/parity/classifications.json (fnmatch patterns on divergence ids);
anything unmatched is reported as UNCLASSIFIED.
"""

from __future__ import annotations

import argparse
import difflib
import fnmatch
import re
from dataclasses import dataclass
from pathlib import Path

from jsonvalue import Json, JsonObject, dumps, get_object, get_str, load_object, read_jsonl
from runlock import runs_lock

HERE = Path(__file__).resolve().parent
D_ROOT = HERE.parent.parent
PARITY = D_ROOT / ".dumps" / "parity"
RUNS = PARITY / "runs"

EXCERPT_LINES = 24
MAX_JSON_DIFFS_PER_STEP = 30

CLASS_LABELS = {
    "a": "(a) D bug",
    "b": "(b) intentional documented redesign",
    "c": "(c) harness artifact",
    "d": "(d) original bug / invariant conflict",
}


@dataclass
class Divergence:
    ident: str
    step: str
    title: str
    excerpt: str
    klass: str = "?"
    note: str = ""

    def __post_init__(self) -> None:
        # fnmatch treats [..] as a character class; ids use #n for indices instead.
        self.ident = re.sub(r"\[(\d+)\]", r"#\1", self.ident)


@dataclass
class Normalizer:
    """Replaces volatile values with stable placeholders, side by side."""

    session_ids: dict[str, str]
    rules: list[tuple[str, re.Pattern[str], str]]

    def text(self, value: str) -> str:
        for sid, label in self.session_ids.items():
            value = value.replace(sid, label)
        for _name, pattern, replacement in self.rules:
            value = pattern.sub(replacement, value)
        return value

    def json(self, value: Json, key: str = "") -> Json:
        if key in VOLATILE_KEYS:
            return f"<{key}>"
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, list):
            return [self.json(item) for item in value]
        if isinstance(value, dict):
            return {self.text(k): self.json(v, k) for k, v in value.items()}
        return value


# Keys whose values are wall-clock or random by construction on both sides.
VOLATILE_KEYS = frozenset(
    {
        "duration_ms",
        "created_at",
        "updated_at",
        "applied_at",
        "saved_at",
        "timestamp",
        "operation_id",
        "compacted_at",
        "modified_at",
        "last_modified",
        # ref presence edit ids are uuid4().hex[:8] (ref src/runner.py:3772)
        "edit_id",
    }
)

COMMON_RULES: list[tuple[str, re.Pattern[str], str]] = [
    (
        "per-run data root path (runs/<run>/<scenario>/data is a harness choice) -> <DATA_ROOT>",
        re.compile(r"/[^\s'\"]*?/\.dumps/parity/runs/[^/\s'\"]+/[^/\s'\"]+/data"),
        "<DATA_ROOT>",
    ),
    (
        "ISO-8601 timestamps -> <TS>",
        re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?"),
        "<TS>",
    ),
    (
        "loopback ports (fake LLM/backend are random free ports) -> <PORT>",
        re.compile(r"127\.0\.0\.1:\d+"),
        "127.0.0.1:<PORT>",
    ),
    (
        "other uuids (operation/record ids) -> <UUID>",
        re.compile(r"\b[0-9a-f]{8}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{12}\b"),
        "<UUID>",
    ),
]


def collect_session_ids(http: list[JsonObject]) -> dict[str, str]:
    """Session ids in creation order (start, fork) -> <SID0>, <SID1>.

    Ids differ in format by design (ref 8 hex, D 32 hex); only their role is compared.
    """
    found: dict[str, str] = {}
    for row in http:
        if row.get("method") != "POST" or row.get("status") != 200:
            continue
        path = get_str(row, "path") or ""
        if not (path == "/session/start" or path.endswith("/fork")):
            continue
        response = row.get("response")
        sid = get_str(response, "session_id") or get_str(
            get_object(response, "state"), "session_id"
        )
        if sid is not None and sid not in found:
            found[sid] = f"<SID{len(found)}>"
    return found


def excerpt(text: str, limit: int = EXCERPT_LINES) -> str:
    lines = text.splitlines()
    if len(lines) > limit:
        lines = [*lines[:limit], f"... ({len(lines) - limit} more lines)"]
    return "\n".join(line if len(line) <= 300 else line[:300] + " …" for line in lines)


def text_diff(ref: str, d: str) -> str:
    diff = difflib.unified_diff(
        ref.splitlines(), d.splitlines(), fromfile="ref", tofile="d", lineterm="", n=1
    )
    return excerpt("\n".join(diff))


def short(value: Json) -> str:
    text = dumps(value)
    return text if len(text) <= 160 else text[:160] + " …"


def json_diffs(ref: Json, d: Json, path: str, out: list[str]) -> None:
    if isinstance(ref, dict) and isinstance(d, dict):
        for key in ref:
            if key not in d:
                out.append(f"{path}.{key}: only in ref = {short(ref[key])}")
        for key in d:
            if key not in ref:
                out.append(f"{path}.{key}: only in d = {short(d[key])}")
        for key in ref:
            if key in d:
                json_diffs(ref[key], d[key], f"{path}.{key}", out)
        return
    # A list on one side vs a one-key object wrapping a list on the other is a
    # wire-shape divergence; still compare the wrapped contents underneath it.
    if isinstance(ref, list) and isinstance(d, dict) and len(d) == 1:
        key, inner = next(iter(d.items()))
        if isinstance(inner, list):
            out.append(f"{path}: shape ref=array d={{{key!r}: array}}")
            json_diffs(ref, inner, f"{path}.{key}", out)
            return
    if isinstance(d, list) and isinstance(ref, dict) and len(ref) == 1:
        key, inner = next(iter(ref.items()))
        if isinstance(inner, list):
            out.append(f"{path}: shape ref={{{key!r}: array}} d=array")
            json_diffs(inner, d, f"{path}.{key}", out)
            return
    if isinstance(ref, list) and isinstance(d, list):
        if len(ref) != len(d):
            out.append(f"{path}: length ref={len(ref)} d={len(d)}")
        for index in range(min(len(ref), len(d))):
            json_diffs(ref[index], d[index], f"{path}[{index}]", out)
        return
    if ref != d:
        out.append(f"{path}: ref={short(ref)} d={short(d)}")


def messages_of(request: Json) -> list[JsonObject]:
    raw = request.get("messages") if isinstance(request, dict) else None
    return [m for m in raw if isinstance(m, dict)] if isinstance(raw, list) else []


def arrival_index(row: JsonObject) -> int:
    value = row.get("index")
    return value if isinstance(value, int) else -1


def canonical_sequence(rows: list[JsonObject]) -> list[str]:
    """step:schema labels in arrival order, with concurrent calls put in a stable order.

    The fake LLM answers after a fixed latency and logs each call's
    [arrived_s, answered_s]. A call that arrives before an earlier call was answered
    was issued while that call was in flight, i.e. concurrently (a dependent call can
    only be sent after its input arrived). Such overlap windows are sorted by label;
    every sequential dependency keeps its arrival order.
    """

    def number(row: JsonObject, key: str) -> float:
        value = row.get(key)
        return float(value) if isinstance(value, (int, float)) else 0.0

    def label(row: JsonObject) -> str:
        return f"{get_str(row, 'step')}:{get_str(row, 'schema_name')}"

    ordered = sorted(rows, key=lambda row: number(row, "index"))
    labels: list[str] = []
    window: list[str] = []
    window_end = -1.0
    for row in ordered:
        if window and number(row, "arrived_s") < window_end:
            window.append(label(row))
            window_end = max(window_end, number(row, "answered_s"))
            continue
        labels.extend(sorted(window))
        window = [label(row)]
        window_end = number(row, "answered_s")
    labels.extend(sorted(window))
    return labels


def compare_llm(
    ref_rows: list[JsonObject],
    d_rows: list[JsonObject],
    nr: Normalizer,
    nd: Normalizer,
    *,
    sequence_id: str,
) -> tuple[list[Divergence], dict[str, tuple[int, int, int]]]:
    divergences: list[Divergence] = []
    per_step: dict[str, tuple[int, int, int]] = {}
    ref_rows = sorted(ref_rows, key=arrival_index)
    d_rows = sorted(d_rows, key=arrival_index)
    ref_seq = canonical_sequence(ref_rows)
    d_seq = canonical_sequence(d_rows)
    if ref_seq != d_seq:
        diff = "\n".join(
            difflib.unified_diff(ref_seq, d_seq, fromfile="ref", tofile="d", lineterm="", n=0)
        )
        divergences.append(
            Divergence(
                sequence_id,
                "*",
                f"LLM call sequence differs (ref {len(ref_seq)} calls, d {len(d_seq)} calls)",
                excerpt(diff, 60),
            )
        )

    # Pair calls per (step, schema) by occurrence so one missing call does not
    # shift every later comparison.
    def grouped(rows: list[JsonObject]) -> dict[tuple[str, str], list[JsonObject]]:
        groups: dict[tuple[str, str], list[JsonObject]] = {}
        for row in rows:
            key = (get_str(row, "step") or "", get_str(row, "schema_name") or "")
            groups.setdefault(key, []).append(row)
        return groups

    ref_groups = grouped(ref_rows)
    d_groups = grouped(d_rows)
    ordered_keys: list[tuple[str, str]] = []
    for key in [*ref_groups, *d_groups]:
        if key not in ordered_keys:
            ordered_keys.append(key)
    for step, schema in ordered_keys:
        ref_calls = ref_groups.get((step, schema), [])
        d_calls = d_groups.get((step, schema), [])
        identical = 0
        ref_requests = [nr.json(call.get("request")) for call in ref_calls]
        d_requests = [nd.json(call.get("request")) for call in d_calls]
        for occurrence, (ref_request, d_request) in enumerate(pair_calls(ref_requests, d_requests)):
            base = f"llm:{step}:{schema}#{occurrence}"
            before = len(divergences)
            divergences.extend(compare_request(base, step, ref_request, d_request))
            if len(divergences) == before:
                identical += 1
        per_step_key = f"{step}:{schema}"
        per_step[per_step_key] = (len(ref_calls), len(d_calls), identical)
    return divergences, per_step


def pair_calls(ref: list[Json], d: list[Json]) -> list[tuple[Json, Json]]:
    """Pair same-step/same-schema calls by best content match, in ref order.

    Products issue some of these concurrently (e.g. per-viewer prose), so arrival
    order at the fake server is not deterministic even ref-vs-ref.
    """
    remaining = list(range(len(d)))
    pairs: list[tuple[Json, Json]] = []
    for ref_request in ref:
        if not remaining:
            break
        ref_text = dumps(ref_request)
        best = max(
            remaining,
            key=lambda j: difflib.SequenceMatcher(None, ref_text, dumps(d[j])).quick_ratio(),
        )
        exact = [j for j in remaining if d[j] == ref_request]
        chosen = exact[0] if exact else best
        remaining.remove(chosen)
        pairs.append((ref_request, d[chosen]))
    return pairs


def compare_request(base: str, step: str, ref: Json, d: Json) -> list[Divergence]:
    found: list[Divergence] = []
    if not isinstance(ref, dict) or not isinstance(d, dict):
        return [Divergence(f"{base}:body", step, "request body is not an object", "")]
    ref_keys = sorted(k for k in ref if k != "messages")
    d_keys = sorted(k for k in d if k != "messages")
    for key in sorted(set(ref_keys) | set(d_keys)):
        if ref.get(key) == d.get(key):
            continue
        diffs: list[str] = []
        if key in ref and key in d:
            json_diffs(ref[key], d[key], key, diffs)
        else:
            diffs.append(f"{key}: ref={short(ref.get(key))} d={short(d.get(key))}")
        found.append(
            Divergence(
                f"{base}:{key}",
                step,
                f"`{key}` differs",
                excerpt("\n".join(diffs)),
            )
        )
    ref_messages = messages_of(ref)
    d_messages = messages_of(d)
    if [get_str(m, "role") for m in ref_messages] != [get_str(m, "role") for m in d_messages]:
        found.append(
            Divergence(
                f"{base}:messages.roles",
                step,
                "message count/roles differ",
                f"ref={[get_str(m, 'role') for m in ref_messages]} "
                f"d={[get_str(m, 'role') for m in d_messages]}",
            )
        )
    for index in range(min(len(ref_messages), len(d_messages))):
        ref_content = get_str(ref_messages[index], "content") or ""
        d_content = get_str(d_messages[index], "content") or ""
        if ref_content != d_content:
            role = get_str(ref_messages[index], "role") or "?"
            found.append(
                Divergence(
                    f"{base}:messages[{index}]",
                    step,
                    f"message[{index}] ({role}) content differs "
                    f"(ref {len(ref_content)} chars, d {len(d_content)} chars)",
                    text_diff(ref_content, d_content),
                )
            )
        extra_ref = {k: v for k, v in ref_messages[index].items() if k not in {"role", "content"}}
        extra_d = {k: v for k, v in d_messages[index].items() if k not in {"role", "content"}}
        if extra_ref != extra_d:
            found.append(
                Divergence(
                    f"{base}:messages[{index}].extra",
                    step,
                    f"message[{index}] non-content keys differ",
                    f"ref={short(extra_ref)} d={short(extra_d)}",
                )
            )
    return found


def compare_http(
    ref_rows: list[JsonObject], d_rows: list[JsonObject], nr: Normalizer, nd: Normalizer
) -> tuple[list[Divergence], list[tuple[str, str, str, int]]]:
    divergences: list[Divergence] = []
    table: list[tuple[str, str, str, int]] = []
    ref_by_step = {get_str(r, "step") or "": r for r in ref_rows}
    d_by_step = {get_str(r, "step") or "": r for r in d_rows}
    # D rejected the browser start payload; its harness-adapted retry is the
    # session every later step uses, so compare ref's start against it as well.
    adapted = d_by_step.get("start_adapted_flat")
    if adapted is not None and "start" in ref_by_step and "start_adapted_flat" not in ref_by_step:
        ref_by_step["start~vs~adapted"] = ref_by_step["start"]
        d_by_step["start~vs~adapted"] = adapted
        d_by_step = {k: v for k, v in d_by_step.items() if k != "start_adapted_flat"}
    steps: list[str] = []
    for step in [*ref_by_step, *d_by_step]:
        if step not in steps:
            steps.append(step)
    for step in steps:
        ref = ref_by_step.get(step)
        d = d_by_step.get(step)
        ref_status = str(ref.get("status")) if ref else "—"
        d_status = str(d.get("status")) if d else "—"
        if ref is None or d is None:
            only = "ref" if d is None else "d"
            row = ref or d or {}
            divergences.append(
                Divergence(
                    f"http:{step}:presence",
                    step,
                    f"step ran only on {only}",
                    excerpt(f"status={row.get('status')} response={short(row.get('response'))}"),
                )
            )
            table.append((step, ref_status, d_status, -1))
            continue
        if ref.get("status") != d.get("status"):
            divergences.append(
                Divergence(
                    f"http:{step}:status",
                    step,
                    f"HTTP status ref={ref_status} d={d_status}",
                    excerpt(
                        f"ref: {short(nr.json(ref.get('response')))}\n"
                        f"d:   {short(nd.json(d.get('response')))}"
                    ),
                )
            )
        if ref.get("content_type", "") != d.get("content_type", ""):
            divergences.append(
                Divergence(
                    f"http:{step}:content_type",
                    step,
                    f"content-type ref={ref.get('content_type')} d={d.get('content_type')}",
                    "",
                )
            )
        diffs: list[str] = []
        json_diffs(nr.json(ref.get("response")), nd.json(d.get("response")), "$", diffs)
        # One divergence per differing JSON path so each can be classified on its own.
        for line in diffs[:MAX_JSON_DIFFS_PER_STEP]:
            path = line.split(":", 1)[0]
            divergences.append(
                Divergence(f"http:{step}:{path}", step, f"body `{path}`", excerpt(line))
            )
        if len(diffs) > MAX_JSON_DIFFS_PER_STEP:
            divergences.append(
                Divergence(
                    f"http:{step}:truncated",
                    step,
                    f"{len(diffs) - MAX_JSON_DIFFS_PER_STEP} more body paths not listed",
                    "",
                )
            )
        table.append((step, ref_status, d_status, len(diffs)))
    return divergences, table


def classify(divergences: list[Divergence]) -> list[str]:
    """Label divergences by the first matching rule; return the patterns that matched none.

    Unused patterns are reported so a rule left behind by a product fix gets removed instead of
    silently mislabelling an unrelated future divergence.
    """
    path = HERE / "classifications.json"
    rules = load_object(path).get("rules") if path.exists() else None
    if not isinstance(rules, list):
        return []
    patterns = [get_str(rule, "match") for rule in rules]
    used: set[int] = set()
    for divergence in divergences:
        for index, (rule, pattern) in enumerate(zip(rules, patterns, strict=True)):
            if pattern is not None and fnmatch.fnmatchcase(divergence.ident, pattern):
                divergence.klass = get_str(rule, "class") or "?"
                divergence.note = get_str(rule, "note") or ""
                used.add(index)
                break
    return [
        pattern
        for index, pattern in enumerate(patterns)
        if pattern is not None and index not in used
    ]


def load_observations() -> list[str]:
    path = HERE / "classifications.json"
    raw = load_object(path).get("observations") if path.exists() else None
    return [item for item in raw if isinstance(item, str)] if isinstance(raw, list) else []


def stderr_excerpt(directory: Path) -> str:
    path = directory / "backend.stderr"
    if not path.exists():
        return "(missing)"
    lines = [
        line
        for line in path.read_text("utf-8", errors="replace").splitlines()
        if "Traceback" in line or "Error" in line or "WARNING" in line or "ERROR" in line
    ]
    return excerpt("\n".join(lines), 15) if lines else "(no warnings/errors/tracebacks)"


def scenario_names(left: str, right: str, chosen: list[str] | None) -> list[str]:
    names: list[str] = []
    for run in (left, right):
        root = RUNS / run
        if root.exists():
            for child in sorted(root.iterdir()):
                if (child / "http.jsonl").exists() and child.name not in names:
                    names.append(child.name)
    order = ["core", "catalog", "turma", "roteiro", "longrun", "autocompact"]
    names.sort(key=lambda name: (order.index(name) if name in order else len(order), name))
    return [name for name in names if chosen is None or name in chosen]


@dataclass
class ScenarioResult:
    name: str
    ref_llm: list[JsonObject]
    d_llm: list[JsonObject]
    ref_sids: int
    d_sids: int
    divergences: list[Divergence]
    llm_table: dict[str, tuple[int, int, int]]
    http_table: list[tuple[str, str, str, int]]
    missing: str


def compare_scenario(left: str, right: str, name: str) -> ScenarioResult:
    ref_dir = RUNS / left / name
    d_dir = RUNS / right / name
    missing = ""
    if not (ref_dir / "http.jsonl").exists() or not (d_dir / "http.jsonl").exists():
        missing = f"scenario `{name}` not present in both runs ({left}, {right})"
    ref_http = read_jsonl(ref_dir / "http.jsonl")
    d_http = read_jsonl(d_dir / "http.jsonl")
    ref_llm = read_jsonl(ref_dir / "llm.jsonl")
    d_llm = read_jsonl(d_dir / "llm.jsonl")
    nr = Normalizer(collect_session_ids(ref_http), COMMON_RULES)
    nd = Normalizer(collect_session_ids(d_http), COMMON_RULES)
    sequence_id = "llm:sequence" if name == "core" else f"llm:{name}.sequence"
    llm_divs, llm_table = compare_llm(ref_llm, d_llm, nr, nd, sequence_id=sequence_id)
    http_divs, http_table = compare_http(ref_http, d_http, nr, nd)
    return ScenarioResult(
        name,
        ref_llm,
        d_llm,
        len(nr.session_ids),
        len(nd.session_ids),
        [*llm_divs, *http_divs],
        llm_table,
        http_table,
        missing,
    )


def _main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--left", default="ref", help="run directory under runs/ (ref side)")
    parser.add_argument("--right", default="d", help="run directory under runs/ (d side)")
    parser.add_argument("--report", type=Path, default=PARITY / "report.md")
    parser.add_argument("--scenario", action="append", help="limit to these scenarios")
    parser.add_argument("--no-classify", action="store_true")
    args = parser.parse_args()
    left: str = args.left
    right: str = args.right
    report: Path = args.report
    chosen: list[str] | None = args.scenario
    no_classify: bool = args.no_classify

    results = [compare_scenario(left, right, name) for name in scenario_names(left, right, chosen)]
    divergences = [d for result in results for d in result.divergences]
    unused_rules = [] if no_classify else classify(divergences)

    lines: list[str] = [f"# Parity report: {left} vs {right}", ""]
    lines += [
        f"Generated by `tools/parity/compare.py` from `.dumps/parity/runs/{{{left},{right}}}/"
        "<scenario>`. Fake LLM answers are scripted (`tools/parity/fixtures.json`); no "
        "provider was called. Scenario step ids are prefixed `<scenario>.` (core unprefixed).",
        "",
        "## Normalizations applied",
        "",
        "- session ids by creation order per scenario -> `<SIDn>`; id format is not compared",
        *[f"- {rule_name}" for rule_name, _pattern, _replacement in COMMON_RULES],
        f"- values of keys {sorted(VOLATILE_KEYS)} -> `<key>`",
        "- `/bootstrap` access token redacted at capture (per-process random)",
        "- HTTP `duration_ms` excluded; fake-LLM usage numbers are deterministic (chars/4)",
        "- binary bodies (avatars) compared by sha256/size; SSE bodies parsed into "
        "[{event, data}] frames, keepalive comments dropped (timing-only)",
        "- LLM call sequence: calls whose [arrival, answer] intervals overlap at the fake "
        "(fixed 60 ms latency) were issued concurrently by the backend; inside such a window "
        "labels are sorted, sequential order is kept (ref issues perspective identity and "
        "per-viewer prose concurrently; the ref-vs-ref control showed their arrival order flip)",
        "- same-step same-schema LLM calls are paired by exact match, else best content "
        "match, not arrival order (same reason)",
        "",
    ]
    counts: dict[str, int] = {}
    for divergence in divergences:
        counts[divergence.klass] = counts.get(divergence.klass, 0) + 1
    lines += ["## Summary", ""]
    for result in results:
        ref_failed = sum(1 for r in result.ref_llm if r.get("status") != 200)
        d_failed = sum(1 for r in result.d_llm if r.get("status") != 200)
        lines.append(
            f"- `{result.name}`: LLM calls {left} {len(result.ref_llm)}, {right} "
            f"{len(result.d_llm)}; failed fake answers {left} {ref_failed}, {right} {d_failed}; "
            f"divergences {len(result.divergences)}"
            + (f"; {result.missing}" if result.missing else "")
        )
    lines.append(f"- divergences: {len(divergences)} total")
    for klass, count in sorted(counts.items()):
        lines.append(f"  - {CLASS_LABELS.get(klass, 'UNCLASSIFIED')}: {count}")
    lines += ["", "### Root causes (divergences grouped by classification note)", ""]
    groups: dict[tuple[str, str], list[str]] = {}
    for divergence in divergences:
        groups.setdefault((divergence.klass, divergence.note), []).append(divergence.ident)
    ranked = sorted(groups.items(), key=lambda item: (item[0][0], -len(item[1])))
    for (klass, note), idents in ranked:
        label = CLASS_LABELS.get(klass, "UNCLASSIFIED")
        sample = ", ".join(f"`{i}`" for i in idents[:4]) + (" …" if len(idents) > 4 else "")
        lines.append(f"- **{label}**, {len(idents)} divergence(s): {note or '(no note)'}")
        lines.append(f"  - e.g. {sample}")
    if unused_rules:
        lines += ["", "### Classification rules that matched nothing in this comparison", ""]
        lines += [
            "Stale after a product fix, or belonging to a scenario excluded by `--scenario`; "
            "remove stale ones.",
            "",
        ]
        lines += [f"- `{pattern}`" for pattern in unused_rules]
    observations = load_observations()
    if observations and not no_classify:
        lines += ["", "### Observations and coverage notes", ""]
        lines += [f"- {item}" for item in observations]
    for result in results:
        lines += ["", f"## Scenario `{result.name}`", ""]
        lines += ["### LLM calls per step/schema", ""]
        lines += [
            f"| step:schema | {left} calls | {right} calls | identical pairs |",
            "|---|---|---|---|",
        ]
        for key, (rc, dc, same) in result.llm_table.items():
            lines.append(f"| `{key}` | {rc} | {dc} | {same} |")
        lines += ["", "### HTTP steps", ""]
        lines += [
            f"| step | {left} status | {right} status | body diff paths |",
            "|---|---|---|---|",
        ]
        for step, rs, ds, n in result.http_table:
            lines.append(f"| `{step}` | {rs} | {ds} | {'n/a' if n < 0 else n} |")
        lines += ["", "### Server stderr (warnings/errors)", ""]
        for side in (left, right):
            lines += [
                f"**{side}**",
                "",
                "```",
                stderr_excerpt(RUNS / side / result.name),
                "```",
                "",
            ]
    lines += ["## Divergences", ""]
    for divergence in divergences:
        label = CLASS_LABELS.get(divergence.klass, "UNCLASSIFIED")
        lines.append(f"### `{divergence.ident}`: {divergence.title}")
        lines.append("")
        lines.append(f"Class: **{label}**" + (f". {divergence.note}" if divergence.note else ""))
        lines.append("")
        if divergence.excerpt:
            lines += ["```diff", divergence.excerpt, "```", ""]
    report.write_text("\n".join(lines) + "\n", "utf-8")
    print(f"wrote {report} ({len(divergences)} divergences)")


def main() -> None:
    with runs_lock():
        _main()


if __name__ == "__main__":
    main()
