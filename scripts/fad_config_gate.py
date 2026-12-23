"""Config gate for FAD: detects the schema version of fad.config.yml (stdlib only)."""
import os
import re
import tempfile
from pathlib import Path

CONFIG_NAME = "fad.config.yml"
_KEY_RE = r'^{key}\s*:\s*(?:"(\d+)"|\'(\d+)\'|(\d+))\s*(?:#.*)?$'
_REPOS_LINE_RE = re.compile(r"^repos\s*:\s*(?:#.*)?$")
_ITEM_RE = re.compile(
    r"""^(\s*-\s+)id:\s*(?:"([^"]*)"|'([^']*)'|([^\s#]+))\s*(?:#.*)?$""")
_NAME_ITEM_RE = re.compile(
    r"""^(\s*-\s+)name:\s*(?:"([^"]*)"|'([^']*)'|([^\s#]+))\s*(?:#.*)?$""")
_MAP_KEY_RE = re.compile(
    r"""^(\s+)(?:"([^"]+)"|'([^']+)'|([A-Za-z0-9_][A-Za-z0-9_.-]*))\s*:\s*(?:#.*)?$""")
_TYPE_ROLE = {
    "spring-boot": "backend", "node-express": "backend",
    "nextjs": "frontend", "react-vite-ts": "frontend", "react-vite-js": "frontend",
    "angular": "frontend", "flutter": "frontend",
}
_ROLE_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*$")


def find_project_root(start: Path) -> "Path | None":
    """Return the nearest directory (start or a parent) containing fad.config.yml.

    The returned path is absolute and resolved.
    """
    start = Path(start).resolve()
    for d in (start, *start.parents):
        if (d / CONFIG_NAME).is_file():
            return d
    return None


def _top_level_int(lines, key):
    pat = re.compile(_KEY_RE.format(key=key))
    for line in lines:
        if not line or line[0] in " \t#":
            continue
        if line.startswith(key):
            m = pat.match(line.rstrip())
            if m:
                return int(next(g for g in m.groups() if g is not None))
    return None


def _strip_eol(line):
    return line.rstrip("\r\n")


def _repos_block(lines):
    """Return (start, end) line indexes of the top-level repos: block, or None."""
    for i, line in enumerate(lines):
        if _REPOS_LINE_RE.match(_strip_eol(line)):
            end = len(lines)
            for j in range(i + 1, len(lines)):
                body = _strip_eol(lines[j])
                if body.strip() and not body.lstrip().startswith("#") and body[0] not in " \t-":
                    end = j
                    break
            return i + 1, end
    return None


def _repo_items(lines, start, end):
    """Return [(id, line_index, key_column, range_end)] for each repo item in the block.

    An item is '- id: X', '- name: X' (when the item has no id) or a map key 'X:' with
    no value at the first indentation of the block. key_column is the column of the
    item's direct children.
    """
    first = next((_strip_eol(lines[i]) for i in range(start, end)
                  if _strip_eol(lines[i]).strip()
                  and not _strip_eol(lines[i]).lstrip().startswith("#")), None)
    if first is None:
        return []
    is_list = first.lstrip().startswith("-")
    map_indent = len(first) - len(first.lstrip())
    found = []  # (id, line_index, key_column, kind)
    for i in range(start, end):
        body = _strip_eol(lines[i])
        m = _ITEM_RE.match(body)
        if m:
            found.append((next(g for g in m.groups()[1:] if g is not None), i, len(m.group(1)), "id"))
            continue
        m = _NAME_ITEM_RE.match(body)
        if m:
            found.append((next(g for g in m.groups()[1:] if g is not None), i, len(m.group(1)), "name"))
            continue
        if not is_list:
            m = _MAP_KEY_RE.match(body)
            if m and len(m.group(1)) == map_indent:
                found.append((next(g for g in m.groups()[1:] if g is not None), i, -1, "map"))
    items = []
    for k, (rid, i, col, kind) in enumerate(found):
        stop = found[k + 1][1] if k + 1 < len(found) else end
        if kind == "map":
            col = next((len(b) - len(b.lstrip()) for b in map(_strip_eol, lines[i + 1:stop])
                        if b.strip() and not b.lstrip().startswith("#")), map_indent + 2)
        elif kind == "name" and any(re.match(r"id\s*:", _strip_eol(lines[j])[col:])
                                    and _strip_eol(lines[j]).startswith(" " * col)
                                    for j in range(i + 1, stop)):
            continue
        items.append((rid, i, col, stop))
    return items


def _item_value(lines, item, key):
    """Return the value of a direct child key: None if absent, "" if present but empty."""
    _, i, col, stop = item
    value_re = re.compile(
        r"^" + key + r"""\s*:\s*(?:"([^"]*)"|'([^']*)'|([^\s#]+))\s*(?:#.*)?$""")
    empty_re = re.compile(r"^" + key + r"\s*:\s*(?:#.*)?$")
    for j in range(i + 1, stop):
        body = _strip_eol(lines[j])
        if not body.startswith(" " * col) or body[col:col + 1] in (" ", "\t"):
            continue
        m = value_re.match(body[col:])
        if m:
            return next(g for g in m.groups() if g is not None)
        if empty_re.match(body[col:]):
            return ""
    return None


def _item_role(lines, item):
    """Return the role value of an item: None if absent, "" if present but empty."""
    return _item_value(lines, item, "role")


def _read_items(path):
    """Return (lines, items) of a YAML file; items is empty without a recognizable repos block."""
    text = path.read_bytes().decode("utf-8", errors="replace")
    lines = text.splitlines(keepends=True)
    block = _repos_block(lines)
    return lines, ([] if block is None else _repo_items(lines, *block))


def _backfill_roles(root):
    """Complete missing role lines of fad.config.yml from fad-repos.yml.

    Returns None (nothing to do), a list of {"repo", "role"} (file patched) or an
    error dict (nothing written).
    """
    cfg_path = root / CONFIG_NAME
    lines, items = _read_items(cfg_path)
    missing = [it for it in items if _item_role(lines, it) in (None, "")]
    if not missing:
        return None
    repos_path = root / "fad-repos.yml"
    manifest = _read_items(repos_path) if repos_path.is_file() else None
    inserts, done = [], []
    for item in missing:
        rid, i, col, _ = item
        reason, role, source = None, None, None
        if _item_role(lines, item) == "":
            reason = "empty role value"
        elif col == 0 or sum(1 for x in items if x[0] == rid) != 1:
            reason = "ambiguous block"
        else:
            mitem, mtype = None, None
            if manifest is None:
                reason = "fad-repos.yml not found"
            else:
                same = [x for x in manifest[1] if x[0] == rid]
                if not same:
                    reason = "id not found in fad-repos.yml"
                elif len(same) > 1:
                    reason = "id duplicated in fad-repos.yml"
                else:
                    mitem = same[0]
                    mrole = _item_role(manifest[0], mitem)
                    if mrole and _ROLE_NAME_RE.match(mrole):
                        role, source = mrole, "manifest"
                    else:
                        reason = "no valid role in fad-repos.yml"
                    mtype = _item_value(manifest[0], mitem, "type")
            if role is None:
                ctype = _item_value(lines, item, "type")
                mapped = _TYPE_ROLE.get(ctype or mtype or "")
                if mapped:
                    role, source, reason = mapped, "type", None
        if reason:
            return {"ok": False, "code": "role_missing", "message": (
                f'repo "{rid}" in fad.config.yml has no role and it could not be '
                f'completed ({reason}): add "role: backend" or "role: frontend" to '
                "that repo block by hand and rerun.")}
        inserts.append((i, col, role))
        done.append({"repo": rid, "role": role, "source": source})
    crlf = sum(1 for ln in lines if ln.endswith("\r\n"))
    lf = sum(1 for ln in lines if ln.endswith("\n") and not ln.endswith("\r\n"))
    default_eol = "\r\n" if crlf > lf else "\n"
    for i, col, role in sorted(inserts, reverse=True):
        line = lines[i]
        eol = line[len(_strip_eol(line)):]
        if not eol:
            eol = default_eol
            lines[i] = line + eol
        lines.insert(i + 1, " " * col + f"role: {role}" + eol)
    fd, tmp_name = tempfile.mkstemp(prefix=CONFIG_NAME + ".", suffix=".tmp", dir=root)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write("".join(lines).encode("utf-8"))
        os.replace(tmp_name, cfg_path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return done


def config_check(root: Path) -> dict:
    """Check the schema version of <root>/fad.config.yml and backfill missing repo roles.

    Raises OSError if unreadable or unwritable.
    """
    root = Path(root).resolve()
    text = (root / CONFIG_NAME).read_bytes().decode("utf-8", errors="replace")
    if text.startswith("﻿"):
        text = text[1:]
    lines = text.splitlines()
    schema = _top_level_int(lines, "schema_version")
    if schema is not None:
        if schema >= 2:
            out = {"ok": True, "schema_version": schema, "project_root": str(root)}
            patch = _backfill_roles(root)
            if patch is None:
                return out
            if isinstance(patch, dict):
                return patch
            return {**out, "role_backfilled": patch}
        return {"ok": False, "code": "schema_legacy"}
    version = _top_level_int(lines, "version")
    if version is not None:
        return {
            "ok": False,
            "code": "version_key_misnamed",
            "message": (f'fad.config.yml declares "version: {version}" instead of '
                        f'"schema_version: {version}": rename version to '
                        "schema_version and rerun."),
        }
    return {"ok": False, "code": "schema_legacy"}
