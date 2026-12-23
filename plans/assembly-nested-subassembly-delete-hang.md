# Fix: deleting a sub-assembly from a parent assembly hangs (infinite loop)

## Objective

Stop the infinite loop when deleting an `Assembly::AssemblyLink` that is a member of
another assembly. The delete never terminates (the GUI hangs with no output).

Reference issue: `issues/assembly-nested-subassembly-delete-hang.md`
(GitHub issue #1 on `briangshea/FreeCAD`).

## Root cause (confirmed by reproduction)

The generated children of an `AssemblyLink` are **derived data**, regenerated from the
linked source assembly on every recompute. Deleting them one by one does not stick:

1. `ViewProviderAssemblyLink::onDelete()` calls
   `GroupExtension::removeObjectsFromDocument()` on the link's `Group` children
   (`src/Mod/Assembly/Gui/ViewProviderAssemblyLink.cpp:130`).
2. Removing a child mutates `Group`, which triggers `AssemblyLink::onChanged()` ->
   `updateContents()` -> `synchronizeComponents()`.
3. `synchronizeComponents()` finds no matching link for the source component and creates
   a replacement `App::Link`, adding it back to `Group`
   (`src/Mod/Assembly/App/AssemblyLink.cpp:459`-`516`).
4. `GroupExtension::removeObjectsFromDocument()` loops `while (Group.getSize() > 0)`
   (`src/App/GroupExtension.cpp:164`), but the group never empties, so it spins forever.

The defect is that `AssemblyLink` regenerates its own derived children while it is being
deleted. The `GroupExtension` loop is merely where the cycle manifests; it is not the
cause.

### Evidence

- `tmp_asm_delete/repro_link_delete.py` calls
  `RightTrolleyAssembly.removeObjectsFromDocument()` on the real document and never
  returns (killed by a watchdog; a prior run logged 3,258 identical
  `Transaction locked, ignore new transaction 'Change BeltWheel_Spacer.Label'` lines — one
  per loop iteration, the label write at `AssemblyLink.cpp:513`).
- `tmp_asm_delete/probe_sync.py` removes `BeltWheel_Spacer` from the link and recomputes:
  it is re-created as `App::Link` on all five rounds; `link.Group` stays at 13.
- Synthetic fixtures without joints **return** cleanly; the real document (whose children
  are referenced by joints) hangs, because the joint recompute regenerates the child
  synchronously inside the removal loop.

## Chosen approach: suppress regeneration while deleting (cause-level fix)

Mark the `AssemblyLink` as "being deleted" before its children are removed, and make
`updateContents()` a no-op while that flag is set. This stops `synchronizeComponents()`
(and `synchronizeJoints()`) from resurrecting the children mid-delete, so the
`removeObjectsFromDocument()` loop terminates naturally.

`updateContents()` is the single choke point: both `synchronizeComponents()` and
`synchronizeJoints()` are reached only through it, and `AssemblyLink::execute()` calls it
directly (`AssemblyLink.cpp:103`).

### Why a dedicated flag, not an existing status

- `ObjectStatus::Remove` is set on each *child* during its own removal, not on the link
  before its children are removed.
- `ObjectStatus::Destroy` is only set on the link at the very end, after the loop has
  already hung.

A dedicated `m_deleting` flag can be set before the first child removal, when it matters.

## Files to modify

| File | Change |
| --- | --- |
| `src/Mod/Assembly/App/AssemblyLink.h` | Add `bool m_deleting = false` plus `setDeleting()` / `isDeleting()`. |
| `src/Mod/Assembly/App/AssemblyLink.cpp` | Early-return from `updateContents()` while `m_deleting` is set; implement the accessors. |
| `src/Mod/Assembly/Gui/ViewProviderAssemblyLink.cpp` | Call `link->setDeleting(true)` before the existing `removeObjectsFromDocument()` `doCommand`. |

No changes to `GroupExtension`, `Document`, or any other core file.

## Implementation detail

### 1. `AssemblyLink.h`

```cpp
public:
    /// Mark/unmark this link as being deleted. While deleting, updateContents() is a
    /// no-op so synchroniseComponents() cannot resurrect children being removed.
    void setDeleting(bool deleting);
    bool isDeleting() const;

private:
    bool m_deleting = false;
```

### 2. `AssemblyLink.cpp`

```cpp
void AssemblyLink::updateContents()
{
    if (m_deleting) {
        return;  // children are being removed; do not regenerate them
    }
    synchronizeComponents();
    if (isRigid()) {
        ensureNoJointGroup();
    }
    else {
        synchronizeJoints();
    }
    purgeTouched();
}

void AssemblyLink::setDeleting(bool deleting)
{
    m_deleting = deleting;
}

bool AssemblyLink::isDeleting() const
{
    return m_deleting;
}
```

### 3. `ViewProviderAssemblyLink.cpp`

```cpp
bool ViewProviderAssemblyLink::onDelete(const std::vector<std::string>& subNames)
{
    Q_UNUSED(subNames)

    // Prevent synchroniseComponents() from regenerating the children while they are
    // being removed; otherwise removeObjectsFromDocument() never empties the group.
    if (auto* link = dynamic_cast<Assembly::AssemblyLink*>(getObject())) {
        link->setDeleting(true);
    }

    Gui::Command::doCommand(
        Gui::Command::Doc,
        "App.getDocument(\"%s\").getObject(\"%s\").removeObjectsFromDocument()",
        getObject()->getDocument()->getName(),
        getObject()->getNameInDocument()
    );

    return ViewProviderPart::onDelete(subNames);
}
```

`setDeleting(false)` is not needed afterward because the object is deleted at the end of
`onDelete()`; the flag lives and dies with the object.

## Test plan

Add a headless regression test that fails (hangs) against current code and passes after
the fix. The fixture must reproduce the synchronous regeneration the real document
exhibits, so it must include the joints that reference the children, not just a clean
group.

1. Create a source assembly `SubAsm` containing a `Part::Box`; save it so it can be
   linked.
2. Create a parent assembly holding an `AssemblyLink` to `SubAsm#Assembly`, add a joint
   that references the link, and recompute so the generated child and the joint exist.
3. Assert `len(link.Group) > 0`.
4. Call `link.removeObjectsFromDocument()` **under a timeout/watchdog**:
   - Pre-fix: it does not return (the test run itself stalls).
   - Post-fix: it returns.
5. Assert `len(link.Group) == 0`, the generated child is gone from the document, and the
   source `SubAsm` objects are untouched.

The existing `tmp_asm_delete/` probes are the manual reproduction scripts; the new test
will be added under `src/Mod/Assembly/AssemblyTests/` and registered in
`src/Mod/Assembly/CMakeLists.txt`.

## Validation checklist

- [ ] New regression test hangs/fails before the fix, passes after.
- [ ] `tmp_asm_delete/repro_link_delete.py` returns instead of hanging.
- [ ] Deleting the sub-assembly no longer floods the report view.
- [ ] Parent assembly stays consistent; source assembly untouched.

## Open items / out of scope

- The Coin `removeChild` warnings are a separate, non-idempotent teardown defect in
  `ViewProviderAssembly::unsetDragger()` and are not addressed here.
- "Recompute once instead of per object" performance work remains a follow-up.
- The unbounded `while` loop in `GroupExtension::removeObjectsFromDocument()` is a latent
  hazard for other callers, but is deliberately left unchanged to keep this fix localized
  and cause-level.

## File inventory

Modified (3):

- `src/Mod/Assembly/App/AssemblyLink.h`
- `src/Mod/Assembly/App/AssemblyLink.cpp`
- `src/Mod/Assembly/Gui/ViewProviderAssemblyLink.cpp`

Created (1, test):

- a regression test under `src/Mod/Assembly/AssemblyTests/` (path per existing layout),
  registered in `src/Mod/Assembly/CMakeLists.txt`.

If implementation reveals additional files outside this inventory, the process returns to
the Discussion phase to reassess scope.
