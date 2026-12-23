<!--
Draft issue report for the FreeCAD project.

Target repository: https://github.com/FreeCAD/FreeCAD
Template: .github/ISSUE_TEMPLATE/1-FUNCTIONAL_PROBLEM_REPORT.yml
Base version when drafted: FreeCAD 27.1.0 dev build, self-built debug tree in /opt/FreeCAD

AI POLICY STATUS: THIS TEXT IS NOT SUBMITTABLE AS-IS.

FreeCAD's AI_POLICY.md forbids AI-generated issue prose. The wording below is
technical reference material assembled from source inspection and a live session;
it must be rewritten in the contributor's own words before it is filed, and the
contributor must be able to explain every claim. See "AI policy compliance" at the
end of this file.
-->
### Disclosure

Assisted-by: DeepSeek (deepseek-v4.1-flash:cloud)

# Deleting a sub-assembly from a parent assembly appears to hang, and floods the report window with Coin `removeChild` errors

## Problem description

Deleting a sub-assembly (an `Assembly::AssemblyLink`) that is a member of another
assembly does not complete in reasonable time, and the report window fills with
repeated Coin warnings:

```
Coin error in SoGroup::removeChild(): tried to remove non-existent child 0x5555... (Separator)
```

Nine such lines were observed for one delete attempt. The operation was reported as
"gets stuck" and needed the application to be closed.

Two separate problems are involved and should not be conflated:

1. the Coin `removeChild` warnings, which come from a double teardown of the dragger
   node in the assembly view provider, and
2. the slow/non-terminating delete, which comes from how component and joint removal
   interacts with `AssemblyLink` re-synchronisation and the assembly solver.

## Workbench affected?

Assembly

## Steps to reproduce

Observed with a saved, non-trivial document (`_0_TopAssembly`): 894 objects, 81
top-level components, 39 `Assembly::AssemblyLink` objects, and one
`App::DocumentObjectGroup` (`Group001`) holding 25 assembly links.

1. Open the parent assembly document.
2. Select a sub-assembly link in the tree. The observed case was
   `RightTrolleyAssembly` (`Assembly::AssemblyLink`, `Rigid = True`,
   `LinkedObject` -> `LeftTrolley_v5#Assembly`), whose `Group` holds 13 link
   children, and which is referenced by joints `Joint062`, `Joint063`, `Joint069`.
3. Delete it.
4. The report window shows the repeated Coin `removeChild` warnings and the
   operation does not finish in a useful time.

The delete path for a link is
`ViewProviderAssemblyLink::onDelete()` ->
`GroupExtension::removeObjectsFromDocument()`
(`src/Mod/Assembly/Gui/ViewProviderAssemblyLink.cpp:130`,
`src/App/GroupExtension.cpp:162`).

## Expected behavior

The sub-assembly link is removed together with its generated link children and the
joints that referenced it. No Coin warnings. The parent assembly stays consistent and
the operation completes in interactive time.

## Actual behavior

- The report window receives one Coin `removeChild` warning per assembly view provider
  torn down during the operation.
- The delete appears to hang. In this document the cost is not a small constant:
  a single recompute-to-settle of the parent assembly measures **30.66 s**
  (894 objects, debug build), so any code path that issues one recompute per removed
  object is unusable interactively.

### Established: it is an infinite loop, not slow compute

Reproduced headlessly on the current tree (see "Reproduction" below). The loop is:

1. `GroupExtension::removeObjectsFromDocument()` calls
   `removeObject(grp.front())` on a child of the `AssemblyLink`'s `Group`.
2. That child disappears, so `synchronizeComponents()` no longer finds a matching
   link for the source component and **creates a replacement `App::Link`**, adding it
   back to `Group` (`AssemblyLink.cpp:509`-`516`).
3. The `Group` mutation fires `AssemblyLink::onChanged()` -> `updateContents()` ->
   `synchronizeComponents()` again, so the loop never empties the group.

Direct measurement: removing `BeltWheel_Spacer` from `RightTrolleyAssembly.Group` and
recomputing re-creates `App::Link BeltWheel_Spacer` linked to `LeftTrolley_v5#BeltWheel_Spacer`
**every single time**, for all five rounds attempted, and `link.Group` returns to its
original 13 entries. The hung run emitted 3,258 identical
`Transaction locked, ignore new transaction 'Change BeltWheel_Spacer.Label'` lines, one per
iteration, which is the label assignment at `AssemblyLink.cpp:513`.

## Analysis

### A. The Coin warning has exactly one possible source

`pcRoot->removeChild()` appears once in the Assembly module, in
`ViewProviderAssembly::unsetDragger()` (`src/Mod/Assembly/Gui/ViewProviderAssembly.cpp:410`):

```cpp
void ViewProviderAssembly::unsetDragger()
{
    pcRoot->removeChild(asmDraggerSwitch);   // no guard, called first
    if (asmDragger) { ... asmDragger = nullptr; }
    if (asmDraggerSwitch) { ... asmDraggerSwitch = nullptr; }   // check comes too late
}
```

Its counterpart `setDragger()` asserts `!asmDragger` before inserting, and
`unsetEdit()` calls `unsetDragger()` unconditionally. A second teardown, or a teardown
after a partially failed `setDragger()`, therefore passes a stale pointer to
`removeChild`, which is precisely the reported message. The message is a symptom of
non-idempotent teardown, not of the delete itself.

### B. Component removal re-enters `AssemblyLink` synchronisation

`GroupExtension::removeObjectsFromDocument()` loops until the group is empty
(`src/App/GroupExtension.cpp:162`), and the per-object step
`removeObjectFromDocument()` returns early **without ungrouping** when an entry is null
or detached (`src/App/GroupExtension.cpp:176`). If such an entry exists, the loop cannot
make progress. In the document inspected there were no null or detached entries, so this
spin was not active in that state; it remains a latent hazard.

Every child removal mutates `AssemblyLink::Group`, which triggers
`AssemblyLink::onChanged()` (`src/Mod/Assembly/App/AssemblyLink.cpp:117`). That handler
calls `updateContents()` on **every `AssemblyLink` in the object's InList**, and
`updateContents()` runs `synchronizeComponents()` plus `synchronizeJoints()`
(`src/Mod/Assembly/App/AssemblyLink.cpp:328`). `synchronizeComponents()` is not read
only: for each component of the linked assembly that it cannot match, it
**creates a new link object and adds it back into `Group`**
(`src/Mod/Assembly/App/AssemblyLink.cpp:459`-`516`), and removes links that are no longer
valid (`src/Mod/Assembly/App/AssemblyLink.cpp:548`). There is no re-entrancy guard around
this path.

So deleting N children of one link drives N rounds of "re-synchronise every dependent
`AssemblyLink`, possibly adding and removing objects", each of which is itself a `Group`
mutation. The observed link has 13 children and there are 39 `AssemblyLink` objects in
the document.

### C. Joints are deleted one at a time, each removal recomputing the assembly

`ViewProviderAssembly::canDelete()` (`src/Mod/Assembly/Gui/ViewProviderAssembly.cpp:1348`)
collects the joints attached to the object being deleted and removes them one by one
through `Gui::Command::doCommand` from inside the delete. Joint removal invalidates the
assembly, and `AssemblyObject::getJoints()` additionally prunes incomplete joints by
calling `removeObject()` while iterating
(`src/Mod/Assembly/App/AssemblyObject.cpp:1303`). With three joints on the observed link
this is three more removals, each able to trigger a solver pass.

### Cost amplification

Measured on the actual document (`_0_TopAssembly`, FreeCAD 27.1.0 debug build):

| Quantity | Value |
| --- | --- |
| objects in document | 894 |
| top-level components in `Assembly.Group` | 81 |
| `AssemblyLink` objects in document | 39 |
| children of the deleted link's `Group` | 13 |
| joints referencing the deleted link | 3 |
| recompute-to-settle of the parent assembly | 30.66 s |

Sixteen removals against a 30 s recompute is minutes of unresponsiveness, which matches
the reported "gets stuck" without requiring an infinite loop.

## Resolution notes

Chosen approach (see `plans/assembly-nested-subassembly-delete-hang.md`): suppress
regeneration while an `AssemblyLink` is being deleted. This fixes the cause, not the
symptom: `AssemblyLink` regenerates its own derived children, which is what prevents
`removeObjectsFromDocument()` from ever emptying the group.

1. **Suppress regeneration during deletion (the actual hang fix).**
   Add a `m_deleting` flag to `AssemblyLink`; make `updateContents()` a no-op while it is
   set; set the flag in `ViewProviderAssemblyLink::onDelete()` before removing the
   children. `updateContents()` is the single choke point through which both
   `synchronizeComponents()` and `synchronizeJoints()` are reached.

2. **Make dragger teardown idempotent** (fixes the Coin `removeChild` warnings; separate
   defect). In `unsetDragger()` null-check `asmDraggerSwitch` before calling `removeChild`
   and return early when the pointer is already null.

Follow-ups (out of scope for this fix):

- Batch the delete so it recomputes once instead of per object (largest remaining
  performance win given the measured 30 s recompute).
- Stop removing joints through `doCommand` from inside `canDelete()`.
- The unbounded `while (Group.getSize() > 0)` loop in `GroupExtension` is a latent hazard
  for other callers but is deliberately left unchanged.

## Follow-up observation from a real session (SEPARATE, diagnosed below)

A run on the user's document showed the delete now **completes** rather than looping
forever, but the same session reported joints with a broken `Reference2`
(`Fixed001`, `Cylindrical040/042`, `Distance075/078`) and a recompute that never settles
(`... still touched after recompute` for ~25 objects).

### Diagnosis (from the live session)

The joints named in the log are identified by **Label**, not by object name. In
`_0_TopAssembly` they are `Joint091`, `Joint092`, `Joint096`, `Joint097`, all with
`State = ['Touched', 'Invalid']`. Their references are, for example:

```
Joint091 (Cylindrical040)
  Reference1 -> ToothedGear   attached=True  subs=['Face1','Face1']
  Reference2 -> GT2_6_X       attached=True  subs=['?Face5','?Face5']
```

The `?` prefix is FreeCAD's marker for a **missing element**. `JointObject.py:833`
raises `Broken link in: Reference2` precisely when a sub-name contains `?`. Both
referenced objects exist and are attached, but they report **0 subobjects** — their
geometry is not resolved in this session — so `Face5` cannot be located. The joints
reference **ToothedGear / GT2_6_X**, which are in no way children of
`RightTrolleyAssembly`.

### Conclusion: unrelated to the delete fix

- The broken joints reference gear/belt objects, not anything this delete removes.
- The saved document has **0** joints referencing `RightTrolleyAssembly`'s children.
- `ensureNoJointGroup()` only deletes a link's own `Joints` group, so it cannot create
  these joints.
- The recompute time varies between runs on the same document (425 s, 351.7 s, 85.8 s),
  which is characteristic of repeated partial-document loading, not a deadlock.

This is a separate pre-existing defect: **joints holding `?FaceN` element references that
no longer resolve, leaving them Invalid and keeping dependants permanently Touched.**
It deserves its own issue and is not addressed here.

## Implementation status

Implemented and validated locally on a self-built debug tree (FreeCAD 27.1.0):

- `AssemblyLink` gained `m_deleting` plus `setDeleting()` / `isDeleting()`
  (`AssemblyLink.h`, `AssemblyLink.cpp`).
- `synchronizeComponents()` gained a `skipAdd` parameter (default `false`). While deleting,
  components present in the linked assembly but missing from the link are **not**
  re-created. Matching and pruning of existing children still happen, and joint
  synchronisation is untouched.
- `ViewProviderAssemblyLink::onDelete()` sets the flag before calling
  `removeObjectsFromDocument()`.
- Python bindings added (`AssemblyLink.pyi`, `AssemblyLinkPyImp.cpp`) so the flag can be
  driven from a headless test.
- New regression test `AssemblyTests/TestAssemblyLinkDelete.py`, registered in
  `CMakeLists.txt`. It covers rigid and flexible links.

Validation evidence:

| Check | Result |
| --- | --- |
| Delete on the real `0_TopAssembly` document, pre-fix | never returns (watchdog kill) |
| Delete on the real document, post-fix | returns; `link.Group` goes 13 -> 0 |
| Recompute after delete, post-fix | children stay gone |
| Linked source document after delete | intact (119 objects) |
| New test with fix disabled | FAILS: `3 != 0` flexible, `2 != 0` rigid (children regenerated) |
| New test with fix | PASSES (rigid + flexible) |
| Full `TestAssemblyApp` suite | 23 tests, OK |
| Vetoed delete (flag cleared, link touched) | 13 children, same as unflagged control -> link recovers |

Not covered: the Coin `removeChild` warnings come from a separate non-idempotent
`unsetDragger()` teardown and are unchanged by this fix. The per-object recompute cost
(a single recompute of the parent assembly measures ~30 s on a debug build) is also
untouched; batching the delete is a follow-up.

## Reproduction

Headless, nothing saved. Requires the `0_TopAssembly.FCStd` document:

```
REPRO_TIMEOUT=600 FreeCADCmd -c "exec(open('tmp_asm_delete/repro_link_delete.py').read())"
```

The script opens the document, then calls
`RightTrolleyAssembly.removeObjectsFromDocument()` under a watchdog. Without a fix it
does not return (observed: still looping after seven minutes; a later run produced 3,258
label-transaction warnings before being killed).

The smaller probe that isolates the re-add, without deleting the assembly:

```
FreeCADCmd -c "exec(open('tmp_asm_delete/probe_sync.py').read())"
```

It removes `BeltWheel_Spacer` from the link and recomputes; the child is re-created on
every round and `link.Group` returns to 13 entries.

## Validation plan

- Fix confirmed when `probe_sync.py` reports the child stays gone after all rounds and
  `link.Group` shrinks, and when `repro_link_delete.py` returns instead of hanging.
- Then check that the Coin `removeChild` warnings are gone (cheapest signal for item 1)
  and that the whole delete finishes in one recompute.
- Note: attaching gdb to the hung process is blocked in this environment
  (`ptrace_scope`), which is why the mechanism was established from the log and the
  isolated probe rather than a captured call stack. A stack capture on a machine that
  allows `ptrace` is still worth having before filing upstream.

## AI policy compliance

Per `AI_POLICY.md`, the contributor files this report and must rewrite the prose. The
code references, measurements and the nine-line log excerpt above are factual inputs; the
analysis and the resolution notes are a starting point, not a claim of review or testing
by a human. The measurements come from a debug build on one machine and must be re-taken
before being quoted in the filed issue.
