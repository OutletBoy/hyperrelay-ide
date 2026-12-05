"""resolve_effects: file tools, move two-sided, canonicalization, anomalies."""
import tempfile
from pathlib import Path

import pytest

from server.engine_rebuild.confinement.effects import Effect, EffectSet, resolve_effects


@pytest.fixture()
def wd():
    return tempfile.mkdtemp()


def _paths(es, cls=None):
    return [e.path for e in es.effects if cls is None or e.effect_class == cls]


def test_file_write_yields_one_write_effect(wd):
    es = resolve_effects("file_write", {"path": "sub/x.py", "content": "hi"}, wd)
    assert es.tool_name == "file_write"
    assert not es.resolution_incomplete
    [eff] = es.effects
    assert eff.effect_class == "WRITE" and eff.source == "param"
    assert Path(eff.path).is_absolute()
    assert eff.path == str((Path(wd) / "sub/x.py").resolve())


def test_file_read_yields_read(wd):
    es = resolve_effects("file_read", {"path": "a.txt"}, wd)
    assert [e.effect_class for e in es.effects] == ["READ"]


def test_file_delete_yields_delete(wd):
    es = resolve_effects("file_delete", {"path": "a.txt"}, wd)
    assert [e.effect_class for e in es.effects] == ["DELETE"]


def test_move_is_two_sided(wd):
    es = resolve_effects("move_file", {"path": "src.txt", "dest": "d/dst.txt"}, wd)
    classes = sorted((e.effect_class, Path(e.path).name) for e in es.effects)
    assert classes == [("DELETE", "src.txt"), ("WRITE", "dst.txt")]


def test_relative_paths_resolve_against_working_dir(wd):
    es = resolve_effects("file_write", {"path": "./x/../y.py", "content": ""}, wd)
    assert es.effects[0].path == str((Path(wd) / "y.py").resolve())


def test_missing_path_param_is_incomplete_for_write_tools(wd):
    es = resolve_effects("file_write", {"content": "orphan"}, wd)
    assert es.resolution_incomplete is True
    assert es.effects == ()
    assert any("path" in n for n in es.notes)


def test_unknown_tool_without_paths_is_not_incomplete(wd):
    # A tool with no filesystem payload resolves to an EMPTY, COMPLETE set --
    # absence of effects is not an anomaly (spec: anomaly = got garbage, not
    # got nothing).
    es = resolve_effects("web_search", {"query": "hi"}, wd)
    assert es.effects == () and es.resolution_incomplete is False


def test_frozen_contract_shape():
    # The family-doc sec.2 contract fields, plus the T1-e1s R2 additive truthfulness
    # signal `analysis_skipped` (default False; internal, not on the SSE wire).
    import dataclasses
    assert {f.name for f in dataclasses.fields(EffectSet)} == {
        "tool_name", "effects", "hosts", "spawn_argv", "resolution_incomplete", "notes",
        "analysis_skipped",
        # homekeysearch: the roots a recursive read walks (default (); internal).
        "recursive_reads",
    }
    assert {f.name for f in dataclasses.fields(Effect)} == {"path", "effect_class", "source"}


# --- Task 2: shell best-effort extraction --------------------------------------


def test_bash_execute_effect_and_cwd(wd):
    es = resolve_effects("bash", {"command": "ls -la"}, wd)
    assert any(e.effect_class == "EXECUTE" and e.source == "cwd" for e in es.effects)
    assert es.resolution_incomplete is False
    assert es.spawn_argv  # outermost argv captured best-effort


def test_bash_read_verb_extracts_read_effect(wd):
    es = resolve_effects("bash", {"command": "cat .env"}, wd)
    reads = _paths(es, "READ")
    assert len(reads) == 1 and reads[0] == str((Path(wd) / ".env").resolve())
    # THE T0 boundary-closer: this is exactly the effect T1-c will feed to
    # is_secret_path, flipping T0's test_shell_secret_read_is_NOT_closed_by_t0.


def test_bash_copy_is_read_plus_write(wd):
    es = resolve_effects("bash", {"command": "cp a.txt b/c.txt"}, wd)
    assert _paths(es, "READ") == [str((Path(wd) / "a.txt").resolve())]
    assert _paths(es, "WRITE") == [str((Path(wd) / "b/c.txt").resolve())]


def test_bash_mv_is_delete_plus_write(wd):
    es = resolve_effects("bash", {"command": "mv old.txt new.txt"}, wd)
    assert _paths(es, "DELETE") == [str((Path(wd) / "old.txt").resolve())]
    assert _paths(es, "WRITE") == [str((Path(wd) / "new.txt").resolve())]


def test_unknown_verb_yields_no_file_effect_but_not_incomplete(wd):
    es = resolve_effects("bash", {"command": "npm install"}, wd)
    assert _paths(es, "READ") == [] and _paths(es, "WRITE") == []
    assert es.resolution_incomplete is False   # scope boundary 2: accepted fail-open
    assert any("npm" in n for n in es.notes)   # but NOTED, honestly


def test_parse_failure_is_incomplete(wd):
    # The apostrophe class that broke the tokenizer (ADR-056 context) must
    # surface as resolution_incomplete, mirroring the sealed floor's posture.
    es = resolve_effects("bash", {"command": "cat /home/Bob's Files/x"}, wd)
    assert es.resolution_incomplete is True


def test_flags_are_not_paths(wd):
    es = resolve_effects("bash", {"command": "cat -n notes.txt"}, wd)
    assert _paths(es, "READ") == [str((Path(wd) / "notes.txt").resolve())]


# --- secret-hardening tests (Helper contract-review issue 1) -------------------


def test_posix_absolute_path_is_extracted_not_skipped(wd):
    es = resolve_effects("bash", {"command": "cat /etc/passwd"}, wd)
    reads = _paths(es, "READ")
    assert len(reads) == 1 and reads[0].replace("\\", "/").endswith("etc/passwd")


def test_gitbash_drive_form_translates(wd):
    from server.engine_rebuild.confinement.effects import _translate_posix_drive
    assert _translate_posix_drive("/c/Users/alex/.ssh/id_rsa") == "C:/Users/alex/.ssh/id_rsa"
    assert _translate_posix_drive("/mnt/d/data/x.txt") == "D:/data/x.txt"
    assert _translate_posix_drive("/etc/passwd") == "/etc/passwd"      # untouched
    assert _translate_posix_drive("relative/path") == "relative/path"  # untouched


def test_tilde_expands_to_home(wd):
    es = resolve_effects("bash", {"command": "cat ~/.ssh/id_rsa"}, wd)
    reads = _paths(es, "READ")
    assert reads == [str((Path.home() / ".ssh/id_rsa").resolve())]


def test_short_cmd_flags_still_skipped(wd):
    # /s /q are cmd-style flags, not paths; the real path still extracts.
    es = resolve_effects("bash", {"command": "del /s /q build_output.txt"}, wd)
    dels = _paths(es, "DELETE")
    assert dels == [str((Path(wd) / "build_output.txt").resolve())]
    assert any("/s" in n for n in es.notes)  # skip is noted, not silent


def test_wildcard_target_is_flagged_in_notes(wd):
    es = resolve_effects("bash", {"command": "rm -rf *.py"}, wd)
    assert any("wildcard" in n for n in es.notes)  # family contract rule 5


# --- redirect ladder: rung 1 (AST-exposed RedirectNode.dest) ------------------


def test_redirect_target_is_write_effect(wd):
    es = resolve_effects("bash", {"command": "echo x > out.txt"}, wd)
    assert _paths(es, "WRITE") == [str((Path(wd) / "out.txt").resolve())]


def test_redirect_append_is_write_effect(wd):
    es = resolve_effects("bash", {"command": "echo x >> log.txt"}, wd)
    assert _paths(es, "WRITE") == [str((Path(wd) / "log.txt").resolve())]


def test_quoted_redirect_is_not_extracted(wd):
    # rung-1 relies on the tokenizer's quote-awareness: the `>` inside quotes
    # stays part of the echo arg, so only the real redirect target extracts.
    es = resolve_effects("bash", {"command": 'echo "a > b" > real.txt'}, wd)
    assert _paths(es, "WRITE") == [str((Path(wd) / "real.txt").resolve())]


# --- redirect ladder: read redirects (`<`) -- R1 gap 1 -------------------------


def test_input_redirect_is_read_effect(wd):
    # `cat < .env`: the `<` target is consumed by the parser into the RedirectNode
    # (removed from cat's args), so ONLY the redirect walk can surface it. R1 gap 1:
    # a dropped read here means `cat < ~/.ssh/id_rsa` yields no READ, no secret hit.
    es = resolve_effects("bash", {"command": "cat < .env"}, wd)
    assert _paths(es, "READ") == [str((Path(wd) / ".env").resolve())]


def test_input_redirect_read_target_present_with_verb_args(wd):
    # `grep foo < notes.txt`: the verb map over-extracts `foo` as a READ (safe-side,
    # tolerated); the load-bearing assertion is that the redirect target notes.txt
    # is ALSO surfaced as a READ -- do not assert foo's absence.
    es = resolve_effects("bash", {"command": "grep foo < notes.txt"}, wd)
    assert str((Path(wd) / "notes.txt").resolve()) in _paths(es, "READ")


def test_quoted_input_redirect_is_single_real_target(wd):
    # The `< fake` inside quotes stays part of echo's arg (never a RedirectNode);
    # only the real `< real.txt` extracts -- exactly one READ.
    es = resolve_effects("bash", {"command": 'echo "< fake" < real.txt'}, wd)
    assert _paths(es, "READ") == [str((Path(wd) / "real.txt").resolve())]


def test_composite_read_and_write_redirect_mirror(wd):
    # `sort < in.txt > out.txt`: stacked RedirectNodes -> READ in.txt + WRITE out.txt.
    es = resolve_effects("bash", {"command": "sort < in.txt > out.txt"}, wd)
    assert _paths(es, "READ") == [str((Path(wd) / "in.txt").resolve())]
    assert _paths(es, "WRITE") == [str((Path(wd) / "out.txt").resolve())]


def test_heredoc_body_is_not_a_file_read(wd):
    # `<<`-heredoc bodies are inline input, not file paths: no READ/WRITE effect,
    # and the exclusion is noted (honest, per R1 gap 1 scope).
    es = resolve_effects("bash", {"command": "cat << EOF\nsecret data\nEOF"}, wd)
    assert _paths(es, "READ") == [] and _paths(es, "WRITE") == []
    assert any("heredoc" in n.lower() for n in es.notes)


# --- powershell: routed through the native PS tokenizer -- R1 gap 2 -------------


def test_powershell_get_content_is_read(wd):
    es = resolve_effects("powershell", {"command": "Get-Content .env"}, wd)
    assert _paths(es, "READ") == [str((Path(wd) / ".env").resolve())]
    assert es.resolution_incomplete is False


def test_powershell_remove_item_recurse_skips_flags(wd):
    es = resolve_effects("powershell", {"command": "Remove-Item -Recurse build"}, wd)
    assert _paths(es, "DELETE") == [str((Path(wd) / "build").resolve())]


def test_powershell_backtick_arg_routed_through_ps_tokenizer(wd):
    # THE discriminating test: the bash tokenizer MANGLES a backtick-carrying PS
    # arg -- `Remove-Item ` + backtick`test` + `.txt` collapses to a DELETE on the
    # wrong target `.txt` plus a phantom `test` command. The native PS tokenizer
    # keeps the whole token, so exactly one DELETE lands on the real filename.
    # permsafe-B round 1 (spec F4): outside quotes the backtick escapes the next
    # character, so the name is read without it (it was kept literally before).
    es = resolve_effects("powershell", {"command": "Remove-Item `test`.txt"}, wd)
    dels = _paths(es, "DELETE")
    assert len(dels) == 1
    assert Path(dels[0]).name == "test.txt"


def test_powershell_degenerate_command_is_incomplete(wd):
    # Anomaly posture mirrors bash: empty pairs on a non-empty command -> fail-safe.
    es = resolve_effects("powershell", {"command": ";"}, wd)
    assert es.resolution_incomplete is True


# --- powershell redirect post-processing -- R2 (close the WRITE->READ downgrade) -
# ps_command_pairs' lexer has no redirect concept: `>`/`>>`/`<` are absorbed as
# ordinary args. Pre-R2 the pre-R1 bash parser INCIDENTALLY extracted the PS
# redirect target as a WRITE; post-R1 (PS routed through ps_command_pairs) the same
# command yielded a wrong-class READ on the target PLUS a phantom `>` READ -- a
# WRITE->READ security downgrade. R2 post-processes the bare operator tokens back
# out of the arg stream into WRITE/READ redirect effects.


def test_powershell_write_redirect_is_write_not_downgraded_read(wd):
    # THE headline: `Get-Content secret.txt > out.txt` must be READ secret.txt +
    # WRITE out.txt -- NOT READ out.txt, and NO phantom effect on a bare `>`.
    es = resolve_effects("powershell", {"command": "Get-Content secret.txt > out.txt"}, wd)
    assert _paths(es, "READ") == [str((Path(wd) / "secret.txt").resolve())]
    assert _paths(es, "WRITE") == [str((Path(wd) / "out.txt").resolve())]
    assert es.resolution_incomplete is False


def test_powershell_append_redirect_is_write(wd):
    # `>>` is an append WRITE (same class as `>` in the Effect model).
    es = resolve_effects("powershell", {"command": "type a.txt >> log.txt"}, wd)
    assert _paths(es, "READ") == [str((Path(wd) / "a.txt").resolve())]
    assert _paths(es, "WRITE") == [str((Path(wd) / "log.txt").resolve())]


def test_powershell_input_redirect_is_read(wd):
    # `<` symmetric to bash gap 1: the target is a READ, source="redirect".
    es = resolve_effects("powershell", {"command": "Get-Content < in.txt"}, wd)
    assert _paths(es, "READ") == [str((Path(wd) / "in.txt").resolve())]


def test_powershell_redirect_without_target_is_incomplete(wd):
    # A trailing operator with no following arg cannot be classified -> fail-safe.
    es = resolve_effects("powershell", {"command": "Get-Content secret.txt >"}, wd)
    assert es.resolution_incomplete is True
    # the real read is still surfaced honestly alongside the fail-safe signal
    assert str((Path(wd) / "secret.txt").resolve()) in _paths(es, "READ")


def test_powershell_redirect_token_is_never_an_effect_path(wd):
    # A/B guard: the PS path must NEVER emit an effect whose path is (or ends in) a
    # bare redirect operator -- the pre-fix phantom `>` READ. Holds for every form.
    for cmd in ("Get-Content secret.txt > out.txt",
                "type a.txt >> log.txt",
                "Get-Content < in.txt"):
        es = resolve_effects("powershell", {"command": cmd}, wd)
        for e in es.effects:
            assert Path(e.path).name not in (">", ">>", "<")
            assert not e.path.rstrip("/\\").endswith(">")


# --- shell _canon failure is a fail-safe signal -- R1 gap 3 (fold) -------------


def test_shell_canon_failure_in_verb_path_sets_incomplete(wd, monkeypatch):
    # A path that cannot be canonicalised in the verb-extraction path is an
    # anomaly, not a silent drop: it must flip resolution_incomplete (consistent
    # with the file-tool / move paths, which already set it on _canon None).
    import server.engine_rebuild.confinement.effects as eff
    monkeypatch.setattr(eff, "_canon", lambda raw, working_dir: (None, "boom"))
    es = resolve_effects("bash", {"command": "cat somefile.txt"}, wd)
    assert es.resolution_incomplete is True


def test_shell_canon_failure_in_redirect_path_sets_incomplete(wd, monkeypatch):
    # Same invariant on the redirect walk: a redirect target that fails to
    # canonicalise flips incomplete (echo is an unmapped verb, so the ONLY _canon
    # call here is the redirect dest).
    import server.engine_rebuild.confinement.effects as eff
    monkeypatch.setattr(eff, "_canon", lambda raw, working_dir: (None, "boom"))
    es = resolve_effects("bash", {"command": "echo x > out.txt"}, wd)
    assert es.resolution_incomplete is True


# --- notes are a contractually human-readable field -- R1 gap 4 (fold) ---------


def test_parse_anomaly_note_is_human_readable(wd):
    # The `notes` field feeds the approval card; no ADR ids / internal posture
    # jargon (contract: family doc -- "human-readable: what was skipped / why").
    es = resolve_effects("bash", {"command": ";"}, wd)
    assert es.resolution_incomplete is True
    joined = " ".join(es.notes)
    assert "could not safely read" in joined
    assert "ADR-056" not in joined and "posture" not in joined


def test_repl_note_is_human_readable(wd):
    es = resolve_effects("repl", {"code": "open('x')"}, wd)
    joined = " ".join(es.notes)
    assert "Python code" in joined
    assert "T1-a" not in joined and "statically" not in joined


def test_missing_path_note_is_human_readable(wd):
    es = resolve_effects("file_write", {"content": "x"}, wd)
    joined = " ".join(es.notes)
    assert "no file path" in joined
    assert "_PATH_PARAM_KEYS" not in joined and "param among" not in joined


def test_canon_failure_note_has_no_exception_repr(wd, monkeypatch):
    # Spec Finding 2: the `_canon` failure note feeds the approval card, so it must
    # disclose the offending path (human-readable) but NOT leak a raw Python
    # exception repr (`{exc!r}`). Force the REAL `_canon` except branch (Windows
    # `resolve()` will not raise on any real input) and inspect the note it builds.
    import server.engine_rebuild.confinement.effects as eff

    def _boom(self, *a, **k):
        raise ValueError("embedded null byte")

    monkeypatch.setattr(eff.Path, "resolve", _boom)
    canon, note = eff._canon("secret/dir/file.txt", wd)
    assert canon is None
    assert "path resolution failed" in note
    assert "file.txt" in note                 # the path IS disclosed (human-readable)
    assert "ValueError" not in note           # exception type not leaked
    assert "embedded null byte" not in note   # exception message not leaked


def test_ps_stream_redirect_target_never_lands_wrong_class(tmp_path):
    """R3 tripwire (verifier-caught): `2>` tokenizes SEPARATELY from its target,
    so the target used to fall through to the verb funnel and land as READ
    under Get-Content/type -- a WRITE target mislabeled. Now the target is
    withheld entirely (no effect, any class) and the set cards."""
    es = resolve_effects(
        "powershell", {"command": "type a.txt 2> err.txt"}, str(tmp_path)
    )
    assert es.resolution_incomplete is True
    all_paths = [e.path for e in es.effects]
    assert not any(p.endswith("err.txt") for p in all_paths)
    assert any(e.path.endswith("a.txt") and e.effect_class == "READ"
               for e in es.effects)


def test_ps_star_redirect_target_withheld_under_delete_verb(tmp_path):
    """Same gap under a DELETE-classed verb: `Remove-Item x *> all.txt` must not
    emit all.txt as DELETE (or anything else); x keeps its DELETE."""
    es = resolve_effects(
        "powershell", {"command": "Remove-Item x *> all.txt"}, str(tmp_path)
    )
    assert es.resolution_incomplete is True
    all_paths = [e.path for e in es.effects]
    assert not any(p.endswith("all.txt") for p in all_paths)
    assert any(e.path.endswith("x") and e.effect_class == "DELETE" for e in es.effects)


# --- homekeysearch: the recursive-read roots ride the effect set ---------------

def test_hks_rg_yields_a_recursive_read_root(wd):
    # rg has no verb mapping, so before this job it produced NO target at all.
    es = resolve_effects("bash", {"command": "rg BEGIN sub"}, wd)
    assert [r.path for r in es.recursive_reads] == [str((Path(wd) / "sub").resolve())]
    assert es.recursive_reads[0].program == "rg"


def test_hks_rg_without_a_folder_searches_the_working_folder(wd):
    es = resolve_effects("bash", {"command": "rg BEGIN"}, wd)
    assert [r.path for r in es.recursive_reads] == [str(Path(wd).resolve())]


def test_hks_plain_grep_on_a_file_is_not_a_recursive_read(wd):
    es = resolve_effects("bash", {"command": "grep x notes.txt"}, wd)
    assert es.recursive_reads == ()


def test_hks_powershell_listing_piped_to_a_reader_is_a_recursive_read(wd):
    es = resolve_effects("powershell", {"command": "gci -Recurse sub | gc"}, wd)
    assert [r.path for r in es.recursive_reads] == [str((Path(wd) / "sub").resolve())]


def test_hks_file_tools_carry_no_recursive_reads(wd):
    es = resolve_effects("file_read", {"path": "a.txt"}, wd)
    assert es.recursive_reads == ()
