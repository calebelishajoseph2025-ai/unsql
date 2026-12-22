"""Documentation consistency checker for the UNSQL contract documents (D-147).

Standard library only. Exit code 0 means every check passed; 1 means at least
one error was printed. `--self-test` runs negative controls: it mutates the
documents in memory and proves each check can fail.

Usage:
    python scripts/check_docs.py [--root DIR] [--self-test]
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Callable
from pathlib import Path

FILES = {
    "readme": "README.md",
    "prompt": "PROMPT.md",
    "roadmap": "ROADMAP.md",
    "agent": "AGENT-PROMPT.md",
    "decisions": "docs/DECISIONS.md",
    "notify": "scripts/notify.py",
}
TEXT_DOCS = ("readme", "prompt", "roadmap", "agent", "decisions")
STATUSES = {"Not started", "In progress", "Blocked", "Evidence pending", "Complete"}

# DECISIONS.md defines three entry statuses and, in its own preamble, says a
# Verify item is then marked **Verified** or **Revised**. Both resolved forms
# are therefore valid header statuses; without them a correctly verified entry
# would be reported as having no status at all.
DECISION_ENTRY_STATUSES = ("Locked", "Verify", "Agent-decided")
DECISION_RESOLVED_STATUSES = ("Verified", "Revised")
DECISION_STATUSES = DECISION_ENTRY_STATUSES + DECISION_RESOLVED_STATUSES

# Statuses that mean "this item is still open". Phase 0's exit criterion is
# that nothing is left at Verify once packet 0.4 has run.
DECISION_UNRESOLVED_STATUSES = {"Verify"}

# A guard against a runaway phase-name table: far more entries than the roadmap
# has phases. Bounds the loop in parse_names.
MAX_PHASE_NAMES = 40

RE_DECISION_HEADER = re.compile(
    rf"^\*\*(D-\d{{2,3}})\b(.*?)\u2014\s*({'|'.join(DECISION_STATUSES)})\b",
    re.MULTILINE,
)
RE_DECISION_ANY = re.compile(r"^\*\*D-\d{2,3}\b", re.MULTILINE)
RE_DECISION_REF = re.compile(r"\bD-(\d{2,3})\b")
RE_PHASE_LIST = re.compile(r"\b[Pp]hases?\s+((?:\d{1,2}(?:\s*(?:,|and|to|\u2013|-)\s*)?)+)")
RE_PACKET_LIST = re.compile(r"\b[Pp]ackets?\s+((?:\d{1,2}\.\d{1,2}(?:\s*(?:,|and)\s*)?)+)")
RE_RUN_ORDER = re.compile(r"RUN ORDER:\s*([0-9,\s]+)")
RE_NAME_LINE = re.compile(r"^\s*(\d{1,2}) = (\S.*?)\s*$", re.MULTILINE)
RE_PACKET_DEF = re.compile(r"^- \[([ xX])\] \*\*(\d{1,2})\.(\d{1,2})\b", re.MULTILINE)
RE_PHASE_ROW = re.compile(
    r"^\|\s*(\d{1,2})\s*\|(.*)\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|\s*$", re.MULTILINE
)
RE_PHASE_SECTION = re.compile(r"^## Phase (\d{1,2}) \u2014", re.MULTILINE)
RE_PLACEHOLDER = re.compile(r"\b(TBD|FIXME|XXX)\b|\bTODO[:(]")

# --- the open-limitation register (D-161) -----------------------------------
#
# A phase that reports a limitation it did not fix must name it somewhere that
# a later gate can be held to. Without this, an honest "still open" note lives in
# a prose list in one evidence file and is read by nobody: the two limitations
# Phase 1 named in CHANGELOG.md were already being described as closed by the
# phase that had merely not started. A limitation is therefore given a stable
# `limit_*` name, and three things are then required of it.
#
# 1. DECISIONS.md states which phase closes it.
# 2. ROADMAP.md names it in that phase, on a work-packet line or an exit
#    criterion, so there is somewhere to tick.
# 3. That phase cannot have started yet. Once its status is `In progress` or
#    `Complete` the limitation must sit on a **ticked** packet, which is what
#    makes "closed before Phase 4 sends a prompt" a check rather than a hope.
RE_LIMITATION_NAME = re.compile(r"\blimit_[a-z0-9_]+\b")
# The bold on the gate line spans the whole sentence, so the literal text is
# "**Closing gate: `ROADMAP.md` Phase 4, ...**" and not "**Closing gate:**".
# Matching the closing `**` immediately after the colon finds nothing at all,
# which looks like an absent gate rather than a wrong pattern; the check is
# therefore pinned to the committed document by a test as well as by the
# self-test control below.
RE_LIMITATION_GATE = re.compile(r"\*\*Closing gate:[^\n]*?Phase (\d{1,2})\b")

# Phase statuses that mean the phase has started, and therefore that every
# limitation it closes must already be ticked.
STARTED_STATUSES = {"In progress", "Complete"}


def parse_ints(text: str) -> list[int]:
    return [int(n) for n in re.findall(r"\d+", text)]


def split_sections(text: str) -> dict[int, str]:
    """Map phase number to the text of its `## Phase N` section."""
    marks = [(int(m.group(1)), m.start()) for m in RE_PHASE_SECTION.finditer(text)]
    end_marker = text.find("\n## 3. Global release gates")
    result: dict[int, str] = {}
    for index, (number, start) in enumerate(marks):
        stop = (
            marks[index + 1][1]
            if index + 1 < len(marks)
            else (end_marker if end_marker > 0 else len(text))
        )
        result[number] = text[start:stop]
    return result


def roadmap_table(text: str) -> dict[int, tuple[list[int], str]]:
    """Phase number -> (dependencies, status), read from the phase-map table."""
    rows: dict[int, tuple[list[int], str]] = {}
    for match in RE_PHASE_ROW.finditer(text):
        number = int(match.group(1))
        deps_raw = match.group(3).strip()
        deps = [] if deps_raw in {"\u2014", "-", ""} else parse_ints(deps_raw)
        rows[number] = (deps, match.group(4).strip())
    return rows


def check_decisions(docs: dict[str, str], errors: list[str]) -> set[str]:
    text = docs["decisions"]
    all_headers = RE_DECISION_ANY.findall(text)
    valid = RE_DECISION_HEADER.findall(text)
    ids = [m[0] for m in valid]
    if len(all_headers) != len(valid):
        bad = len(all_headers) - len(valid)
        errors.append(
            f"decisions: {bad} decision header(s) lack a status ({', '.join(DECISION_STATUSES)})"
        )
    seen: set[str] = set()
    for decision_id in ids:
        if decision_id in seen:
            errors.append(f"decisions: duplicate decision ID {decision_id}")
        seen.add(decision_id)
    # Phase 0's exit criterion is that packet 0.4 leaves nothing at Verify, and
    # this constant has existed since packet 0.8 without being read: the
    # criterion was ticked on the strength of the agent's word. A tick with no
    # gate behind it is the failure D-158 exists about, so the gate is wired
    # here and given a negative control rather than left as documentation.
    # The gate applies once Phase 0 claims to be Complete. In a fresh repo every
    # entry legitimately starts at Verify, and packet 0.4 resolves them during
    # Phase 0, so enforcing the rule earlier would fail the very first run.
    phase0_row = roadmap_table(docs["roadmap"]).get(0)
    phase0_done = phase0_row is not None and phase0_row[1] == "Complete"
    for status in sorted(DECISION_UNRESOLVED_STATUSES if phase0_done else set()):
        left = re.findall(rf"^\*\*(D-\d{{2,3}})\b[^\n]*\u2014\s*{status}\b", text, re.MULTILINE)
        for decision_id in left:
            errors.append(
                f"decisions: {decision_id} is still at {status}; packet 0.4 must mark it "
                f"Verified or Revised with an evidence path"
            )
    known = set(ids)
    for name in TEXT_DOCS:
        for ref in sorted(set(RE_DECISION_REF.findall(docs[name]))):
            if f"D-{ref}" not in known:
                errors.append(f"{name}: reference to missing decision D-{ref}")
    return known


def check_phase_references(docs: dict[str, str], phases: set[int], errors: list[str]) -> None:
    for name in TEXT_DOCS:
        for match in RE_PHASE_LIST.finditer(docs[name]):
            for number in parse_ints(match.group(1)):
                if number not in phases:
                    errors.append(f"{name}: reference to nonexistent Phase {number}")


def evidence_dir_for(phase: int, root: Path) -> Path:
    """Return the evidence directory D-147 expects for a phase."""
    return root / "docs" / "evidence" / f"phase-{phase:02d}"


def filesystem_has_report(phase: int, root: Path) -> bool:
    """Return whether a phase has written a phase report under its evidence folder.

    The report lives in a dated subfolder (ROADMAP.md 1.4), so the search is
    recursive and the `0.PHASE-REPORT.md` and `PHASE-REPORT.md` spellings both
    match. The name is compared case-insensitively because `Path.rglob` is
    case-insensitive on Windows and case-sensitive on POSIX: without this the
    same tree would pass on Windows and fail on the Linux and macOS legs of
    D-55's matrix.
    """
    directory = evidence_dir_for(phase, root)
    if not directory.is_dir():
        return False
    return any(
        path.is_file() and path.name.upper().endswith("PHASE-REPORT.MD")
        for path in directory.rglob("*")
    )


def named_for_packet(name: str, packet: str) -> bool:
    """Return whether an evidence file is named for `packet`.

    A plain prefix test is wrong here: `startswith("1.1")` is also true for
    `1.10-something.md`, which would let a later packet's evidence vouch for an
    earlier one that never ran. The match has to end at a non-digit.
    """
    if not name.startswith(packet):
        return False
    return len(name) == len(packet) or not name[len(packet)].isdigit()


def filesystem_has_packet_evidence(phase: int, packet: str, root: Path) -> bool:
    """Return whether a packet has an evidence file under its phase folder."""
    directory = evidence_dir_for(phase, root)
    if not directory.is_dir():
        return False
    return any(
        path.is_file() and named_for_packet(path.name, packet) for path in directory.rglob("*")
    )


def check_evidence_records(
    docs: dict[str, str],
    errors: list[str],
    has_report: Callable[[int], bool],
    has_packet_evidence: Callable[[int, str], bool],
) -> None:
    """Enforce the two evidence rules that a status record depends on.

    These are the rules whose absence let a finished phase sit in the roadmap as
    "Not started" with nothing ticked, which is exactly the failure the phase-end
    sequence is supposed to prevent:

    1. A phase that has written its PHASE-REPORT.md must not still read
       "Not started". Writing the report is the last step; a status of
       "Not started" after it is a contradiction.
    2. A ticked packet must have an evidence file under its own phase folder,
       not merely somewhere under docs/evidence/.

    The two predicates are injected so --self-test can prove each rule fails
    without touching the filesystem.
    """
    text = docs["roadmap"]
    table = roadmap_table(text)
    sections = split_sections(text)

    for number, (_, status) in sorted(table.items()):
        # Only "Not started" is flagged. "In progress" and "Blocked" are not,
        # because a report may be written before the owner updates the row, and
        # widening the rule on a guess would reject a legitimate state.
        if has_report(number) and status == "Not started":
            errors.append(
                f"roadmap: Phase {number} has a PHASE-REPORT.md but its status is "
                f"'Not started'; the phase record and the status disagree"
            )

    for body in sections.values():
        for match in RE_PACKET_DEF.finditer(body):
            phase_part, packet_part = int(match.group(2)), int(match.group(3))
            if match.group(1).lower() != "x":
                continue
            packet = f"{phase_part}.{packet_part}"
            # The phase comes from the packet line, not the enclosing section:
            # a packet filed under the wrong section is already reported by
            # check_roadmap, and here its own phase folder is what it claims.
            # Packets sitting outside any section are not reached by this loop;
            # check_roadmap reports those separately.
            if not has_packet_evidence(phase_part, packet):
                errors.append(
                    f"roadmap: packet {packet} is ticked but no evidence file "
                    f"named {packet}* exists under phase-{phase_part:02d}"
                )


def phase_lines(body: str) -> tuple[list[str], list[str]]:
    """Return the work-packet lines and the exit-criterion lines of one phase.

    Split on `- [` rather than on the packet regex, because an exit criterion is
    written in the same shape as a packet box and the two have to be told apart.
    Phase 13's heading is "### Exit criteria per engine"; the prefix test catches
    it without needing a second pattern.
    """
    packets: list[str] = []
    criteria: list[str] = []
    in_criteria = False
    for line in body.splitlines():
        stripped = line.strip()
        if stripped.startswith("### Exit criteria"):
            in_criteria = True
        elif stripped.startswith("#"):
            in_criteria = False
        if stripped.startswith("- ["):
            (criteria if in_criteria else packets).append(stripped)
    return packets, criteria


def check_open_limitations(docs: dict[str, str], errors: list[str]) -> None:
    """Hold every named open limitation to a gate in the roadmap (D-161).

    A limitation is only honestly open if something has to close it. Three
    failures are reported: a name with no closing phase declared, a name the
    roadmap never mentions in that phase, and a closing phase that has already
    started while the name still sits on an unticked packet. The third is the
    one that matters, because it is what stops "start the phase" from quietly
    becoming "the limitation is closed".
    """
    names = sorted(set(RE_LIMITATION_NAME.findall(docs["decisions"])))
    if not names:
        return

    gate = RE_LIMITATION_GATE.search(docs["decisions"])
    if gate is None:
        errors.append(
            "decisions: named open limitations need a '**Closing gate: ... Phase N' "
            f"line saying which phase closes them; found {names} with none"
        )
        return

    phase = int(gate.group(1))
    sections = split_sections(docs["roadmap"])
    table = roadmap_table(docs["roadmap"])
    body = sections.get(phase)
    if body is None:
        errors.append(
            f"open limitations: closing gate names Phase {phase}, which the roadmap does not define"
        )
        return

    packets, criteria = phase_lines(body)
    ticked = [line for line in packets if line.startswith("- [x]")]
    for name in names:
        if not any(name in line for line in [*packets, *criteria]):
            errors.append(
                f"open limitations: {name} is named in DECISIONS.md but no Phase "
                f"{phase} work packet or exit criterion closes it"
            )
    status = table.get(phase, ([], ""))[1]
    if status in STARTED_STATUSES:
        for name in names:
            if not any(name in line for line in ticked):
                errors.append(
                    f"open limitations: Phase {phase} is '{status}' but {name} is "
                    f"still on an unticked packet; it must be closed before the "
                    f"phase sends a prompt"
                )


def check_redaction_gate(docs: dict[str, str], errors: list[str]) -> None:
    """Packet 4.9 must be ticked before 4.1 or 4.6 are (ROADMAP.md Phase 4 gate)."""
    body = split_sections(docs["roadmap"]).get(4)
    if body is None:
        return
    packets, _ = phase_lines(body)

    def ticked(packet: str) -> bool | None:
        for line in packets:
            if re.match(rf"- \[[ xX]\] \*\*{re.escape(packet)}\b", line):
                return line.startswith("- [x]") or line.startswith("- [X]")
        return None

    gate = ticked("4.9")
    if gate is None:
        errors.append("roadmap: Phase 4 has no packet 4.9 (the redaction gate)")
        return
    if gate:
        return
    for later in ("4.1", "4.6"):
        if ticked(later):
            errors.append(
                f"roadmap: packet {later} is ticked while packet 4.9 (redaction gate) is not"
            )


def check_roadmap(  # noqa: PLR0912 - one branch per roadmap rule from D-147
    docs: dict[str, str], errors: list[str]
) -> tuple[set[int], dict[int, list[int]]]:
    """Check the phase map, phase sections, packets and exit criteria.

    The branch count is inherent: D-147 lists ten distinct roadmap rules and
    each one needs its own branch. Collapsing them into helpers would hide which
    rule produced which error, which is the whole point of this checker.
    """
    text = docs["roadmap"]
    table = roadmap_table(text)
    sections = split_sections(text)
    phases = set(table)
    if phases != set(sections):
        errors.append(
            f"roadmap: phase table {sorted(phases)} and phase sections {sorted(sections)} differ"
        )
    for number, (_, status) in table.items():
        if status not in STATUSES:
            errors.append(f"roadmap: Phase {number} has invalid status '{status}'")
    for number, (deps, _) in table.items():
        for dep in deps:
            if dep not in phases:
                errors.append(f"roadmap: Phase {number} depends on nonexistent Phase {dep}")
    packet_ids: set[str] = set()
    for number, body in sections.items():
        if "### Exit criteria" not in body:
            errors.append(f"roadmap: Phase {number} has no '### Exit criteria' section")
        if "**Deliverable:**" not in body and "**Goal:**" not in body:
            errors.append(f"roadmap: Phase {number} has no goal or deliverable line")
        for match in RE_PACKET_DEF.finditer(body):
            phase_part, packet_part = int(match.group(2)), int(match.group(3))
            packet_id = f"{phase_part}.{packet_part}"
            if phase_part != number:
                errors.append(f"roadmap: packet {packet_id} is inside Phase {number}")
            if packet_id in packet_ids:
                errors.append(f"roadmap: duplicate packet ID {packet_id}")
            packet_ids.add(packet_id)
            # The "ticked box needs evidence" rule lives in check_evidence_records,
            # which demands an actual evidence file rather than an empty directory.
            # Leaving a weaker copy of it here would report the same defect twice.
    total_packets = len(RE_PACKET_DEF.findall(text))
    inside = sum(len(RE_PACKET_DEF.findall(body)) for body in sections.values())
    if total_packets != inside:
        errors.append(
            f"roadmap: {total_packets - inside} packet line(s) sit outside any phase section"
        )
    for name in TEXT_DOCS:
        for match in RE_PACKET_LIST.finditer(docs[name]):
            for token in re.findall(r"\d{1,2}\.\d{1,2}", match.group(1)):
                if token not in packet_ids:
                    errors.append(f"{name}: reference to nonexistent packet {token}")
    deps_map = {number: deps for number, (deps, _) in table.items()}
    return phases, deps_map


def check_run_order(
    docs: dict[str, str], phases: set[int], deps: dict[int, list[int]], errors: list[str]
) -> None:
    orders: dict[str, list[int]] = {}
    for name in ("roadmap", "agent", "decisions"):
        found = RE_RUN_ORDER.findall(docs[name])
        if len(found) != 1:
            errors.append(f"{name}: expected exactly one 'RUN ORDER:' line, found {len(found)}")
            continue
        orders[name] = parse_ints(found[0])
    if not orders:
        return
    reference = next(iter(orders.values()))
    for name, order in orders.items():
        if order != reference:
            errors.append(f"{name}: run order {order} differs from {reference}")
    if sorted(reference) != sorted(phases) or len(set(reference)) != len(reference):
        errors.append(
            f"run order {reference} does not cover each phase exactly once ({sorted(phases)})"
        )
        return
    position = {phase: index for index, phase in enumerate(reference)}
    for phase, phase_deps in deps.items():
        for dep in phase_deps:
            if dep in position and position[dep] > position[phase]:
                errors.append(f"run order: Phase {phase} runs before its dependency Phase {dep}")


def parse_names(text: str) -> dict[int, str]:
    start = text.find("PHASE NAMES")
    if start < 0:
        return {}
    block = text[start:]
    names: dict[int, str] = {}
    for match in RE_NAME_LINE.finditer(block):
        names[int(match.group(1))] = match.group(2)
        if len(names) > MAX_PHASE_NAMES:
            break
    return names


def check_names(docs: dict[str, str], phases: set[int], errors: list[str]) -> None:
    decisions_names = parse_names(docs["decisions"])
    agent_names = parse_names(docs["agent"])
    if set(decisions_names) != phases:
        errors.append(
            f"decisions: phase-name table covers {sorted(decisions_names)}, "
            f"expected {sorted(phases)}"
        )
    if decisions_names != agent_names:
        errors.append("agent: phase-name table differs from the one in D-114")


def check_invariants(docs: dict[str, str], errors: list[str]) -> None:
    text = docs["prompt"]
    start = text.find("## 2.")
    end = text.find("## 3.", start + 1)
    if start < 0 or end < 0:
        errors.append("prompt: cannot locate section 2 (invariants)")
        return
    numbers = [int(n) for n in re.findall(r"^(\d+)\. \*\*", text[start:end], re.MULTILINE)]
    if numbers != list(range(1, len(numbers) + 1)):
        errors.append(f"prompt: invariant numbering is not consecutive: {numbers}")
        return
    count = len(numbers)
    for name in TEXT_DOCS:
        for mention in re.findall(r"(?<!\u00a7)\b(\d+) invariants\b", docs[name]):
            if int(mention) != count:
                errors.append(
                    f"{name}: says {mention} invariants but PROMPT.md section 2 has {count}"
                )


def check_hygiene(docs: dict[str, str], errors: list[str]) -> None:
    for name, text in docs.items():
        if text.count("```") % 2 != 0 and name != "notify":
            errors.append(f"{name}: unbalanced code fences")
        if "\t" in text:
            errors.append(f"{name}: contains a tab character")
        if "\r" in text:
            errors.append(f"{name}: contains a carriage return")
        for lineno, line in enumerate(text.splitlines(), start=1):
            if RE_PLACEHOLDER.search(line):
                errors.append(f"{name}:{lineno}: placeholder marker")


def run_checks(docs: dict[str, str], root: Path) -> list[str]:
    """Run every check and return the errors found."""
    errors: list[str] = []
    check_decisions(docs, errors)
    phases, deps = check_roadmap(docs, errors)
    check_phase_references(docs, phases, errors)
    check_run_order(docs, phases, deps, errors)
    check_names(docs, phases, errors)
    check_invariants(docs, errors)
    check_hygiene(docs, errors)
    check_open_limitations(docs, errors)
    check_redaction_gate(docs, errors)
    check_evidence_records(
        docs,
        errors,
        lambda phase: filesystem_has_report(phase, root),
        lambda phase, packet: filesystem_has_packet_evidence(phase, packet, root),
    )
    return errors


def load(root: Path) -> dict[str, str] | None:
    docs: dict[str, str] = {}
    missing = []
    for key, rel in FILES.items():
        path = root / rel
        if not path.is_file():
            missing.append(rel)
            continue
        docs[key] = path.read_bytes().decode("utf-8")
    if missing:
        for rel in missing:
            sys.stderr.write(f"missing required file: {rel}\n")
        return None
    return docs


Mutation = Callable[[dict[str, str]], dict[str, str]]
Runner = Callable[[dict[str, str]], list[str]]
# A control is (mutation, runner, the error the control is about). The expected
# error is matched exactly so a control cannot be satisfied by an unrelated rule
# noticing the same mutation, and cannot silently stop testing its own rule.
Control = tuple[Mutation, Runner, str]


def packet_ids(text: str, *, ticked: bool | None = None) -> list[str]:
    """Return packet IDs from the roadmap, optionally only ticked or only open ones.

    Controls take their anchors from here rather than hard-coding a packet
    number. A hard-coded anchor stops existing the moment that phase completes,
    which is exactly when the controls are most needed.
    """
    found = []
    for match in RE_PACKET_DEF.finditer(text):
        if ticked is None or (match.group(1).lower() == "x") == ticked:
            found.append(f"{int(match.group(2))}.{int(match.group(3))}")
    return found


def as_key(packet: str) -> tuple[int, str]:
    """Return the (phase, "phase.packet") key the evidence predicates use."""
    return (int(packet.split(".", maxsplit=1)[0]), packet)


def mutate(key: str, old: str, new: str, count: int | None = None) -> Mutation:
    """Replace `old` with `new` in one document, asserting the anchor exists.

    `count` defaults to every occurrence. Most controls must corrupt every
    copy: replacing only the first "Revised" would leave five valid headers
    behind and the status check would still pass on those, so the control
    would report a missed check when nothing was actually wrong. Pass an
    explicit count only when replacing exactly one occurrence is intended.
    """

    def apply(d: dict[str, str]) -> dict[str, str]:
        if d[key].count(old) < 1:
            raise AssertionError(f"self-test anchor missing in {key}: {old[:50]!r}")
        copy = dict(d)
        copy[key] = d[key].replace(old, new) if count is None else d[key].replace(old, new, count)
        return copy

    return apply


def mutate_all_run_orders(d: dict[str, str]) -> dict[str, str]:
    """Reorder one phase's run order in every document that states it."""
    copy = dict(d)
    for key in ("roadmap", "agent", "decisions"):
        copy[key] = d[key].replace("7, 17, 8", "7, 8, 17", 1)
    return copy


def compose(*mutations: Mutation) -> Mutation:
    """Apply several mutations in order."""

    def apply(d: dict[str, str]) -> dict[str, str]:
        for mutation in mutations:
            d = mutation(d)
        return d

    return apply


def append(key: str, extra: str) -> Mutation:
    """Return a mutation that adds `extra` to one document."""

    def apply(d: dict[str, str]) -> dict[str, str]:
        copy = dict(d)
        copy[key] = d[key] + extra
        return copy

    return apply


def evidence_stub(reports: set[int], packets: set[tuple[int, str]]) -> Runner:
    """Return a runner whose evidence predicates are fixed by the stub sets."""

    def run(d: dict[str, str]) -> list[str]:
        found: list[str] = []
        check_evidence_records(
            d,
            found,
            lambda phase: phase in reports,
            lambda phase, packet: (phase, packet) in packets,
        )
        return found

    return run


def evidence_cases(text: str) -> dict[str, Control]:
    """Return the controls for the two evidence rules.

    The stubs model the repository as it actually is: every packet that is
    ticked right now is given evidence, every packet that is open is not. An
    empty stub set would leave the eight already-ticked Phase 0 packets all
    reporting missing evidence, and every control below would be satisfied by
    that unrelated noise instead of by the rule it names.
    """
    ticked = packet_ids(text, ticked=True)
    first, second = packet_ids(text, ticked=False)[:2]
    have = {as_key(packet) for packet in ticked}
    reported = {int(packet.split(".")[0]) for packet in ticked}

    not_started = [p for p, (_, s) in sorted(roadmap_table(text).items()) if s == "Not started"]
    not_started_phase = not_started[0] if not_started else 0

    return {
        "ticked box without evidence": (
            mutate("roadmap", f"- [ ] **{first} ", f"- [x] **{first} "),
            evidence_stub(set(), have),
            f"packet {first} is ticked but no evidence file",
        ),
        "phase report exists but status is Not started": (
            mutate(
                "roadmap",
                f"| {not_started_phase} |",
                f"| {not_started_phase} |",
            ),
            # A phase with status 'Not started' is asserted to have a report on disk.
            evidence_stub(reported | {not_started_phase}, have),
            "has a PHASE-REPORT.md but its status is 'Not started'",
        ),
        "ticked box whose own phase folder has no evidence": (
            mutate("roadmap", f"- [ ] **{second} ", f"- [x] **{second} "),
            # The packet just above does have evidence; this one does not. The
            # keys are the packets' own phases, so phase granularity is real.
            evidence_stub(set(), have | {as_key(first)}),
            f"packet {second} is ticked but no evidence file",
        ),
    }


def document_cases(text: str, root: Path) -> dict[str, Control]:
    """Return the controls for the document rules, keyed by what they corrupt."""
    first, second = packet_ids(text, ticked=False)[:2]

    def all_checks(d: dict[str, str]) -> list[str]:
        return run_checks(d, root)

    def control(mutation: Mutation, expected: str) -> tuple[Mutation, Runner, str]:
        return (mutation, all_checks, expected)

    return {
        "duplicate decision ID": control(
            append("decisions", "\n**D-112 Duplicate \u2014 Locked.** x\n"),
            "duplicate decision ID D-112",
        ),
        "decision without status": control(
            append("decisions", "\n**D-998 No status here.** x\n"), "lack a status"
        ),
        "reference to missing decision": control(
            append("readme", "\nSee D-998.\n"), "reference to missing decision D-998"
        ),
        "reference to nonexistent phase": control(
            append("readme", "\nSee Phase 77.\n"), "reference to nonexistent Phase 77"
        ),
        "reference to nonexistent packet": control(
            append("decisions", "\nSee packet 77.7.\n"), "reference to nonexistent packet 77.7"
        ),
        "agent run order differs": control(mutate("agent", "7, 17, 8", "17, 7, 8"), "run order"),
        "run order breaks a dependency": control(mutate_all_run_orders, "run order"),
        "phase name differs": control(
            mutate("agent", "17 = Advanced SQL and programmable objects", "17 = Something else"),
            "phase-name table differs",
        ),
        "unbalanced code fence": control(append("prompt", "\n```\n"), "code fence"),
        "tab character": control(append("readme", "\n\tindented\n"), "tab"),
        "placeholder marker": control(append("readme", "\nTBD later\n"), "placeholder"),
        "missing exit criteria": control(
            mutate("roadmap", "### Exit criteria", "### Done when", 1),
            "has no '### Exit criteria' section",
        ),
        "duplicate packet ID inside a phase": control(
            mutate(
                "roadmap",
                f"- [ ] **{second} ",
                f"- [ ] **{first} duplicate**\n- [ ] **{second} ",
            ),
            f"duplicate packet ID {first}",
        ),
        "packet outside any phase section": control(
            append("roadmap", "\n- [ ] **77.9 stray packet**\n"),
            "sit outside any phase section",
        ),
        "invariant numbering gap": control(
            mutate(
                "prompt", "16. **Analysis of procedural code", "18. **Analysis of procedural code"
            ),
            "invariant",
        ),
        "invariant count mismatch": control(
            append("readme", "\nThere are 12 invariants.\n"), "invariants but PROMPT.md"
        ),
        "invalid phase status": control(
            mutate("roadmap", "| Not started |", "| Mostly done |"), "status"
        ),
        # Packet 0.4 added the resolved statuses Verified and Revised. Without
        # these controls, dropping either from DECISION_STATUSES would silently
        # make every verified decision look like it had no status at all.
        "resolved status is not recognised": control(
            mutate("decisions", "\u2014 Verified", "\u2014 Resolved"), "lack a status"
        ),
        # DECISION_UNRESOLVED_STATUSES existed from packet 0.8 and nothing read
        # it, so the Phase 0 criterion "no item is left at Verify" had no gate.
        "decision left at Verify": control(
            compose(
                mutate("decisions", "\u2014 Verified", "\u2014 Verify"),
                mutate(
                    "roadmap",
                    (
                        "| 0 | Decisions lock and specification baseline | \u2014 | "
                        f"{roadmap_table(text)[0][1]} |"
                    ),
                    "| 0 | Decisions lock and specification baseline | \u2014 | Complete |",
                ),
            ),
            "is still at Verify",
        ),
        # D-161: a named limitation the roadmap never closes. The name is added
        # to DECISIONS.md so the control cannot pass by accident on a document
        # that happens to have no open limitations at all.
        "open limitation named nowhere in the roadmap": control(
            append(
                "decisions",
                "\n**limit_unclosed_by_the_roadmap** is still open. "
                "**Closing gate: `ROADMAP.md` Phase 4, before any prompt.**\n",
            ),
            "no Phase 4 work packet or exit criterion closes it",
        ),
        # D-161: the closing phase started while the box is still unticked.
        # This is the control that makes "closed before Phase 4 sends a prompt"
        # a check rather than an intention.
        "open limitation bypassed by its closing phase starting": control(
            compose(
                append(
                    "decisions",
                    "\n**limit_self_test_open** is still open. "
                    "**Closing gate: `ROADMAP.md` Phase 4, before any prompt.**\n",
                ),
                (
                    mutate(
                        "roadmap",
                        "- [x] **4.9 ",
                        "- [ ] **4.9 limit_self_test_open ",
                    )
                    if "- [x] **4.9 " in text
                    else mutate(
                        "roadmap",
                        "**4.9 Redaction gate",
                        "**4.9 limit_self_test_open Redaction gate",
                    )
                ),
                mutate(
                    "roadmap",
                    f"| 4 | Provider-neutral AI layer | 1 | {roadmap_table(text)[4][1]} |",
                    "| 4 | Provider-neutral AI layer | 1 | In progress |",
                ),
            ),
            "still on an unticked packet",
        ),
        # Phase 4 gate: 4.9 is worked first, so 4.1 may not be ticked ahead of it.
        "packet 4.1 ticked before the redaction gate 4.9": control(
            compose(
                (
                    mutate("roadmap", "- [x] **4.9 ", "- [ ] **4.9 ")
                    if "- [x] **4.9 " in text
                    else (lambda d: d)
                ),
                (
                    mutate("roadmap", "- [ ] **4.1 ", "- [x] **4.1 ")
                    if "- [ ] **4.1 " in text
                    else (
                        mutate("roadmap", "- [ ] **4.6 ", "- [x] **4.6 ")
                        if "- [ ] **4.6 " in text
                        else (lambda d: d)
                    )
                ),
            ),
            "is ticked while packet 4.9",
        ),
    }


def self_test(docs: dict[str, str], root: Path) -> int:
    """Corrupt the documents and prove each rule reports its own error.

    Document controls run the whole checker. Evidence controls run
    check_evidence_records in isolation with stubbed predicates, so a control
    cannot be satisfied by an unrelated rule noticing the same mutation, and
    so it still works on a repository that legitimately has evidence on disk.
    """
    baseline = run_checks(docs, root)
    if baseline:
        print("self-test: baseline is not clean, fix these first:")
        for line in baseline:
            print("  " + line)
        return 1

    cases: dict[str, Control] = dict(document_cases(docs["roadmap"], root))
    cases.update(evidence_cases(docs["roadmap"]))

    failures = 0
    for label, (mutation, runner, expected) in cases.items():
        try:
            mutated = mutation(docs)
        except AssertionError as exc:
            print(f"self-test ERROR  {label}: {exc}")
            failures += 1
            continue
        errors = runner(mutated)
        if any(expected in line for line in errors):
            print(f"self-test caught {label}")
            continue
        # Printing the errors matters as much as the verdict: a control that
        # produced nothing, or produced only unrelated noise, means its stub no
        # longer matches the repository and the control has stopped testing.
        print(f"self-test MISSED {label}: expected {expected!r}, got {errors!r}")
        failures += 1

    print(f"self-test: {len(cases) - failures}/{len(cases)} negative controls behaved")
    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Check the UNSQL contract documents for consistency."
    )
    parser.add_argument("--root", default=str(Path(__file__).resolve().parent.parent))
    parser.add_argument("--self-test", action="store_true", help="prove each check can fail")
    args = parser.parse_args(argv)
    root = Path(args.root)
    docs = load(root)
    if docs is None:
        return 1
    if args.self_test:
        return self_test(docs, root)
    errors = run_checks(docs, root)
    for line in errors:
        print("ERROR " + line)
    if errors:
        print(f"check_docs: {len(errors)} error(s)")
        return 1
    decisions = len(RE_DECISION_HEADER.findall(docs["decisions"]))
    phases = len(roadmap_table(docs["roadmap"]))
    packets = len(RE_PACKET_DEF.findall(docs["roadmap"]))
    print(f"check_docs: OK ({decisions} decisions, {phases} phases, {packets} packets)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
