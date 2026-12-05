"""shell_ps_verbs.py -- the PowerShell write-verb axis.

WHY THIS IS AN ENUMERATION AND NOT A DERIVATION, measured 2026-08-03:
nothing the shell supplies answers "does this verb write?" on Windows
PowerShell 5.1.

  * ``Get-Verb``'s ``Description`` is EMPTY on 5.1.
  * ``Get-Verb``'s ``Group`` DOES NOT separate direction:
        Add, Set, Remove, Clear, New, Copy, Move, Rename -> Common
        Get, Find, Search, Select, Show                  -> Common
        Write -> Communications        Read -> Communications

``(Get-Command X).Parameters`` derives the FLAG axis; it does NOT derive verb
MEMBERSHIP. So this set is enumerated, and per ADR-072 an enumeration standing
for a CLASS on floor-visibility code ships with a NAMED ENFORCER -- here
``test_every_declared_ps_write_cmdlet_still_takes_a_path_parameter`` and
``test_no_pathful_write_cmdlet_is_silently_absent``. A miss in this set is a
SILENT BYPASS, not a loud failure, which is the severity tier ADR-072 names.

pwsh-7 derivability: UNVERIFIED (pwsh absent at build time).

OPEN, AND THE ENFORCER IS DELIBERATELY RED ON IT -- do not green it here.
``Import-Alias`` / ``Import-Clixml`` / ``Import-Csv`` are in an in-scope module
(Utility), take a path-family parameter, and carry the write-ish verb ``import``
-- so the enforcer derives them -- but all three READ their ``-Path`` and none
of them writes. Verified at source 2026-08-05 against the shell's own help:
none declares ANY output-file parameter, and Import-Clixml / Import-Csv do not
even carry ``-WhatIf`` / ``-Confirm`` (Import-Alias does, because it mutates the
SESSION alias table -- still not a file). Declaring them WRITE would fabricate a
write target from a read source, which is the precise defect this slice exists
to remove. They belong on the plan's closed exclusion list beside ``add-type``
(same reason: ``-Path`` is an input), but that list is PLAN-SUPPLIED and the
executor may not extend it -- so this is a handback item for the Planner to rule
on, and ``test_no_pathful_write_cmdlet_is_silently_absent`` stays RED until then.
"""
from __future__ import annotations

#: Cmdlets whose verb is write-ish AND which name a filesystem location.
#: Derived from `(Get-Command).Parameters` at authoring time; PINNED by the
#: enforcer, which re-derives at test time and fails on absence in EITHER
#: direction. Lowercased bare names -- the funnel lowercases before lookup.
_PS_WRITE_CMDLETS: frozenset[str] = frozenset({
    # Microsoft.PowerShell.Management
    "add-content", "copy-item", "copy-itemproperty", "move-item",
    "move-itemproperty", "new-item", "new-itemproperty", "rename-item",
    "rename-itemproperty", "set-content", "set-item", "set-itemproperty",
    # Microsoft.PowerShell.Utility
    "export-alias", "export-clixml", "export-csv", "export-formatdata",
    "out-file", "tee-object", "trace-command", "unblock-file",
    # Microsoft.PowerShell.Security
    "new-filecatalog", "protect-cmsmessage", "set-acl",
    "set-authenticodesignature", "unprotect-cmsmessage",
})

#: Cmdlets that DELETE rather than write: verb is `remove` or `clear`.
#: Floor-neutral (gate.py treats WRITE and DELETE alike) but NOT
#: marker-neutral -- a remove-item mis-filed as WRITE loses MARKER_DELETE
#: downstream in a3_band. Same provenance, same enforcer.
_PS_DELETE_CMDLETS: frozenset[str] = frozenset({
    # Microsoft.PowerShell.Management -- verb is `remove` or `clear`
    "clear-content", "clear-item", "clear-itemproperty",
    "remove-item", "remove-itemproperty",
})


def ps_write_cmdlets() -> frozenset[str]:
    """The write-ish cmdlet set, for the funnel and the enforcer alike.
    ONE source; a second copy would drift the day someone edits the other."""
    return _PS_WRITE_CMDLETS


def ps_delete_cmdlets() -> frozenset[str]:
    """The delete-ish cmdlet set. See ``ps_write_cmdlets``."""
    return _PS_DELETE_CMDLETS
