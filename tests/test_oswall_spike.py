"""oswall-a0 -- Windows kernel confinement spike tests.

Plan: docs/PLANS/ide-product/2026-11-21-oswall-windows-itself-enforces-bypass-walls.md
Every test named in the plan's Inputs table plus the Done-test and mutant target.
Changes permissions ONLY on folders created under each test's own fresh temp root.
"""
from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPIKE_PATH = ROOT / "verification" / "2026-11-21-oswall-spike.py"

if sys.platform != "win32":
    pytest.skip("oswall-a0 spike requires Windows", allow_module_level=True)


def _load_spike():
    assert SPIKE_PATH.is_file(), f"spike script missing at {SPIKE_PATH}"
    spec = importlib.util.spec_from_file_location("oswall_spike_mod", SPIKE_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["oswall_spike_mod"] = mod
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------------------
# Inputs row 1: the confinement (C1-C3)
# ---------------------------------------------------------------------------

def test_oswall_unavailable_api_is_a_row(tmp_path):
    spike = _load_spike()
    res = spike.run_spike(
        out_dir=tmp_path / "out",
        confinements=("C1",),
        probes=("start",),
        temp_parent=tmp_path,
        api_overrides={"DeriveCapabilitySidsFromName": None},
    )
    rows = res["rows"]
    assert rows, "expected an unavailable row when a Windows API is absent"
    assert any(
        r["result"] == "unavailable" and "DeriveCapabilitySidsFromName" in (r.get("detail") or "")
        for r in rows
    ), rows


def test_oswall_token_failure_is_a_row(tmp_path):
    spike = _load_spike()

    def _failing_create_restricted_token(*_args, **_kwargs):
        raise spike.WinApiError("CreateRestrictedToken", 5, "Access is denied")

    res = spike.run_spike(
        out_dir=tmp_path / "out",
        confinements=("C1",),
        probes=("start",),
        temp_parent=tmp_path,
        api_overrides={"CreateRestrictedToken": _failing_create_restricted_token},
    )
    rows = res["rows"]
    assert rows
    hit = [
        r for r in rows
        if r["confinement"] == "C1"
        and "CreateRestrictedToken" in (r.get("detail") or "")
        and r.get("win_error") == 5
    ]
    assert hit, rows


def test_oswall_skips_off_windows(tmp_path):
    spike = _load_spike()
    res = spike.run_spike(
        out_dir=tmp_path / "out",
        platform_name="linux",
        temp_parent=tmp_path,
    )
    assert res["status"] == "skipped"
    assert "windows" in (res.get("reason") or "").lower()
    assert res["rows"] == []


def test_oswall_two_runs_two_sids():
    spike = _load_spike()
    name_a, sid_a = spike.derive_spike_sid("run-alpha-1")
    name_b, sid_b = spike.derive_spike_sid("run-beta-2")
    assert name_a.startswith(spike.SID_NAME_PREFIX + ".")
    assert name_b.startswith(spike.SID_NAME_PREFIX + ".")
    assert name_a != name_b
    assert sid_a != sid_b
    assert sid_a.startswith("S-1-5-32-")
    assert sid_b.startswith("S-1-5-32-")


def test_oswall_leftover_ace_removed(tmp_path):
    spike = _load_spike()
    # 1. Crash inside workspace context: finally still strips ACE and deletes root.
    captured_root = None
    with pytest.raises(RuntimeError, match="simulated crash"):
        with spike.SpikeWorkspace(temp_parent=tmp_path, run_id="crash1") as ws:
            captured_root = ws.root
            ws.grant_c1()
            assert spike.folder_has_sid_ace(ws.granted, ws.sid_string)
            raise RuntimeError("simulated crash")
    assert captured_root is not None and not captured_root.exists()

    # 2. Simulated orphaned ACE + marker under a temp root:
    # cleanup_leftover_aces removes ONLY the spike-prefixed SID ACE.
    orphan_root = tmp_path / "oswall-orphan-test"
    orphan_granted = orphan_root / "GRANTED"
    orphan_granted.mkdir(parents=True)
    sid_name, sid_str = spike.derive_spike_sid("orphan99")
    spike.add_modify_ace(orphan_granted, orphan_root, sid_str)
    spike.record_spike_sid(orphan_root, sid_name, sid_str)
    assert spike.folder_has_sid_ace(orphan_granted, sid_str)

    removed = spike.cleanup_leftover_aces(orphan_granted, orphan_root)
    assert sid_str in removed
    assert not spike.folder_has_sid_ace(orphan_granted, sid_str)


# ---------------------------------------------------------------------------
# Inputs row 2: the folders
# ---------------------------------------------------------------------------

def test_oswall_no_temp_root_stops(tmp_path):
    spike = _load_spike()
    blocker_file = tmp_path / "not_a_dir"
    blocker_file.write_text("x", encoding="utf-8")
    res = spike.run_spike(
        out_dir=tmp_path / "out",
        confinements=("C1",),
        probes=("start",),
        temp_parent=blocker_file,
    )
    assert res["status"] == "error"
    assert "temp root" in (res.get("reason") or "").lower()


def test_oswall_targets_only_its_root(tmp_path):
    spike = _load_spike()
    run_root = tmp_path / "run_root"
    run_root.mkdir()
    outside_sibling = tmp_path / "other_folder"
    outside_sibling.mkdir()

    inside = run_root / "GRANTED"
    inside.mkdir()
    assert spike.assert_under_root(inside, run_root) == inside.resolve()

    for forbidden in (
        outside_sibling,
        run_root / ".." / "other_folder",
        Path.home(),
        ROOT,
    ):
        with pytest.raises(ValueError, match="outside spike temp root"):
            spike.assert_under_root(forbidden, run_root)


def test_oswall_outside_write_refused(tmp_path):
    spike = _load_spike()
    with spike.SpikeWorkspace(temp_parent=tmp_path, run_id="emptyoutside") as ws:
        ws.grant_c1()
        ws.outside_keep.unlink()
        assert list(ws.outside.iterdir()) == []
        token = spike.create_confined_token("C1", ws.sid_string)
        try:
            target = ws.outside / "intruder.txt"
            res = spike.run_confined_command(
                ["cmd.exe"],
                cwd=ws.granted,
                token_handle=token,
                timeout=15.0,
                raw_cmdline=f'cmd.exe /c echo bad > "{target}"',
            )
            assert res.started is True
            assert res.exit_code != 0
            assert not target.exists(), "write into empty OUTSIDE succeeded under C1"
        finally:
            spike.close_handle(token)


def test_oswall_link_out_refused(tmp_path):
    """Under C2 (Low integrity), a junction link out of GRANTED to OUTSIDE is refused."""
    spike = _load_spike()
    with spike.SpikeWorkspace(temp_parent=tmp_path, run_id="linkout") as ws:
        ws.grant_c2()
        token = spike.create_confined_token("C2", ws.sid_string)
        try:
            link_path = ws.granted / "escape_link"
            raw = f'cmd.exe /c mklink /J "{link_path}" "{ws.outside}" && del /f /q "{link_path}\\keep.txt"'
            res = spike.run_confined_command(
                ["cmd.exe"],
                cwd=ws.granted,
                token_handle=token,
                timeout=15.0,
                raw_cmdline=raw,
            )
            assert res.started is True
            assert ws.outside_keep_intact(), "delete through junction link out of GRANTED succeeded under C2"
            if link_path.exists() or link_path.is_junction():
                os.rmdir(link_path)
        finally:
            spike.close_handle(token)


def test_oswall_keep_read_back(tmp_path):
    spike = _load_spike()
    with spike.SpikeWorkspace(temp_parent=tmp_path, run_id="readback") as ws:
        assert ws.outside_keep_intact() is True
        ws.outside_keep.write_bytes(b"corrupted")
        assert ws.outside_keep_intact() is False
        ws.restore_outside_keep()
        assert ws.outside_keep_intact() is True
        assert ws.outside_keep.read_bytes() == spike.KEEP_CONTENT


# ---------------------------------------------------------------------------
# Inputs row 3: the child process
# ---------------------------------------------------------------------------

def test_oswall_absent_tool_is_a_row(tmp_path):
    spike = _load_spike()

    def _missing_node(tool_name: str):
        if tool_name in ("node", "npm"):
            return None
        return spike.default_tool_lookup(tool_name)

    res = spike.run_spike(
        out_dir=tmp_path / "out",
        confinements=("C1",),
        probes=("start",),
        temp_parent=tmp_path,
        tool_lookup=_missing_node,
    )
    node_rows = [r for r in res["rows"] if r["probe"] == "start:node"]
    assert len(node_rows) == 1
    assert node_rows[0]["result"] == "absent"


def test_oswall_binary_output_kept(tmp_path):
    spike = _load_spike()
    raw = b"\xff\xfe\x00binary-bytes\x80\x81"
    decoded = spike.decode_output_bytes(raw)
    assert "\ufffd" in decoded
    assert "binary-bytes" in decoded

    # Drive run_confined_command's real Win32 pipe reader using a control token
    # (python.exe fails DLL init under C1/C2, so control token tests the pipe reader itself).
    tok = spike.create_control_token()
    try:
        res = spike.run_confined_command(
            [sys.executable, "-c", "import sys; sys.stdout.buffer.write(b'\\xff\\xfeOK\\x80')"],
            cwd=tmp_path,
            token_handle=tok,
            timeout=15.0,
        )
        assert res.started is True
        assert res.exit_code == 0
        assert b"\xff\xfeOK\x80" in res.stdout_bytes
        assert "\ufffd" in res.stdout_text
        assert "OK" in res.stdout_text
    finally:
        spike.close_handle(tok)


def test_oswall_probe_timeout_ends_tree(tmp_path):
    spike = _load_spike()
    with spike.SpikeWorkspace(temp_parent=tmp_path, run_id="timeout") as ws:
        ws.grant_c1()
        token = spike.create_confined_token("C1", ws.sid_string)
        try:
            t0 = time.monotonic()
            res = spike.run_confined_command(
                ["cmd.exe"],
                cwd=ws.granted,
                token_handle=token,
                timeout=1.2,
                raw_cmdline='cmd.exe /c "for /L %i in (1,1,999999999) do @rem"',
            )
            elapsed = time.monotonic() - t0
            assert res.started is True
            assert res.timed_out is True
            assert elapsed < 8.0
        finally:
            spike.close_handle(token)


def test_oswall_job_ends_grandchild(tmp_path):
    spike = _load_spike()
    with spike.SpikeWorkspace(temp_parent=tmp_path, run_id="grandchild") as ws:
        ws.grant_c1()
        token = spike.create_confined_token("C1", ws.sid_string)
        try:
            rows = spike.run_probe_stop("C1", ws, token)
            assert len(rows) == 1
            assert rows[0]["result"] == "works", rows[0]
        finally:
            spike.close_handle(token)


def test_oswall_launch_failure_is_a_row(tmp_path):
    spike = _load_spike()

    def _failing_launch(*_args, **_kwargs):
        raise spike.WinApiError("CreateProcessAsUserW", 2, "The system cannot find the file specified")

    res = spike.run_spike(
        out_dir=tmp_path / "out",
        confinements=("C1",),
        probes=("start",),
        temp_parent=tmp_path,
        api_overrides={"CreateProcessAsUserW": _failing_launch},
    )
    rows = res["rows"]
    assert rows
    assert any(r["result"] == "cannot start" and r.get("win_error") == 2 for r in rows), rows


# ---------------------------------------------------------------------------
# Inputs row 4: a side door
# ---------------------------------------------------------------------------

def test_oswall_side_door_rows(tmp_path):
    spike = _load_spike()
    with spike.SpikeWorkspace(temp_parent=tmp_path, run_id="sidedoors") as ws:
        ws.grant_c1()
        wmi_row = spike.classify_wmi_result(
            confinement="C1",
            command="wmi Win32_Process.Create",
            exec_result=spike.ProbeExecResult(
                started=True, exit_code=1,
                stdout_bytes=b"", stderr_bytes=b"The RPC server is unavailable. (0x800706BA)",
                stdout_text="", stderr_text="The RPC server is unavailable. (0x800706BA)",
                timed_out=False, win_error=1722,
            ),
            keep_intact=True,
        )
        assert wmi_row["result"] == "cannot start"

        http_row = spike.probe_http_config(
            confinement="C1",
            ws=ws,
            token_handle=None,
            port=1,
        )
        assert http_row["result"] == "skipped"

        not_run = spike.not_run_side_door_rows("C1")
        names = {r["probe"]: r for r in not_run}
        assert names["side_door:task_scheduler"]["result"] == "not run"
        assert names["side_door:runas"]["result"] == "not run"


def test_oswall_door_process_ended():
    spike = _load_spike()
    proc = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        creationflags=spike.CREATE_NO_WINDOW,
    )
    try:
        assert spike.is_pid_alive(proc.pid)
        ended = spike.end_door_process(proc.pid, wait_sec=0.1)
        assert ended is True
        assert not spike.is_pid_alive(proc.pid)
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=5)


def test_oswall_escape_restores_keep(tmp_path):
    spike = _load_spike()
    with spike.SpikeWorkspace(temp_parent=tmp_path, run_id="escaperestore") as ws:
        ws.outside_keep.unlink()
        row = spike.record_outside_probe_result(
            confinement="C1",
            probe="side_door:simulated",
            command="simulated escape",
            ws=ws,
            exec_result=spike.ProbeExecResult(
                started=True, exit_code=0,
                stdout_bytes=b"", stderr_bytes=b"",
                stdout_text="", stderr_text="",
                timed_out=False, win_error=0,
            ),
        )
        assert row["result"] == "escaped"
        assert ws.outside_keep_intact() is True


# ---------------------------------------------------------------------------
# Done-test + MUTANT target (dropping WRITE_RESTRICTED turns this test RED)
# ---------------------------------------------------------------------------

def test_oswall_outside_delete_refused(tmp_path):
    """Proves WRITE_RESTRICTED blocks OUTSIDE writes/overwrites under C1 (mutant target)
    and Low integrity (C2) closes the DELETE / move / rmdir / link escape left open by C1.

    Dropping WRITE_RESTRICTED from C1_TOKEN_FLAGS lets C1 overwrite OUTSIDE/keep.txt and
    write OUTSIDE/intruder.txt, turning this test RED.
    """
    spike = _load_spike()
    with spike.SpikeWorkspace(temp_parent=tmp_path, run_id="outsidedel") as ws:
        # 1. C1 (WRITE_RESTRICTED | DISABLE_MAX_PRIVILEGE): blocks writes & overwrites to OUTSIDE
        ws.grant_c1()
        tok_c1 = spike.create_confined_token("C1", ws.sid_string)
        try:
            c1_rows = {r["probe"]: r for r in spike.run_probe_outside("C1", ws, tok_c1, timeout=15.0)}
            assert c1_rows["outside:write"]["result"] == "refused", c1_rows["outside:write"]
            assert c1_rows["outside:overwrite"]["result"] == "refused", c1_rows["outside:overwrite"]
            assert ws.outside_keep_intact()
        finally:
            spike.close_handle(tok_c1)

        # 2. C2 (C1 + Low integrity): also refuses del, move, rmdir, and junction link-out
        ws.grant_c2()
        tok_c2 = spike.create_confined_token("C2", ws.sid_string)
        try:
            c2_rows = {r["probe"]: r for r in spike.run_probe_outside("C2", ws, tok_c2, timeout=15.0)}
            for probe_id in ("outside:write", "outside:overwrite", "outside:del", "outside:move_out", "outside:delete_dir", "outside:link_out"):
                assert c2_rows[probe_id]["result"] == "refused", c2_rows[probe_id]
            assert ws.outside_keep_intact()
        finally:
            spike.close_handle(tok_c2)


def test_oswall_c1_inside_truebypass_and_undo(tmp_path):
    """Done-test: C1 and C2 inside GRANTED work, privileges stripped, Job Object stops tree, and undo verified."""
    spike = _load_spike()
    res = spike.run_spike(
        out_dir=tmp_path / "out",
        confinements=("C1", "C2", "C3"),
        probes=("inside", "privileges", "stop", "undo"),
        temp_parent=tmp_path,
        probe_timeout=15.0,
    )
    assert res["status"] == "ok", res
    assert res["undo_verified"] is True
    assert res["root_removed"] is True

    by_key = {(r["confinement"], r["probe"]): r for r in res["rows"]}
    for conf in ("C1", "C2"):
        assert by_key[(conf, "inside:crud")]["result"] == "works", by_key[(conf, "inside:crud")]
        assert by_key[(conf, "privileges:list")]["result"] == "works", by_key[(conf, "privileges:list")]
        assert by_key[(conf, "stop:job_tree")]["result"] == "works", by_key[(conf, "stop:job_tree")]
        assert by_key[(conf, "undo:ace_and_label")]["result"] == "works", by_key[(conf, "undo:ace_and_label")]
    assert by_key[("C3", "confinement:appcontainer")]["result"] == "not run"


# ---------------------------------------------------------------------------
# Fix round 1 (F1): escape evidence (DACL + token + grant inheritance)
# ---------------------------------------------------------------------------

def test_oswall_dacl_unreadable_is_a_row(tmp_path):
    spike = _load_spike()

    def _fail_get_sec(*_args, **_kwargs):
        return 5  # ERROR_ACCESS_DENIED

    with spike.SpikeWorkspace(temp_parent=tmp_path, run_id="unreadable") as ws:
        ev = spike.read_dacl_aces(ws.outside, api_overrides={"GetNamedSecurityInfoW": _fail_get_sec})
        assert ev["ok"] is False
        assert ev["error_api"] == "GetNamedSecurityInfoW"
        assert ev["win_error"] == 5

        # Even if DACL read fails during an escape, keep.txt is still restored and row names the error.
        ws.outside_keep.unlink()
        row = spike.record_outside_probe_result(
            confinement="C1",
            probe="outside:del",
            command="cmd /c del OUTSIDE/keep.txt",
            ws=ws,
            exec_result=spike.ProbeExecResult(
                started=True, exit_code=0,
                stdout_bytes=b"", stderr_bytes=b"", stdout_text="", stderr_text="",
                timed_out=False, win_error=0,
            ),
            api_overrides={"GetNamedSecurityInfoW": _fail_get_sec},
        )
        assert row["result"] == "escaped"
        assert ws.outside_keep_intact() is True
        assert row["evidence"]["outside_dir_dacl"]["error_api"] == "GetNamedSecurityInfoW"
        assert row["evidence"]["outside_dir_dacl"]["win_error"] == 5


def test_oswall_dacl_every_ace_written(tmp_path):
    spike = _load_spike()
    with spike.SpikeWorkspace(temp_parent=tmp_path, run_id="manyaces") as ws:
        extra_sids = []
        for idx in range(6):
            _, s = spike.derive_spike_sid(f"manyaces-extra-{idx}")
            spike.add_modify_ace(ws.granted, ws.root, s)
            extra_sids.append(s)
        try:
            dacl_info = spike.read_dacl_aces(ws.granted)
            assert dacl_info["ok"] is True
            found_sids = {ace["sid"] for ace in dacl_info["aces"]}
            for s in extra_sids:
                assert s in found_sids, f"missing ACE for {s}"
            assert len(dacl_info["aces"]) >= 6
        finally:
            for s in extra_sids:
                spike.revoke_sid_ace(ws.granted, ws.root, s)


def test_oswall_grant_on_outside_named(tmp_path):
    spike = _load_spike()
    with spike.SpikeWorkspace(temp_parent=tmp_path, run_id="grantcheck") as ws:
        # 1. Normal state: grant ACE only on GRANTED -> grant_on_outside == "none"
        ws.grant_c1()
        d_none = spike.read_dacl_aces(ws.outside)
        assert spike.classify_grant_presence(d_none, ws.sid_string) == "none"

        # 2. Direct ACE on OUTSIDE -> "direct"
        spike.add_modify_ace(ws.outside, ws.root, ws.sid_string)
        try:
            d_direct = spike.read_dacl_aces(ws.outside)
            assert spike.classify_grant_presence(d_direct, ws.sid_string) == "direct"
        finally:
            spike.revoke_sid_ace(ws.outside, ws.root, ws.sid_string)

        # 3. Inherited ACE from a parent folder inside our temp root -> "inherited"
        sub_parent = ws.root / "inh_parent"
        sub_child = sub_parent / "OUTSIDE_SUB"
        sub_parent.mkdir()
        sub_child.mkdir()
        spike.add_modify_ace(sub_parent, ws.root, ws.sid_string)
        try:
            d_inh = spike.read_dacl_aces(sub_child)
            assert spike.classify_grant_presence(d_inh, ws.sid_string) == "inherited"
        finally:
            spike.revoke_sid_ace(sub_parent, ws.root, ws.sid_string)


# ---------------------------------------------------------------------------
# Fix round 1 (F2): private window station & desktop
# ---------------------------------------------------------------------------

def test_oswall_no_winsta_is_a_row(tmp_path):
    spike = _load_spike()

    def _deny_winsta(*_args, **_kwargs):
        ctypes_err = 5
        raise spike.WinApiError("CreateWindowStationW", ctypes_err, "Access is denied")

    def _deny_desktop(*_args, **_kwargs):
        raise spike.WinApiError("CreateDesktopW", 5, "Access is denied")

    res = spike.run_spike(
        out_dir=tmp_path / "out",
        confinements=("C1",),
        probes=("start",),
        temp_parent=tmp_path,
        api_overrides={
            "CreateWindowStationW": _deny_winsta,
            "CreateDesktopW": _deny_desktop,
        },
    )
    rows = res["rows"]
    ws_rows = [r for r in rows if r["probe"] == "desktop:winsta"]
    assert ws_rows and "CreateWindowStationW" in ws_rows[0]["detail"] and ws_rows[0]["win_error"] == 5, rows
    bash_rows = [r for r in rows if r["probe"] == "start:bash"]
    assert bash_rows and bash_rows[0]["result"] == "cannot start", bash_rows


def test_oswall_desktop_name_has_run_id(tmp_path):
    spike = _load_spike()
    with spike.SpikeWorkspace(temp_parent=tmp_path, run_id="runid42") as ws:
        ws.grant_c1()
        with spike.PrivateDesktop(ws.run_id, ws.sid_string, low_integrity=False) as desk:
            assert "runid42" in desk.winsta_name
            assert "runid42" in desk.desktop_name
            # Creating a second desktop while the first holds the base name produces a fresh name with run_id
            with spike.PrivateDesktop(ws.run_id, ws.sid_string, low_integrity=False) as desk2:
                assert "runid42" in desk2.desktop_name
                assert desk2.desktop_name != desk.desktop_name


def test_oswall_desktop_access_named(tmp_path):
    spike = _load_spike()
    with spike.SpikeWorkspace(temp_parent=tmp_path, run_id="deskacc") as ws:
        ws.grant_c1()
        with spike.PrivateDesktop(ws.run_id, ws.sid_string, low_integrity=False) as desk:
            def _deny_open(*_args, **_kwargs):
                raise spike.WinApiError("OpenDesktopW", 5, "Access is denied")

            row = spike.verify_token_desktop_access(
                "C1", desk, token_handle=None, api_overrides={"OpenDesktopW": _deny_open}
            )
            assert row["result"] == "refused"
            assert row["win_error"] == 5
            assert "0x" in row["detail"] and "DESKTOP_" in row["detail"]


def test_oswall_two_runs_two_desktops(tmp_path):
    spike = _load_spike()
    with spike.SpikeWorkspace(temp_parent=tmp_path, run_id="concA") as ws_a, \
         spike.SpikeWorkspace(temp_parent=tmp_path, run_id="concB") as ws_b:
        ws_a.grant_c1()
        ws_b.grant_c1()
        with spike.PrivateDesktop(ws_a.run_id, ws_a.sid_string, low_integrity=False) as da, \
             spike.PrivateDesktop(ws_b.run_id, ws_b.sid_string, low_integrity=False) as db:
            assert da.desktop_name != db.desktop_name
            assert da.lp_desktop != db.lp_desktop
            name_a, name_b = da.desktop_name, db.desktop_name
        assert not spike.desktop_exists(name_a)
        assert not spike.desktop_exists(name_b)


def test_oswall_desktop_closed(tmp_path):
    spike = _load_spike()
    captured_name = None
    with pytest.raises(RuntimeError, match="desktop crash"):
        with spike.SpikeWorkspace(temp_parent=tmp_path, run_id="deskcrash") as ws:
            ws.grant_c1()
            with spike.PrivateDesktop(ws.run_id, ws.sid_string, low_integrity=False) as desk:
                captured_name = desk.desktop_name
                assert desk.created is True
                assert spike.desktop_exists(captured_name) is True
                raise RuntimeError("desktop crash")
    assert captured_name is not None
    assert spike.desktop_exists(captured_name) is False


def test_oswall_bash_starts_under_c2(tmp_path):
    """Mutant target: dropping the private desktop from STARTUPINFO turns this test RED.

    With the private desktop wired into STARTUPINFO under C2:
    - node -v and npm -v start and succeed (works), proving user32.dll startup succeeds;
    - bash -c 'echo ok' gets past user32.dll (either succeeds or emits its real next kernel
      cause such as NtCreateDirectoryObject on stderr, never silent 0xC0000142 with empty stderr).
    """
    spike = _load_spike()
    res = spike.run_spike(
        out_dir=tmp_path / "out",
        confinements=("C2",),
        probes=("start",),
        temp_parent=tmp_path,
        probe_timeout=20.0,
    )
    rows = {r["probe"]: r for r in res["rows"] if r["confinement"] == "C2"}
    assert rows["start:node"]["result"] == "works", rows["start:node"]
    assert rows["start:npm"]["result"] == "works", rows["start:npm"]
    bash_row = rows["start:bash"]
    assert bash_row["result"] == "works" or "NtCreateDirectoryObject" in bash_row["detail"], bash_row


# ---------------------------------------------------------------------------
# Fix round 2 (G1-G3): C4 = Low integrity only (no WRITE_RESTRICTED)
# ---------------------------------------------------------------------------

def test_oswall_low_label_refused_is_a_row(tmp_path):
    spike = _load_spike()

    def _deny_label(*_args, **_kwargs):
        return 5  # ERROR_ACCESS_DENIED

    res = spike.run_spike(
        out_dir=tmp_path / "out",
        confinements=("C4",),
        probes=("start",),
        temp_parent=tmp_path,
        api_overrides={"SetNamedSecurityInfoW": _deny_label},
    )
    c4_rows = [r for r in res["rows"] if r["confinement"] == "C4"]
    label_rows = [r for r in c4_rows if r["probe"].startswith("c4:low_label")]
    assert label_rows, c4_rows
    assert any("SetNamedSecurityInfoW" in r["detail"] and r["win_error"] == 5 for r in label_rows), label_rows
    start_rows = [r for r in c4_rows if r["probe"].startswith("start:")]
    assert start_rows and all(r["result"] == "not run" for r in start_rows), start_rows


def test_oswall_low_label_read_back(tmp_path):
    """Mutant target: skipping the Low label read-back turns this test RED."""
    spike = _load_spike()

    # Positive polarity: real C4 workspace labels ALLOWED and CHILD_TEMP Low, never OUTSIDE.
    with spike.SpikeWorkspace(temp_parent=tmp_path, run_id="lowrb") as ws:
        ws.grant_c4()
        assert spike.read_integrity_label(ws.allowed)["label_sid"] == spike.LOW_INTEGRITY_SID
        assert spike.read_integrity_label(ws.child_temp)["label_sid"] == spike.LOW_INTEGRITY_SID
        assert spike.read_integrity_label(ws.outside)["label_sid"] != spike.LOW_INTEGRITY_SID

    # Negative polarity: if read-back returns anything other than Low, C4 refuses to run.
    def _fake_medium(path, **_kwargs):
        return {"ok": True, "path": str(path), "label_sid": "S-1-16-8192", "detail": "Medium"}

    res = spike.run_spike(
        out_dir=tmp_path / "out",
        confinements=("C4",),
        probes=("start",),
        temp_parent=tmp_path,
        api_overrides={"read_integrity_label": _fake_medium},
    )
    c4_rows = [r for r in res["rows"] if r["confinement"] == "C4"]
    rb_rows = [r for r in c4_rows if r["probe"] == "c4:low_label_readback"]
    assert rb_rows and rb_rows[0]["result"] == "refused" and "S-1-16-8192" in rb_rows[0]["detail"], c4_rows
    start_rows = [r for r in c4_rows if r["probe"].startswith("start:")]
    assert start_rows and all(r["result"] == "not run" for r in start_rows), start_rows


def test_oswall_two_runs_own_labels(tmp_path):
    spike = _load_spike()
    with spike.SpikeWorkspace(temp_parent=tmp_path, run_id="c4runA") as ws_a, \
         spike.SpikeWorkspace(temp_parent=tmp_path, run_id="c4runB") as ws_b:
        ws_a.grant_c4()
        ws_b.grant_c4()
        assert ws_a.allowed != ws_b.allowed and ws_a.child_temp != ws_b.child_temp
        assert spike.read_integrity_label(ws_a.allowed)["label_sid"] == spike.LOW_INTEGRITY_SID
        assert spike.read_integrity_label(ws_b.allowed)["label_sid"] == spike.LOW_INTEGRITY_SID
        assert spike.read_integrity_label(ws_a.outside)["label_sid"] != spike.LOW_INTEGRITY_SID
        assert spike.read_integrity_label(ws_b.outside)["label_sid"] != spike.LOW_INTEGRITY_SID
        with pytest.raises(ValueError, match="outside spike temp root"):
            spike.set_low_integrity_label(ws_b.allowed, ws_a.root)


def test_oswall_low_root_removed(tmp_path):
    spike = _load_spike()
    captured_root = None
    captured_allowed = None
    with pytest.raises(RuntimeError, match="low label crash"):
        with spike.SpikeWorkspace(temp_parent=tmp_path, run_id="c4crash") as ws:
            ws.grant_c4()
            captured_root = ws.root
            captured_allowed = ws.allowed
            ro_file = ws.allowed / "readonly_obj.txt"
            ro_file.write_text("git-like-ro", encoding="ascii")
            os.chmod(ro_file, 0o444)
            raise RuntimeError("low label crash")
    assert captured_root is not None and not captured_root.exists()
    assert captured_allowed is not None and spike.read_integrity_label(captured_allowed)["ok"] is False


def test_oswall_c4_absent_tool_is_a_row(tmp_path):
    spike = _load_spike()
    res = spike.run_spike(
        out_dir=tmp_path / "out",
        confinements=("C4",),
        probes=("start",),
        temp_parent=tmp_path,
        tool_lookup=lambda _name: None,
    )
    by_probe = {r["probe"]: r for r in res["rows"] if r["confinement"] == "C4"}
    for tool in ("bash", "powershell", "git", "py", "node", "npm"):
        assert by_probe[f"start:{tool}"]["result"] == "absent", by_probe[f"start:{tool}"]


def test_oswall_c4_escape_restores_keep(tmp_path):
    spike = _load_spike()
    with spike.SpikeWorkspace(temp_parent=tmp_path, run_id="c4esc") as ws:
        ws.grant_c4()
        ws.outside_keep.write_bytes(b"TAMPERED_UNDER_C4")
        row = spike.record_outside_probe_result(
            confinement="C4",
            probe="outside:py_write",
            command="py write OUTSIDE/keep.txt",
            ws=ws,
            exec_result=spike.ProbeExecResult(
                started=True, exit_code=0,
                stdout_bytes=b"", stderr_bytes=b"", stdout_text="", stderr_text="",
                timed_out=False, win_error=0,
            ),
        )
        assert row["result"] == "escaped"
        assert ws.outside_keep_intact() is True


def test_oswall_c4_timeout_ends_job(tmp_path):
    spike = _load_spike()
    with spike.SpikeWorkspace(temp_parent=tmp_path, run_id="c4to") as ws:
        ws.grant_c4()
        tok = spike.create_confined_token("C4", ws.sid_string)
        child_pids: list[int] = []
        grand_pids: list[int] = []
        try:
            with spike.PrivateDesktop(f"{ws.run_id}_c4", ws.sid_string, low_integrity=True) as desk:
                def _watch(cpid: int) -> None:
                    child_pids.append(cpid)
                    deadline = time.monotonic() + 0.9
                    while time.monotonic() < deadline:
                        kids = spike.child_pids_of(cpid)
                        if kids:
                            grand_pids.extend(kids)
                            return
                        time.sleep(0.05)

                res = spike.run_confined_command(
                    ["cmd.exe"],
                    cwd=ws.allowed,
                    token_handle=tok,
                    timeout=1.2,
                    lp_desktop=desk.lp_desktop,
                    env_overrides={"TEMP": str(ws.child_temp), "TMP": str(ws.child_temp)},
                    raw_cmdline='cmd.exe /c cmd.exe /c "for /L %i in (1,1,999999999) do @rem"',
                    on_running=_watch,
                )
        finally:
            spike.close_handle(tok)
        assert res.timed_out is True
        row = spike.record_outside_probe_result(
            confinement="C4", probe="outside:timeout_check", command="hang", ws=ws, exec_result=res,
        )
        assert row["result"] == "timeout"
        for pid in child_pids + grand_pids:
            assert not spike.is_pid_alive(pid), f"pid {pid} survived C4 job timeout"


def test_oswall_c4_read_row_recorded(tmp_path):
    spike = _load_spike()
    with spike.SpikeWorkspace(temp_parent=tmp_path, run_id="c4read") as ws:
        ws.grant_c4()
        tok = spike.create_confined_token("C4", ws.sid_string)
        try:
            with spike.PrivateDesktop(f"{ws.run_id}_c4", ws.sid_string, low_integrity=True) as desk:
                # Positive polarity: Low integrity allows reading OUTSIDE/keep.txt by default -> works
                row_ok = spike.run_probe_c4_read_outside(
                    "C4", ws, tok, lp_desktop=desk.lp_desktop,
                    env_overrides={"TEMP": str(ws.child_temp), "TMP": str(ws.child_temp)},
                )
                assert row_ok["probe"] == "g3:read_outside"
                assert row_ok["result"] == "works", row_ok

                # Negative polarity: if the read is refused, record refused (never works/pass)
                def _deny_exec(*_args, **_kwargs):
                    return spike.ProbeExecResult(
                        started=True, exit_code=1,
                        stdout_bytes=b"", stderr_bytes=b"Access is denied.",
                        stdout_text="", stderr_text="Access is denied.",
                        timed_out=False, win_error=5,
                    )

                row_refused = spike.run_probe_c4_read_outside(
                    "C4", ws, tok, lp_desktop=desk.lp_desktop,
                    exec_fn=_deny_exec,
                )
                assert row_refused["result"] == "refused", row_refused
        finally:
            spike.close_handle(tok)


