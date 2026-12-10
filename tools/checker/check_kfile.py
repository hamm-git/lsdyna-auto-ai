"""L0 static checker for LS-DYNA keyword decks (no solver needed).

Parses the deck (following *INCLUDE), builds entity tables and cross-checks
references. Errors = deck will almost surely fail; warnings = review needed.

Usage:  python check_kfile.py main.k [--json report.json] [--fragment]
Exit code 0 = no errors (warnings allowed), 1 = errors found.
"""
import argparse
import difflib
import json
import re
import sys
from pathlib import Path

# fixed field widths per keyword family (default: 10-char fields)
WIDTHS = {
    "NODE": [8, 16, 16, 16, 8, 8],
    "ELEMENT_SHELL": [8] * 10,
    "ELEMENT_SOLID": [8] * 10,
    "ELEMENT_BEAM": [8] * 10,
    "ELEMENT_SPH": [8, 8, 16],
    "ELEMENT_MASS": [8, 8, 16, 8],
}

KNOWN_PREFIXES = (
    "KEYWORD", "TITLE", "END", "INCLUDE", "COMMENT", "PARAMETER",
    "CONTROL_", "DATABASE_", "NODE", "ELEMENT_", "PART", "SECTION_", "MAT_",
    "EOS_", "HOURGLASS", "SET_", "CONTACT_", "BOUNDARY_", "INITIAL_", "LOAD_",
    "DEFINE_", "RIGIDWALL_", "CONSTRAINED_", "ALE_", "DAMPING_",
    "PERTURBATION", "INTERFACE_", "RAIL_", "AIRBAG", "SENSOR_", "TERMINATION",
)

# structural keywords that legitimately never appear in the manual index
ALWAYS_OK = {
    "KEYWORD", "TITLE", "END", "INCLUDE", "COMMENT", "PARAMETER",
    "PARAMETER_POSITION", "PARAMETER_EXPRESSION", "INCLUDE_TRANSFORM",
}

INDEX_PATH = (Path(__file__).resolve().parent.parent
              / "knowledge" / "manuals" / "keyword_index.json")


class Deck:
    def __init__(self):
        self.blocks = []          # (keyword, [datalines], file, lineno)
        self.nodes = set()
        self.dup_nodes = []
        self.elements = {}        # eid -> (etype, pid, [nids])
        self.dup_elems = []
        self.parts = {}           # pid -> dict(secid, mid, eosid, hgid)
        self.dup_parts = []
        self.sections = set()
        self.dup_sections = []
        self.mats = set()
        self.dup_mats = []
        self.mat_add_refs = []    # (target mid, loc) from *MAT_ADD_*
        self.eos = set()
        self.hourglass = set()
        self.curves = set()
        self.tables = set()
        self.nsets = set()
        self.psets = set()
        self.pset_members = []    # (sid, [pids], loc)
        self.segsets = set()
        self.segset_members = []  # (sid, [nids], loc)
        self.shsets = set()
        self.sosets = set()
        self.set_node_refs = []   # (sid, [nids]) for explicit lists
        self.mat_rho = {}         # mid -> rho
        self.endtim = None
        self.has_keyword_card = False
        self.has_end = False


def _fields(line, widths):
    if "," in line:
        return [f.strip() for f in line.split(",")]
    out = []
    pos = 0
    for w in widths:
        out.append(line[pos:pos + w].strip())
        pos += w
        if pos >= len(line):
            break
    # tail beyond declared widths, in 10s
    while pos < len(line):
        out.append(line[pos:pos + 10].strip())
        pos += 10
    return out


def _int(s, default=0):
    s = (s or "").strip()
    if not s:
        return default
    try:
        return int(s)
    except ValueError:
        try:
            return int(float(s))
        except ValueError:
            return default


def _float(s, default=0.0):
    s = (s or "").strip()
    if not s:
        return default
    # fortran style 1.0d-3
    s = s.replace("d", "e").replace("D", "E")
    try:
        return float(s)
    except ValueError:
        return default


def read_deck(path, deck, errors, seen=None):
    seen = seen or set()
    p = Path(path).resolve()
    if p in seen:
        errors.append(f"circular *INCLUDE of {p}")
        return
    seen.add(p)
    if not p.is_file():
        errors.append(f"include file not found: {path}")
        return
    kw = None
    data = []
    kw_line = 0
    text = p.read_text(encoding="ascii", errors="replace")
    lines = text.splitlines()
    for ln, raw in enumerate(lines, 1):
        line = raw.rstrip("\n")
        if line.startswith("$"):
            continue
        if line.startswith("*"):
            if kw is not None:
                deck.blocks.append((kw, data, str(p), kw_line))
            kw = line[1:].strip().upper()
            data = []
            kw_line = ln
            if kw == "KEYWORD":
                deck.has_keyword_card = True
            if kw == "END":
                deck.has_end = True
            continue
        if kw is None:
            if line.strip():
                errors.append(f"{p.name}:{ln}: data before first keyword: '{line[:40]}'")
            continue
        data.append(line)
    if kw is not None:
        deck.blocks.append((kw, data, str(p), kw_line))
    # resolve includes (after this file fully read)
    for kw, data, f, ln in list(deck.blocks):
        if kw.startswith("INCLUDE") and Path(f).resolve() == p:
            for d in data:
                inc = d.strip()
                if inc:
                    read_deck(p.parent / inc, deck, errors, seen)


def base_kw(kw):
    """strip _TITLE/_ID suffixes for family matching"""
    k = kw
    for suf in ("_TITLE", "_ID"):
        if k.endswith(suf):
            k = k[: -len(suf)]
    return k


def harvest(deck, errors, warnings):
    for kw, data, f, ln in deck.blocks:
        loc = f"{Path(f).name}:{ln}"
        bk = base_kw(kw)
        rows = data[title_or_id_offset(kw, data):]

        if bk == "NODE":
            for d in rows:
                fl = _fields(d, WIDTHS["NODE"])
                nid = _int(fl[0] if fl else "")
                if nid <= 0:
                    continue
                if nid in deck.nodes:
                    deck.dup_nodes.append(nid)
                deck.nodes.add(nid)

        elif bk in ("ELEMENT_SHELL", "ELEMENT_SOLID", "ELEMENT_BEAM"):
            nn = {"ELEMENT_SHELL": 4, "ELEMENT_SOLID": 8, "ELEMENT_BEAM": 3}[bk]
            prev_eid = None
            for d in rows:
                fl = _fields(d, WIDTHS[bk])
                filled = [x for x in fl if x.strip()]
                if (bk == "ELEMENT_SOLID" and len(filled) == 2
                        and prev_eid is not None):
                    # continuation card: n9/n10 of a 10-node tetrahedron
                    extra = [_int(x) for x in filled]
                    etype, pid, nids = deck.elements[prev_eid]
                    deck.elements[prev_eid] = (
                        etype, pid, nids + [n for n in extra if n > 0])
                    continue
                if len(fl) < 3:
                    continue
                eid, pid = _int(fl[0]), _int(fl[1])
                if eid <= 0:
                    continue
                nids = [_int(x) for x in fl[2:2 + nn]]
                nids = [n for n in nids if n > 0]
                if eid in deck.elements:
                    deck.dup_elems.append(eid)
                deck.elements[eid] = (bk, pid, nids)
                prev_eid = eid

        elif bk == "ELEMENT_SPH":
            for d in rows:
                fl = _fields(d, WIDTHS["ELEMENT_SPH"])
                if len(fl) < 2:
                    continue
                nid, pid = _int(fl[0]), _int(fl[1])
                if nid <= 0:
                    continue
                deck.elements[nid] = ("ELEMENT_SPH", pid, [nid])

        elif bk == "ELEMENT_MASS":
            for d in rows:
                fl = _fields(d, WIDTHS["ELEMENT_MASS"])
                if len(fl) >= 2:
                    nid = _int(fl[1])
                    if nid > 0:
                        deck.elements[_int(fl[0])] = ("ELEMENT_MASS", 0, [nid])

        elif bk == "PART":
            # PART: title line, then pid secid mid eosid hgid ...
            i = 0
            while i + 1 < len(rows) or (len(rows) == 2 and i == 0):
                if i + 1 >= len(rows):
                    break
                title, card = rows[i], rows[i + 1]
                fl = _fields(card, [10] * 8)
                pid = _int(fl[0] if fl else "")
                if pid > 0:
                    if pid in deck.parts:
                        deck.dup_parts.append(pid)
                    deck.parts[pid] = {
                        "secid": _int(fl[1] if len(fl) > 1 else ""),
                        "mid": _int(fl[2] if len(fl) > 2 else ""),
                        "eosid": _int(fl[3] if len(fl) > 3 else ""),
                        "hgid": _int(fl[4] if len(fl) > 4 else ""),
                        "title": title.strip(), "loc": loc,
                    }
                i += 2

        elif bk.startswith("SECTION_"):
            if rows:
                secid = _int(_fields(rows[0], [10] * 8)[0])
                if secid in deck.sections:
                    deck.dup_sections.append(secid)
                deck.sections.add(secid)

        elif bk.startswith("MAT_ADD_"):
            # defines nothing; references an existing material by MID
            if rows:
                deck.mat_add_refs.append((_int(_fields(rows[0], [10] * 8)[0]), loc))

        elif bk.startswith("MAT_"):
            if rows:
                fl = _fields(rows[0], [10] * 8)
                mid = _int(fl[0])
                if mid in deck.mats:
                    deck.dup_mats.append(mid)
                deck.mats.add(mid)
                deck.mat_rho[mid] = _float(fl[1] if len(fl) > 1 else "")

        elif bk.startswith("EOS_"):
            if rows:
                deck.eos.add(_int(_fields(rows[0], [10] * 8)[0]))

        elif bk == "HOURGLASS":
            if rows:
                deck.hourglass.add(_int(_fields(rows[0], [10] * 8)[0]))

        elif bk == "DEFINE_CURVE":
            if rows:
                deck.curves.add(_int(_fields(rows[0], [10] * 8)[0]))

        elif bk == "DEFINE_TABLE":
            if rows:
                deck.tables.add(_int(_fields(rows[0], [10] * 8)[0]))

        elif bk in ("SET_NODE_LIST", "SET_NODE"):
            if rows:
                sid = _int(_fields(rows[0], [10] * 8)[0])
                deck.nsets.add(sid)
                nids = []
                for d in rows[1:]:
                    nids += [_int(x) for x in _fields(d, [10] * 8) if _int(x) > 0]
                deck.set_node_refs.append((sid, nids, loc))

        elif bk == "SET_NODE_LIST_GENERATE":
            if rows:
                deck.nsets.add(_int(_fields(rows[0], [10] * 8)[0]))

        elif bk == "SET_PART_LIST":
            if rows:
                sid = _int(_fields(rows[0], [10] * 8)[0])
                deck.psets.add(sid)
                pids = []
                for d in rows[1:]:
                    pids += [_int(x) for x in _fields(d, [10] * 8) if _int(x) > 0]
                deck.pset_members.append((sid, pids, loc))

        elif bk == "SET_SEGMENT":
            if rows:
                sid = _int(_fields(rows[0], [10] * 8)[0])
                deck.segsets.add(sid)
                nids = []
                for d in rows[1:]:
                    # n1..n4 are the first four 10-col fields of each row
                    nids += [_int(x) for x in _fields(d, [10] * 8)[:4] if _int(x) > 0]
                deck.segset_members.append((sid, nids, loc))

        elif bk == "SET_SHELL_LIST":
            if rows:
                deck.shsets.add(_int(_fields(rows[0], [10] * 8)[0]))

        elif bk == "SET_SOLID_LIST":
            if rows:
                deck.sosets.add(_int(_fields(rows[0], [10] * 8)[0]))

        elif bk == "CONTROL_TERMINATION":
            if rows:
                deck.endtim = _float(_fields(rows[0], [10] * 8)[0])


def title_or_id_offset(kw, rows):
    """number of leading non-data lines for _TITLE/_ID variants"""
    if kw.endswith("_TITLE") or kw.endswith("_ID"):
        return 1
    return 0


def load_known_keyword_names():
    """Keyword names from knowledge/manuals/keyword_index.json, or None when
    the index is unavailable (manuals not fetched) - checks degrade to
    prefix matching then."""
    if not INDEX_PATH.is_file():
        return None
    try:
        idx = json.loads(INDEX_PATH.read_text(encoding="utf-8"))
    except Exception:
        return None
    if not isinstance(idx, dict) or not idx:
        return None
    names = set()
    for key, val in idx.items():
        if key in ("contact_variants", "contact_card_pages"):
            continue          # metadata keys, not keyword names
        names.add(key)
        if "/" in key:        # e.g. "MAT_024/*MAT_PIECEWISE_LINEAR_PLASTICITY"
            names.add(key.split("/", 1)[1].lstrip("*").upper())
    variants = idx.get("contact_variants")
    if isinstance(variants, list):
        names.update("CONTACT_" + str(v).upper() for v in variants)
    return names


# keyword families whose data cards are all 10-char fixed-width fields
# (excludes NODE/ELEMENT_* [8/16-char], DEFINE_CURVE points [20-char],
#  PART/TITLE/INCLUDE [free text lines])
ALIGN10_PREFIXES = (
    "CONTROL_", "DATABASE_", "SECTION_", "MAT_", "EOS_", "HOURGLASS",
    "CONTACT_", "BOUNDARY_", "INITIAL_", "LOAD_", "SET_",
)


def _piece_is_complete_number(piece):
    """A column-slice piece is a self-contained value: starts with sign/digit
    (a leading '.' or 'E' means a value was cut mid-mantissa/exponent by the
    field boundary) and parses as a number."""
    if not re.match(r"^[+-]?\d", piece):
        return False
    try:
        float(piece.replace("d", "e").replace("D", "E"))
        return True
    except ValueError:
        return False


def check_fixed_alignment(deck, errors, warnings=None):
    """Detect fixed-width misalignment on 10-column cards. The solver reads by
    columns, so a whitespace token crossing a field boundary is fine when the
    boundary happens to butt two complete values together (e.g. field 4 ending
    '...0.0' followed by a full-width '1.000000E8' in field 5). It is an error
    when slicing at the boundaries cuts a value apart (e.g. a 9-char ENDTIM
    shifting the card left so field 5 becomes '.000000E8') - then the solver
    silently reads different values than intended."""
    for kw, data, f, ln in deck.blocks:
        bk = base_kw(kw)
        if bk == "DEFINE_CURVE":
            # data pairs use 20-column fields (A(20) O(20)); a token cut at a
            # 20-column boundary means the curve values are misread as well
            if warnings is not None:
                _check_curve_alignment(kw, data, f, ln, warnings)
            continue
        if not any(bk.startswith(p) for p in ALIGN10_PREFIXES):
            continue
        loc = f"{Path(f).name}:{ln}"
        off = title_or_id_offset(kw, data)
        hits = 0
        for i, dline in enumerate(data[off:]):
            if "," in dline:          # free (comma) format line
                continue
            for m in re.finditer(r"\S+", dline):
                s, e = m.start(), m.end()
                if s // 10 == (e - 1) // 10:
                    continue          # token stays inside one 10-char field
                # slice the token at every 10-column boundary it crosses
                pieces, p = [], s
                while p < e:
                    q = min(e, (p // 10 + 1) * 10)
                    pieces.append(m.group()[p - s:q - s])
                    p = q
                if all(_piece_is_complete_number(pc) for pc in pieces):
                    continue          # fully packed adjacent values: legal
                errors.append(
                    f"{kw} ({loc}) data card {i + 1}: token '{m.group()[:24]}'"
                    f" spans a 10-column field boundary (cols {s + 1}-{e}) and"
                    f" splits into {pieces} - fixed-width misalignment, solver"
                    f" will misread fields")
                hits += 1
                break
            if hits >= 3:
                break


def _check_curve_alignment(kw, data, f, ln, warnings):
    """*DEFINE_CURVE data pairs: 20-column A/O fields. Flag tokens cut at a
    20-column boundary (warning level - values would be misread)."""
    loc = f"{Path(f).name}:{ln}"
    off = title_or_id_offset(kw, data)
    for i, dline in enumerate(data[off + 1:], start=1):   # skip the header card
        if not dline.strip() or "," in dline:
            continue
        for m in re.finditer(r"\S+", dline):
            s, e = m.start(), m.end()
            if s // 20 == (e - 1) // 20:
                continue
            pieces, p = [], s
            while p < e:
                q = min(e, (p // 20 + 1) * 20)
                pieces.append(m.group()[p - s:q - s])
                p = q
            if all(_piece_is_complete_number(pc) for pc in pieces):
                continue
            warnings.append(
                f"{kw} ({loc}) data pair {i}: token '{m.group()[:24]}' crosses "
                f"the 20-column A/O boundary and splits into {pieces} - "
                f"curve values may be misread")
            break


def crosscheck(deck, errors, warnings, fragment=False):
    if not deck.has_keyword_card:
        errors.append("missing *KEYWORD as first card")
    if not deck.has_end:
        warnings.append("missing *END terminator (solver tolerates it, but add one)")
    if deck.endtim is None and not fragment:
        errors.append("no *CONTROL_TERMINATION card")
    elif deck.endtim is not None and deck.endtim <= 0:
        errors.append(f"*CONTROL_TERMINATION ENDTIM={deck.endtim:g} must be > 0")

    # energy-quality prerequisites: without these, L2 gates G3-G5 have no data
    # and parse_results can only report WARN
    present = {base_kw(kw) for kw, _, _, _ in deck.blocks}
    if not fragment and "CONTROL_ENERGY" not in present:
        warnings.append("missing *CONTROL_ENERGY (HGEN=2 RWEN=2 SLNTEN=2 RYLEN=2) - "
                        "energy quality gates will have no data")
    if not fragment and "DATABASE_GLSTAT" not in present:
        warnings.append("missing *DATABASE_GLSTAT - L2 energy/mass checks impossible")

    if deck.dup_nodes:
        warnings.append(f"{len(deck.dup_nodes)} duplicate node ids (first: {deck.dup_nodes[:5]})")
    if deck.dup_elems:
        warnings.append(f"{len(deck.dup_elems)} duplicate element ids (first: {deck.dup_elems[:5]})")
    for what, ids in (("PART", deck.dup_parts), ("MAT", deck.dup_mats),
                      ("SECTION", deck.dup_sections)):
        if ids:
            errors.append(f"duplicate {what} ids defined twice: {sorted(set(ids))[:5]}")

    # *MAT_ADD_* must reference a defined material
    for mid, loc in deck.mat_add_refs:
        if mid not in deck.mats:
            errors.append(f"*MAT_ADD_* ({loc}): target MID {mid} is not defined "
                          f"(defined mats: {sorted(deck.mats)})")

    # parts -> section / material
    used_pids = set()
    for pid, pt in deck.parts.items():
        if pt["secid"] not in deck.sections:
            errors.append(f"PART {pid} ('{pt['title']}') references missing SECTION {pt['secid']}")
        if pt["mid"] not in deck.mats:
            errors.append(f"PART {pid} ('{pt['title']}') references missing MAT {pt['mid']}")
        if pt["eosid"] and pt["eosid"] not in deck.eos:
            errors.append(f"PART {pid} references missing EOS {pt['eosid']}")
        if pt["hgid"] and pt["hgid"] not in deck.hourglass:
            errors.append(f"PART {pid} references missing HOURGLASS {pt['hgid']}")

    # elements -> part, nodes
    bad_pid, bad_nid = 0, 0
    for eid, (etype, pid, nids) in deck.elements.items():
        if etype not in ("ELEMENT_MASS",) and pid not in deck.parts:
            bad_pid += 1
            if bad_pid <= 3:
                errors.append(f"{etype} {eid} references missing PART {pid}")
        used_pids.add(pid)
        for n in nids:
            if n not in deck.nodes:
                bad_nid += 1
                if bad_nid <= 3:
                    errors.append(f"{etype} {eid} references missing NODE {n}")
    if bad_pid > 3:
        errors.append(f"... {bad_pid} elements total with missing parts")
    if bad_nid > 3:
        errors.append(f"... {bad_nid} element-node references missing in total")

    for pid in deck.parts:
        if pid not in used_pids:
            warnings.append(f"PART {pid} has no elements")

    # node sets -> nodes
    for sid, nids, loc in deck.set_node_refs:
        missing = [n for n in nids if n not in deck.nodes]
        if missing:
            errors.append(f"SET_NODE {sid} ({loc}): {len(missing)} member nodes missing (first: {missing[:5]})")

    # part set / segment set members (warning level: field layout varies)
    for sid, pids, loc in deck.pset_members:
        missing = [p for p in pids if p not in deck.parts]
        if missing:
            warnings.append(f"SET_PART {sid} ({loc}): member parts not defined "
                            f"(first: {missing[:5]})")
    for sid, nids, loc in deck.segset_members:
        missing = [n for n in nids if n not in deck.nodes]
        if missing:
            warnings.append(f"SET_SEGMENT {sid} ({loc}): {len(missing)} member nodes "
                            f"missing (first: {missing[:5]})")

    # density sanity
    if not fragment:
        for mid, rho in deck.mat_rho.items():
            if rho <= 0:
                errors.append(f"MAT {mid} has non-positive density RO={rho:g}")

    # referenced ids in common cards
    for kw, rows, f, ln in deck.blocks:
        bk = base_kw(kw)
        off = title_or_id_offset(kw, rows)
        loc = f"{Path(f).name}:{ln}"
        rows2 = rows[off:]
        if bk.startswith("BOUNDARY_SPC_SET"):
            if rows2:
                nsid = _int(_fields(rows2[0], [10] * 8)[0])
                if nsid not in deck.nsets:
                    errors.append(f"{kw} ({loc}): missing node set {nsid}")
        elif bk.startswith("BOUNDARY_PRESCRIBED_MOTION_SET"):
            if rows2:
                fl = _fields(rows2[0], [10] * 8)
                nsid, lcid = _int(fl[0]), _int(fl[3] if len(fl) > 3 else "")
                if nsid not in deck.nsets:
                    errors.append(f"{kw} ({loc}): missing node set {nsid}")
                if lcid and lcid not in deck.curves:
                    errors.append(f"{kw} ({loc}): missing curve {lcid}")
        elif bk.startswith("BOUNDARY_PRESCRIBED_MOTION_RIGID"):
            if rows2:
                fl = _fields(rows2[0], [10] * 8)
                pid, lcid = _int(fl[0]), _int(fl[3] if len(fl) > 3 else "")
                if pid not in deck.parts:
                    errors.append(f"{kw} ({loc}): missing part {pid}")
                if lcid and lcid not in deck.curves:
                    errors.append(f"{kw} ({loc}): missing curve {lcid}")
        elif bk == "LOAD_BODY_Z" or bk == "LOAD_BODY_Y" or bk == "LOAD_BODY_X":
            if rows2:
                lcid = _int(_fields(rows2[0], [10] * 8)[0])
                if lcid and lcid not in deck.curves:
                    errors.append(f"{kw} ({loc}): missing curve {lcid}")
        elif bk.startswith("INITIAL_VELOCITY_GENERATION"):
            if rows2:
                fl = _fields(rows2[0], [10] * 8)
                sid, styp = _int(fl[0]), _int(fl[1] if len(fl) > 1 else "")
                ok = ((styp == 1 and sid in deck.psets) or
                      (styp == 2 and sid in deck.parts) or
                      (styp == 3 and sid in deck.nsets) or sid == 0)
                if not ok:
                    errors.append(f"{kw} ({loc}): ID {sid} not found for STYP={styp} "
                                  f"(1=part set, 2=part, 3=node set)")
        elif bk.startswith("CONTACT_") and not bk.startswith("CONTACT_ENTITY"):
            if rows2:
                fl = _fields(rows2[0], [10] * 8)
                pairs = [(_int(fl[0] if len(fl) > 0 else ""), _int(fl[2] if len(fl) > 2 else "")),
                         (_int(fl[1] if len(fl) > 1 else ""), _int(fl[3] if len(fl) > 3 else ""))]
                for sid, styp in pairs:
                    if sid == 0:
                        continue
                    ok = ((styp in (0, 1) and (sid in deck.segsets or sid in deck.shsets)) or
                          (styp == 2 and sid in deck.psets) or
                          (styp == 3 and sid in deck.parts) or
                          (styp == 4 and sid in deck.nsets) or
                          (styp == 5) or (styp == 6 and sid in deck.psets))
                    if not ok:
                        errors.append(f"{kw} ({loc}): surface id {sid} not found for type {styp} "
                                      f"(0/1=seg/shell set, 2=part set, 3=part, 4=node set)")

    # unknown / misspelled keywords: exact-name check against the manual index;
    # a wrong name inside a known family (e.g. SURFAC_TO_SURFAC missing an E,
    # which the prefix check alone would accept) is an error - the solver
    # rejects the card, so L0 should catch it without a solver round trip
    known_names = load_known_keyword_names()
    for kw, rows, f, ln in deck.blocks:
        bk = base_kw(kw)
        if bk in ALWAYS_OK or (known_names and bk in known_names):
            continue
        loc = f"{Path(f).name}:{ln}"
        in_family = any(bk.startswith(pfx) for pfx in KNOWN_PREFIXES)
        # R16 bookmark coverage: names like *DATABASE_BINARY_D3PLOT,
        # *BOUNDARY_SPC_SET or *LOAD_BODY_Z are documented under a broader
        # indexed keyword (DATABASE_BINARY, BOUNDARY_SPC, LOAD_BODY) with no
        # separate index entry. A prefix-extension of a >=2-token indexed
        # name is family-correct, not a typo (single-token prefixes like
        # CONTROL/CONTACT are deliberately excluded so in-family typos stay
        # errors).
        if known_names and any(
                n.count("_") >= 1 and bk.startswith(n + "_") for n in known_names):
            warnings.append(f"keyword *{kw} ({loc}) not in the manual index - "
                            f"documented under a broader entry, verify spelling")
            continue
        close = (difflib.get_close_matches(bk, known_names, n=1, cutoff=0.85)
                 if known_names else [])
        if close and close[0].split("_", 1)[0] == bk.split("_", 1)[0]:
            errors.append(f"misspelled keyword *{kw} ({loc}) - did you mean *{close[0]}?")
        elif not in_family:
            wide = (difflib.get_close_matches(bk, known_names, n=1, cutoff=0.6)
                    if known_names else [])
            hint = f" - did you mean *{wide[0]}?" if wide else ""
            errors.append(f"unrecognized keyword *{kw} ({loc}){hint}")
        else:
            # plausible family name but not in the R16 index (may be an older
            # or renamed keyword) - keep it a warning
            warnings.append(f"keyword *{kw} ({loc}) not in the manual index - "
                            f"verify spelling in the manual")


def check_fragment_cards(deck, errors):
    cards = [(kw, data, f, ln) for kw, data, f, ln in deck.blocks
             if base_kw(kw) not in ("KEYWORD", "TITLE", "END", "COMMENT")]
    if not cards:
        errors.append("fragment has no keyword card to check")
    seen = {"MAT": set(), "EOS": set()}
    for kw, data, f, ln in cards:
        bk = base_kw(kw)
        family = "MAT" if bk.startswith("MAT_") and not bk.startswith("MAT_ADD_") else (
            "EOS" if bk.startswith("EOS_") else None)
        if family is None:
            continue
        rows = data[title_or_id_offset(kw, data):]
        fields = _fields(rows[0], [10] * 8) if rows else []
        value = _int(fields[0]) if fields else 0
        loc = f"{Path(f).name}:{ln}"
        if value <= 0:
            errors.append(f"{kw} ({loc}): {family} ID must be a positive integer")
        elif value in seen[family]:
            errors.append(f"{kw} ({loc}): duplicate {family} ID {value}")
        seen[family].add(value)
        if family == "MAT":
            rho = _float(fields[1]) if len(fields) > 1 else 0.0
            if rho <= 0:
                errors.append(f"{kw} ({loc}): MAT {value} has non-positive density RO={rho:g}")


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("kfile")
    ap.add_argument("--json", dest="json_out")
    ap.add_argument("--fragment", action="store_true",
                    help="check an isolated keyword fragment without full-deck controls")
    a = ap.parse_args(argv)

    deck = Deck()
    errors, warnings = [], []
    read_deck(a.kfile, deck, errors)
    harvest(deck, errors, warnings)
    check_fixed_alignment(deck, errors, warnings)
    crosscheck(deck, errors, warnings, fragment=a.fragment)
    if a.fragment:
        check_fragment_cards(deck, errors)

    stats = {
        "nodes": len(deck.nodes), "elements": len(deck.elements),
        "parts": sorted(deck.parts), "sections": sorted(deck.sections),
        "materials": sorted(deck.mats), "curves": sorted(deck.curves),
        "node_sets": sorted(deck.nsets), "part_sets": sorted(deck.psets),
        "endtim": deck.endtim,
    }
    report = {"errors": errors, "warnings": warnings, "stats": stats,
              "verdict": "FAIL" if errors else "PASS"}
    if a.fragment:
        report["mode"] = "fragment"
        report["limitations"] = [
            "Generic static checks only; card-specific field order, allowed values, "
            "and some external references are not fully validated.",
            "No solver initialization, physical validation, or material calibration.",
        ]
    if a.json_out:
        Path(a.json_out).write_text(json.dumps(report, indent=2), encoding="utf-8")

    print(f"== check_kfile: {a.kfile} ==")
    print(f"nodes={stats['nodes']} elements={stats['elements']} parts={stats['parts']} "
          f"mats={stats['materials']} endtim={stats['endtim']}")
    for e in errors:
        print(f"ERROR: {e}")
    for w in warnings:
        print(f"warn : {w}")
    if a.fragment:
        for limitation in report["limitations"]:
            print(f"scope: {limitation}")
    print(f"VERDICT: {report['verdict']} ({len(errors)} errors, {len(warnings)} warnings)")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
