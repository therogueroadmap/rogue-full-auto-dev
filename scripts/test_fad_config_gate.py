import sys
from pathlib import Path
import pytest
sys.path.insert(0, str(Path(__file__).parent))
import fad_config_gate as g  # noqa: E402

MISNAMED = ('fad.config.yml declares "version: 2" instead of "schema_version: 2": '
            "rename version to schema_version and rerun.")
LEGACY = {"ok": False, "code": "schema_legacy"}

@pytest.mark.parametrize("text,expected", [
    ("schema_version: 2\n", 2),
    ("version: 2\n", "misnamed"),
    ("schema_version: 2\nversion: 3\n", 2),
    ("project:\n  name: x\n", "legacy"),
    ("schema_version: 1\n", "legacy"),
    ("\ufeff# comment\nschema_version: 2\n", 2),
    ('schema_version: "2"\n', 2),
    ("schema_version: '2'\n", 2),
    ("schema_version: 2  # v2\n", 2),
    ("project:\n  version: 2\n", "legacy"),
    ("schema_version: 2\r\nrepos: []\r\n", 2),          # CRLF
    ("schema_version: two\nversion: 2\n", "misnamed"),  # non-int counts as absent
], ids=["v2", "version", "both", "none", "v1", "bom-comment", "dq", "sq", "trailing-comment",
        "indented-version", "crlf", "non-int"])
def test_config_check(tmp_path, text, expected):
    (tmp_path / "fad.config.yml").write_bytes(text.encode("utf-8"))
    out = g.config_check(tmp_path)
    if expected == "misnamed":
        assert out == {"ok": False, "code": "version_key_misnamed", "message": MISNAMED}
    elif expected == "legacy":
        assert out == LEGACY
    else:
        assert out == {"ok": True, "schema_version": expected, "project_root": str(tmp_path.resolve())}

def test_config_check_unreadable(tmp_path):
    with pytest.raises(OSError):
        g.config_check(tmp_path)

def test_find_project_root_nearest_and_none(tmp_path):
    (tmp_path / "fad.config.yml").write_text("schema_version: 2\n", encoding="utf-8")
    deep = tmp_path / ".fad" / "runs" / "K-1"; deep.mkdir(parents=True)
    assert g.find_project_root(deep) == tmp_path.resolve()
    mid = tmp_path / "sub"; (mid / "deep").mkdir(parents=True)
    (mid / "fad.config.yml").write_text("schema_version: 2\n", encoding="utf-8")
    assert g.find_project_root(mid / "deep") == mid.resolve()

def test_find_project_root_without_config(tmp_path):
    iso = tmp_path / "a" / "b"; iso.mkdir(parents=True)
    found = g.find_project_root(iso)
    assert found not in (iso.resolve(), iso.parent.resolve(), tmp_path.resolve())   # None unless a real ancestor has one


REPOS_YML = (
    "schema_version: 1\n"
    "repos:\n"
    "  - id: api\n"
    "    path: \"D:\\\\p\\\\api\"\n"
    "    role: backend\n"
    "  - id: web-app\n"
    "    role: \"frontend\"   # ui\n"
)
CONFIG_NO_ROLE = (
    "schema_version: 2\n"
    "project:\n"
    "  name: x\n"
    "repos:\n"
    "  - id: api\n"
    "    # keep this comment\n"
    "    path: \"D:\\\\p\\\\api\"\n"
    "    type: spring-boot\n"
    "  - id: \"web-app\"\n"
    "    path: \"D:\\\\p\\\\web\"\n"
    "tramos:\n"
    "  context_window: 200000\n"
)


def _write(tmp_path, config, repos=REPOS_YML):
    (tmp_path / "fad.config.yml").write_bytes(config.encode("utf-8"))
    if repos is not None:
        (tmp_path / "fad-repos.yml").write_bytes(repos.encode("utf-8"))
    return tmp_path


def _cfg(tmp_path):
    return (tmp_path / "fad.config.yml").read_bytes()


def test_config_check_project_root_is_absolute_resolved(tmp_path, monkeypatch):
    (tmp_path / "fad.config.yml").write_bytes(b"schema_version: 2\n")
    monkeypatch.chdir(tmp_path.parent)
    out = g.config_check(Path(tmp_path.name))
    assert out["project_root"] == str(tmp_path.resolve())
    assert Path(out["project_root"]).is_absolute()


def test_backfill_role_inserts_one_line_per_repo(tmp_path):
    _write(tmp_path, CONFIG_NO_ROLE)
    out = g.config_check(tmp_path)
    assert out["ok"] is True
    assert out["role_backfilled"] == [
        {"repo": "api", "role": "backend", "source": "manifest"},
        {"repo": "web-app", "role": "frontend", "source": "manifest"}]
    expected = (CONFIG_NO_ROLE
                .replace("  - id: api\n", "  - id: api\n    role: backend\n")
                .replace('  - id: "web-app"\n', '  - id: "web-app"\n    role: frontend\n'))
    assert _cfg(tmp_path).decode("utf-8") == expected
    again = g.config_check(tmp_path)
    assert "role_backfilled" not in again
    assert _cfg(tmp_path).decode("utf-8") == expected


def test_backfill_role_preserves_crlf_and_comments(tmp_path):
    cfg = CONFIG_NO_ROLE.replace("\n", "\r\n")
    _write(tmp_path, "\ufeff" + cfg)
    before = _cfg(tmp_path)
    out = g.config_check(tmp_path)
    after = _cfg(tmp_path)
    assert out["ok"] is True
    exp = (before.replace(b"  - id: api\r\n", b"  - id: api\r\n    role: backend\r\n")
           .replace(b'  - id: "web-app"\r\n', b'  - id: "web-app"\r\n    role: frontend\r\n'))
    assert after == exp
    assert after.startswith(b"\xef\xbb\xbf")
    assert b"# keep this comment\r\n" in after
    assert after.count(b"\r\n") == before.count(b"\r\n") + 2
    assert after.count(b"\n") == after.count(b"\r\n")


def test_backfill_role_keeps_existing_role_untouched(tmp_path):
    cfg = CONFIG_NO_ROLE.replace("  - id: api\n", "  - id: api\n    role: backend\n")
    _write(tmp_path, cfg)
    out = g.config_check(tmp_path)
    assert out["role_backfilled"] == [{"repo": "web-app", "role": "frontend", "source": "manifest"}]
    expected = cfg.replace('  - id: "web-app"\n', '  - id: "web-app"\n    role: frontend\n')
    assert _cfg(tmp_path).decode("utf-8") == expected


def test_backfill_role_noop_when_all_have_role(tmp_path):
    cfg = ("schema_version: 2\nrepos:\n  - id: api\n    role: backend\n"
           "  - id: web\n    role: frontend\n")
    _write(tmp_path, cfg, repos=None)
    before = _cfg(tmp_path)
    out = g.config_check(tmp_path)
    assert out == {"ok": True, "schema_version": 2, "project_root": str(tmp_path.resolve())}
    assert _cfg(tmp_path) == before


def test_backfill_role_missing_repos_yml(tmp_path):
    _write(tmp_path, CONFIG_NO_ROLE, repos=None)
    before = _cfg(tmp_path)
    out = g.config_check(tmp_path)
    assert out["ok"] is False
    assert out["code"] == "role_missing"
    assert 'repo "web-app"' in out["message"]  # api resolves by type, web-app has none
    assert "by hand" in out["message"]
    assert _cfg(tmp_path) == before


def test_backfill_role_repo_absent_in_repos_yml(tmp_path):
    only_api = "schema_version: 1\nrepos:\n  - id: api\n    role: backend\n"
    _write(tmp_path, CONFIG_NO_ROLE, repos=only_api)
    before = _cfg(tmp_path)
    out = g.config_check(tmp_path)
    assert out["ok"] is False
    assert out["code"] == "role_missing"
    assert 'repo "web-app"' in out["message"]
    assert _cfg(tmp_path) == before


def test_backfill_role_ambiguous_duplicate_id(tmp_path):
    cfg = "schema_version: 2\nrepos:\n  - id: api\n    path: a\n  - id: api\n    path: b\n"
    _write(tmp_path, cfg)
    before = _cfg(tmp_path)
    out = g.config_check(tmp_path)
    assert out["ok"] is False
    assert out["code"] == "role_missing"
    assert _cfg(tmp_path) == before


@pytest.mark.parametrize("cfg", [
    "schema_version: 2\nrepos: []\n",
], ids=["inline-empty"])
def test_backfill_role_unrecognized_block(tmp_path, cfg):
    _write(tmp_path, cfg)
    before = _cfg(tmp_path)
    out = g.config_check(tmp_path)
    assert out["ok"] is True
    assert "role_backfilled" not in out
    assert _cfg(tmp_path) == before


def test_backfill_role_last_line_without_eol(tmp_path):
    _write(tmp_path, "schema_version: 2\nrepos:\n  - id: api",
           repos="schema_version: 1\nrepos:\n  - id: api\n    role: backend\n")
    out = g.config_check(tmp_path)
    assert out["ok"] is True
    assert _cfg(tmp_path).decode("utf-8") == (
        "schema_version: 2\nrepos:\n  - id: api\n    role: backend\n")


def test_backfill_role_not_applied_when_schema_invalid(tmp_path):
    _write(tmp_path, "version: 2\nrepos:\n  - id: api\n")
    before = _cfg(tmp_path)
    out = g.config_check(tmp_path)
    assert out["code"] == "version_key_misnamed"
    assert _cfg(tmp_path) == before


def test_backfill_role_block_with_items_at_column_zero(tmp_path):
    _write(tmp_path, "schema_version: 2\nrepos:\n- id: api\n  path: x\ntramos: {}\n",
           repos="repos:\n- id: api\n  role: backend\n")
    out = g.config_check(tmp_path)
    assert out["role_backfilled"] == [{"repo": "api", "role": "backend", "source": "manifest"}]
    assert _cfg(tmp_path).decode("utf-8") == (
        "schema_version: 2\nrepos:\n- id: api\n  role: backend\n  path: x\ntramos: {}\n")


@pytest.mark.parametrize("empty", ["role:", 'role: ""', "role:   # todo"])
def test_backfill_role_empty_value_is_role_missing(tmp_path, empty):
    cfg = f"schema_version: 2\nrepos:\n  - id: api\n    {empty}\n"
    _write(tmp_path, cfg)
    out = g.config_check(tmp_path)
    assert out["ok"] is False and out["code"] == "role_missing"
    assert _cfg(tmp_path).decode("utf-8") == cfg


def test_backfill_write_failure_leaves_no_tmp_file(tmp_path, monkeypatch):
    _write(tmp_path, CONFIG_NO_ROLE)
    before = _cfg(tmp_path)

    def boom(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(g.os, "replace", boom)
    with pytest.raises(OSError):
        g.config_check(tmp_path)
    assert _cfg(tmp_path) == before
    assert [p.name for p in tmp_path.iterdir() if p.suffix == ".tmp"] == []


MAP_CFG = (
    "schema_version: 2\n"
    "repos:\n"
    "  api:\n"
    '    path: "D:/x/api"\n'
    "    type: spring-boot\n"
    "    stack:\n"
    "      type: ignored-nested\n"
    "\n"
    "  # comment between repos\n"
    "  mobile:\n"
    '    path: "D:/x/mobile"\n'
    "    type: flutter\n"
    "tramos:\n"
    "  closure: { model: haiku }\n"
)
NAME_MANIFEST = (
    "version: 1\n"
    "repos:\n"
    "  - name: api\n"
    "    type: spring-boot\n"
    "  - name: mobile\n"
    "    type: flutter\n"
)
MAP_EXPECTED = (MAP_CFG
                .replace("  api:\n", "  api:\n    role: backend\n")
                .replace("  mobile:\n", "  mobile:\n    role: frontend\n"))
TYPE_RESULT = [{"repo": "api", "role": "backend", "source": "type"},
               {"repo": "mobile", "role": "frontend", "source": "type"}]


def test_backfill_map_format_from_type(tmp_path):
    _write(tmp_path, MAP_CFG, repos=NAME_MANIFEST)
    out = g.config_check(tmp_path)
    assert out["ok"] is True
    assert out["role_backfilled"] == TYPE_RESULT
    assert _cfg(tmp_path).decode("utf-8") == MAP_EXPECTED
    assert "role_backfilled" not in g.config_check(tmp_path)
    assert _cfg(tmp_path).decode("utf-8") == MAP_EXPECTED


def test_backfill_name_manifest_role_wins_over_type(tmp_path):
    cfg = "schema_version: 2\nrepos:\n  - id: mobile\n    type: flutter\n"
    manifest = "repos:\n  - name: mobile\n    role: backend\n"
    _write(tmp_path, cfg, repos=manifest)
    out = g.config_check(tmp_path)
    assert out["role_backfilled"] == [
        {"repo": "mobile", "role": "backend", "source": "manifest"}]


def test_backfill_map_crlf_preserved(tmp_path):
    _write(tmp_path, MAP_CFG.replace("\n", "\r\n"), repos=NAME_MANIFEST)
    out = g.config_check(tmp_path)
    assert out["ok"] is True
    assert _cfg(tmp_path) == MAP_EXPECTED.replace("\n", "\r\n").encode("utf-8")


def test_backfill_unknown_type_is_role_missing(tmp_path):
    cfg = "schema_version: 2\nrepos:\n  legacy:\n    type: cobol\n"
    _write(tmp_path, cfg, repos="repos:\n  - name: legacy\n    type: cobol\n")
    before = _cfg(tmp_path)
    out = g.config_check(tmp_path)
    assert out["ok"] is False and out["code"] == "role_missing"
    assert _cfg(tmp_path) == before


def test_backfill_type_without_manifest(tmp_path):
    _write(tmp_path, MAP_CFG, repos=None)
    out = g.config_check(tmp_path)
    assert out["ok"] is True
    assert out["role_backfilled"] == TYPE_RESULT
    assert _cfg(tmp_path).decode("utf-8") == MAP_EXPECTED


def test_backfill_nested_type_not_used(tmp_path):
    cfg = "schema_version: 2\nrepos:\n  api:\n    path: x\n    stack:\n      type: spring-boot\n"
    _write(tmp_path, cfg, repos=None)
    out = g.config_check(tmp_path)
    assert out["ok"] is False and out["code"] == "role_missing"


def test_backfill_map_quoted_key_does_not_leak_role_to_previous_repo(tmp_path):
    cfg = ("schema_version: 2\nrepos:\n"
           "  api:\n    type: spring-boot\n"
           '  "web-app":\n    type: nextjs\n    role: frontend\n')
    manifest = ("version: 1\nrepos:\n  - name: api\n    type: spring-boot\n"
                "  - name: web-app\n    type: nextjs\n")
    _write(tmp_path, cfg, repos=manifest)
    out = g.config_check(tmp_path)
    assert out["role_backfilled"] == [
        {"repo": "api", "role": "backend", "source": "type"}]
    assert _cfg(tmp_path).decode("utf-8") == cfg.replace(
        "  api:\n", "  api:\n    role: backend\n")
