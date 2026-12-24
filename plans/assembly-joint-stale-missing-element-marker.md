# Plan — Assembly joints stay permanently Invalid because a stale `?` missing-element marker is never cleared

Tracking issue: #3 (`issues/assembly-joint-stale-missing-element-marker.md`)

## 1. Objective

Stop Assembly joints from entering a permanent `Invalid` state caused by a stale `?`
missing-element marker, and close the related blind spots found during investigation.

Out of scope (tracked as a separate core issue, see §8):

- The `PropertyLinks.cpp` guard that prevents a persisted `?` name from being
  geometry-searched.

## 2. Evidence gathered before planning

All measurements taken in a live session (GUI, `FreeCAD 27.1.0 Dev Build`, HEAD `d235c8b0a7`)
against the real document `_0_TopAssembly` (843 objects, 49 documents loaded).

### 2.1 The defect reproduces

Five joints were `['Touched', 'Invalid']`, all with markers in a single reference:

| Joint | Stored reference | Stripped element resolves |
| --- | --- | --- |
| `Joint091` | `GT2_6_X` `['?Face5','?Face5']` | `Face5` |
| `Joint092` | `GT2_6_X` `['?Face10','?Face10']` | `Face10` |
| `Joint096` | `GT2_6_X001` `['?Face5','?Face5']` | `Face5` |
| `Joint097` | `GT2_6_X001` `['?Face9','?Face9']` | `Face9` |
| `Joint098` | `GT2_6_X001` `['?Face7','?Face7']` | `Face7` |

`GT2_6_X` and `GT2_6_X001` are `Up-to-date` `App::Link`s with 10 faces each. `execute()`
raised `Broken link in: Reference2` and `isRefValid()` returned `False` for each.

### 2.2 Write-back is a working proof of concept

Setting the stripped sub-names back and recomputing changed `Invalid` from **5 → 0** and
`Touched` from **25 → 7**. Three further recomputes did **not** re-introduce any marker, and
the five joints stayed `Up-to-date`. So the repair is stable, not just transient.

### 2.3 `getSubObject()` is not a validity oracle

Proposed in the issue, but unsound. On both `App::Link` and `PartDesign::Body`:

| call | `Face5` | `?Face5` | `Face99` (nonexistent) |
| --- | --- | --- | --- |
| `getSubObject(sub)` | `Face` | `Shape` | **`Shape`** — looks valid |
| `Shape.getElement(sub)` | `Face` | raises `ValueError` | raises `IndexError` |

`hasMissingElement()` exists only as `Data::`/`GeoFeature::` in C++; it is not on
`DocumentObject` in Python, so the issue's second suggestion is not callable here.

### 2.4 `resolveSubElement()` alone is also insufficient

| sub-name | `resolveSubElement(sub, True)[2] == sub` | element really exists |
| --- | --- | --- |
| `Face5` | True | True |
| `Face99` | **True** | **False** |
| `?Box.?Face5` | False | False |

It validates the *object path* only, never the element. Validity therefore needs both
checks:

```
valid  <=>  stripped resolves to itself  AND  the final element exists on the container
```

### 2.5 Second defect: `execute()` ignores `ref[1][1]`

`Joint089` is `Up-to-date` while holding a marker in the **second** entry:

```
Reference2: ['_2020_Profile1._2020_Profile1_i3.Face26',
             '_2020_Profile1._2020_Profile1_i3.?Vertex83']
```

`execute()` ([`JointObject.py:833`](src/Mod/Assembly/JointObject.py:833)) and
`isRefValid()` ([`UtilsAssembly.py:1230`](src/Mod/Assembly/UtilsAssembly.py:1230)) both test
only `ref[1][0]`. In this instance the vertex really exists, so nothing is visibly wrong —
but a genuinely missing vertex would raise no error at all, producing a silently wrong
joint. This is the opposite failure mode to the reported bug and is closed here.

### 2.6 `isRefValid()` is a structural predicate with many hot callers

Call sites: `getElementName` (`UtilsAssembly.py:298`), `getGlobalPlacement` (`:385`),
`findPlacement` (`:1054`), `getMovingPart`-adjacent selection code in `JointObject.py:2214`
and `:2219`, and three loops in `CommandCreateView.py` (`:191`, `:474`, `:598`).
`getGlobalPlacement` runs per joint per solve. Adding geometry lookups here would tax every
solve, so the expensive judgement is confined to `execute()`.

`getElementName()` returns `parts[-1]` unmodified, so a marked name such as `?Face5` reaches
`findPlacement()` and then `extract_type_and_number()`. Consumers must strip.

### 2.7 `ShuttleBody: Link broken!` is a different, self-healing condition

Chain: outer link → `ShuttleAssembly#ShuttleBody` (`App::Link`, `Invalid`) →
`Shuttle_v2.Body` (`PartDesign::Body`, `Up-to-date`). Recomputing only the intermediate link
cleared it and the outer link became `Up-to-date`. That is the partially-loaded-document
condition from the issue (item 2), not the permanent-failure defect, and it is **not**
addressed by this plan.

## 3. Design decisions (agreed in discussion)

1. **Assembly-only Python fix now**; the core `PropertyLinks` guard gets its own issue (§8).
2. **Validity = `resolveSubElement` + `getElement`**, both required (§2.4).
3. **Write-back happens inside `execute()`**, guarded by a per-joint re-entrancy flag and an
   "only if the cleaned name differs" check. Precedent: `updateJCSPlacements()` already
   assigns `Placement1`/`Placement2` during `execute()`.
4. **`isRefValid()` stays cheap and becomes marker-agnostic**, checking every requested
   entry; a separate `isRefResolvable()` does the geometric work and is called only by
   `execute()`. Consumers strip markers before use.
5. **All entries of the sub-name list are validated**, closing §2.5.

## 4. File inventory

### Modified

| File | Change |
| --- | --- |
| [`src/Mod/Assembly/UtilsAssembly.py`](src/Mod/Assembly/UtilsAssembly.py) | add `stripMissingMarkers()`, `isRefResolvable()`; rewrite `isRefValid()`; strip in consumers `getElementName`, `findPlacement`, `addTipNameToSub` |
| [`src/Mod/Assembly/JointObject.py`](src/Mod/Assembly/JointObject.py) | rewrite `execute()` broken-link handling; add re-entrancy guard on the joint proxy |
| [`src/Mod/Assembly/CMakeLists.txt`](src/Mod/Assembly/CMakeLists.txt) | register the new test in `AssemblyTests_SRCS` |

### Created

| File | Purpose |
| --- | --- |
| `src/Mod/Assembly/AssemblyTests/TestJointStaleMarker.py` | regression tests (§6) |

### Dependencies between files

- `JointObject.py` depends on the new helpers in `UtilsAssembly.py`; `UtilsAssembly.py` must
  land first (or in the same commit) for the test to import cleanly.
- `CMakeLists.txt` must list the test file, otherwise it is never copied into the build tree
  and cannot run.

No other files are anticipated. If coding reveals one, the process returns to Discussion.

## 5. Implementation sketch

### 5.1 `UtilsAssembly.py`

```python
def stripMissingMarkers(sub_name):
    """Remove FreeCAD's '?' missing-element markers from a sub-name.

    The marker is prepended by GeoFeature::_getElementName() while an element cannot be
    resolved. It says nothing about whether the element exists now.
    """
    if not sub_name:
        return sub_name
    return sub_name.replace("?", "")


def _split_element(sub_name):
    """Return (container_path, element) for a sub-name, element may be ''."""
    if not sub_name:
        return None, ""
    if "." in sub_name:
        container, element = sub_name.rsplit(".", 1)
        return container, element
    return None, sub_name


def isRefResolvable(ref, number_sub=None):
    """True if every sub-name of *ref* names an element that exists right now.

    Unlike isRefValid() this does geometry work, so it is only for callers that need a
    semantic answer (JointObject.execute()). A stale '?' marker is ignored: each name is
    stripped before it is resolved.
    """
    if ref is None or len(ref) != 2:
        return False
    obj, subs = ref
    if obj is None or subs is None:
        return False
    if number_sub is None:
        number_sub = len(subs)
    if len(subs) < number_sub:
        return False
    for sub in subs[:number_sub]:
        if not _isSubNameResolvable(obj, sub):
            return False
    return True


def _isSubNameResolvable(obj, sub_name):
    stripped = stripMissingMarkers(sub_name)
    if not stripped:
        return True                      # whole-object reference
    try:
        resolved = obj.resolveSubElement(stripped, True)
    except Exception:
        return False
    if resolved[2] != stripped:           # truncated or empty -> path did not resolve
        return False
    container, element = _split_element(stripped)
    if not element or not _isElementName(element):
        return True                       # not an element reference, path check is enough
    shape = obj.getSubObject(container) if container else Part.getShape(obj, noElementMap=True)
    if shape is None or not hasattr(shape, "getElement"):
        return False
    try:
        return shape.getElement(element) is not None
    except Exception:
        return False


def _isElementName(name):
    """Face12 / Edge3 / Vertex7 -- the element names getElement() accepts."""
    match = re.match(r"^(Face|Edge|Vertex)\d+$", name)
    return match is not None


def isRefValid(ref, number_sub):
    """Structural check only: is *ref* shaped like a usable reference?

    Cheap by design -- getGlobalPlacement()/findPlacement() call this per joint per solve.
    Missing-element markers are not rejected here: they are stale by the time this is
    asked, and rejecting them is what made joints permanently Invalid. Use
    isRefResolvable() when a semantic answer is required.
    """
    if ref is None:
        return False
    if len(ref) != 2:
        return False
    if ref[0] is None:
        return False
    if ref[1] is None or len(ref[1]) < number_sub:
        return False
    return True
```

Consumers get markers stripped:

- `getElementName(full_name)` -> `return stripMissingMarkers(parts[-1])`
- `findPlacement()` -> strip the `elt`/`vtx` values it extracts
- `addTipNameToSub()` -> strip `ref[1][0]` before splitting

### 5.2 `JointObject.py`

```python
class Joint:
    def __init__(self, obj):
        ...
        self._repairing = False          # re-entrancy guard for reference repair

    def _repairReference(self, joint, attr):
        """Clear stale missing-element markers on *attr* if the elements resolve now.

        Returns False if the reference still names an element that does not exist.
        """
        ref = getattr(joint, attr, None)
        if ref is None or len(ref) != 2:
            return True
        subs = list(ref[1])
        if not any("?" in s for s in subs):
            return UtilsAssembly.isRefResolvable(ref)
        if not UtilsAssembly.isRefResolvable(ref):
            return False                 # genuinely broken: let the caller raise
        cleaned = [UtilsAssembly.stripMissingMarkers(s) for s in subs]
        if cleaned == subs:
            return True
        if self._repairing:
            return True                  # never write back twice in one chain
        self._repairing = True
        try:
            setattr(joint, attr, (ref[0], cleaned))
        finally:
            self._repairing = False
        return True

    def execute(self, joint):
        errStr = joint.Label + ": " + QT_TRANSLATE_NOOP("Assembly", "Broken link in: ")
        for attr, name in (("Reference1", "Reference1"), ("Reference2", "Reference2")):
            if not self._repairReference(joint, attr):
                raise Exception(errStr + name)
        self.updateJCSPlacements(joint)
```

Notes:

- The old `len(joint.Reference1) == 2` guard on `Reference1` was inconsistent with
  `Reference2` (which lacked it); both use the same helper now.
- `_repairing` is per-proxy-instance, i.e. per joint, matching decision 3.
- A marker that cannot be resolved still raises, so real breakage is still reported.

### 5.3 `CMakeLists.txt`

Add `AssemblyTests/TestJointStaleMarker.py` to `AssemblyTests_SRCS` (after
`AssemblyTests/TestAssemblyLinkDelete.py`).

## 6. Tests (written first, expected to fail on current code)

New file `src/Mod/Assembly/AssemblyTests/TestJointStaleMarker.py`, following the structure of
[`TestAssemblyLinkDelete.py`](src/Mod/Assembly/AssemblyTests/TestAssemblyLinkDelete.py) (SPDX
header, `setUp`/`tearDown` document tracking, no GUI dependency).

| Test | Asserts | Fails on current code |
| --- | --- | --- |
| `test_stale_marker_joint_becomes_valid` | A joint whose `Reference2` holds `?Face1` while `Face1` exists recomputes without `execute()` raising; state is not `Invalid` | yes — raises `Broken link in: Reference2` |
| `test_stale_marker_is_cleared_from_property` | After recompute, `Reference2[1]` contains no `?` | yes — marker persists |
| `test_clearing_is_stable_across_recomputes` | Three further recomputes leave no marker and no `Invalid` | yes |
| `test_marker_in_second_entry_is_cleared` | `Reference2 = (obj, [good, "?Face1"])` is repaired too (§2.5) | yes |
| `test_genuinely_missing_element_still_raises` | `?Face99` on a 6-face box still raises `Broken link in:` | passes already — guards against the fix swallowing real errors |
| `test_isRefValid_accepts_stale_marker` | `isRefValid((obj, ["?Face1", "?Face1"]), 1)` is `True` | yes — returns `False` |
| `test_isRefValid_rejects_short_sublist` | `isRefValid((obj, ["Face1"]), 2)` is `False` | passes — protects the new entry-count logic |
| `test_isRefResolvable_distinguishes_cases` | `?Face1` -> True, `Face99` -> False, `?Box.?Face1` -> False | new API |

`test_genuinely_missing_element_still_raises` and `test_isRefValid_rejects_short_sublist` are
deliberately included as negative controls so the suite cannot be satisfied by simply
deleting the `?` check.

## 7. Validation steps

1. Run the new suite: `FreeCADCmd -t TestJointStaleMarker` (via `build/debug/bin/FreeCADCmd`).
2. Confirm all eight tests fail/pass exactly as the table predicts against unmodified
   sources (record the pre-fix output).
3. Apply the implementation, re-run until green.
4. Run the existing Assembly suites for regressions: `TestCore`, `TestCommandInsertLink`,
   `TestAssemblyLinkDelete`, `TestCommandCreateView`.
5. Manual check on a copy of `_0_TopAssembly`: the five joints recover, `Invalid` reaches 0,
   and the repaired sub-names persist after save and reload.
6. `python3 tools/lint/black.py` on the changed files.

## 8. Follow-up issue (separate, core)

Record, without claiming it was validated:

- [`PropertyLinks.cpp:519`](src/App/PropertyLinks.cpp:519) skips the geometry search when the
  shadow name already carries `?`, and the enclosing block at
  [`PropertyLinks.cpp:514`](src/App/PropertyLinks.cpp:514) only runs when the referenced
  geometry object itself recomputes. After a save/reload the shadow is rebuilt *from* the
  marked name, so the existing auto-repair can never fire — which is why the marker survives
  reloads. That is the general defect behind this symptom, affecting all workbenches, and it
  is not fixed by this plan.

## 9. Risks and limitations

- The repair writes a property during `execute()`; `_repairing` prevents recursion by
  construction, and three manual recomputes confirmed stability, but the automated suite
  must cover repeated recompute too (test 3).
- `isRefResolvable()` costs a `resolveSubElement` + `getElement` per reference. It is only
  called from `execute()`, i.e. once per joint per recompute, not per solve.
- Element names other than `Face`/`Edge`/`Vertex` are treated as path-only references. That
  matches how joints reference geometry, but datums (e.g. `X`, `Point`) rely on
  `getElementName()` returning `""`, which existing code already special-cases.
- The `ShuttleBody` partially-loaded-document condition (§2.7) is untouched and can still
  produce *correct* markers, which the repaired code will still report as broken until the
  element genuinely returns.
- Measurements come from one debug build on one machine and should be re-taken before being
  quoted upstream.
