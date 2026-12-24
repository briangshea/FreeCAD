<!--
Draft issue report for the FreeCAD project.

Target repository: https://github.com/FreeCAD/FreeCAD
Template: .github/ISSUE_TEMPLATE/1-FUNCTIONAL_PROBLEM_REPORT.yml
Base version when drafted: FreeCAD 27.1.0 dev build, self-built debug tree in /opt/FreeCAD

AI POLICY STATUS: THIS TEXT IS NOT SUBMITTABLE AS-IS.

FreeCAD's AI_POLICY.md forbids AI-generated issue prose. The wording below is technical
reference material assembled from source inspection and a live session; it must be
rewritten in the contributor's own words before it is filed, and the contributor must be
able to explain every claim. See "AI policy compliance" at the end of this file.
-->
### Disclosure

Assisted-by: DeepSeek (deepseek-v4.1-flash:cloud)

# Assembly joints stay permanently Invalid because a stale `?` missing-element marker is never cleared, even after the element resolves again

## Problem description

Joints in an assembly become permanently `Invalid` and permanently keep their dependants
`Touched`, so the document never settles after a recompute. The report window shows, one
line per affected joint:

```
Traceback (most recent call last):
  File ".../Mod/Assembly/JointObject.py", line 833, in execute
    raise Exception(errStr + "Reference2")
<class 'Exception'>: Cylindrical040: Broken link in: Reference2
```

and then a tail of `... still touched after recompute` warnings.

The joint is **not** actually broken. The reference points at a valid object; only a
leftover `?` prefix in the stored sub-name makes the joint consider itself broken, and
nothing ever removes that prefix once the element resolves again.

## Workbench affected?

Assembly

## Steps to reproduce

Observed with a saved, non-trivial document (`_0_TopAssembly`, 843 objects, 46 documents
open including many partially loaded sub-assemblies).

1. Open the parent assembly document.
2. Trigger a recompute.
3. Joints whose `Reference1`/`Reference2` sub-name begins with `?` raise
   `Broken link in: Reference2` and go `Invalid`; their dependants stay `Touched`.

In the observed document the affected joints are (by object name, label):

| Object | Label | State |
| --- | --- | --- |
| `Joint091` | `Cylindrical040` | `['Touched', 'Invalid']` |
| `Joint092` | `Distance075` | `['Touched', 'Invalid']` |
| `Joint096` | `Cylindrical042` | `['Touched', 'Invalid']` |
| `Joint097` | `Distance078` | `['Touched', 'Invalid']` |

A minimum reproduction should build an assembly joint, force the sub-name to acquire a
`?` marker (or load a document already containing one), then let the referenced geometry
resolve again and recompute.

## Expected behavior

Once `Face5` exists again on the referenced body, the joint references a valid element and
must become valid. The joint should not stay `Invalid` forever because of a stale marker.

## Actual behavior

The marker is never cleared, so the joint raises on every recompute. Because the joint
stays `Invalid`, objects that depend on it stay `Touched` forever; in the observed document
the recompute ended with ~25 objects still touched.

## Evidence from the live session

`Joint091` (`Cylindrical040`), `State = ['Touched', 'Invalid']`:

```
Reference1 -> ToothedGear   attached=True  subs=['Face1', 'Face1']
Reference2 -> GT2_6_X       attached=True  subs=['?Face5', '?Face5']
```

- Both referenced objects exist and are attached.
- `GT2_6_X` is an `App::Link` (`Up-to-date`) to `Body003` (`PartDesign::Body`,
  `Up-to-date`), which has **10 faces**, one face from the body's `Shape`.
- Stripping the marker and resolving the element **succeeds**:
  `GT2_6_X.getSubObject('Face5')` returns a face. So the geometry the joint needs is
  present.
- Neighbouring joints reference the same objects **without** a marker and are healthy:
  `Joint090`/`Distance074` -> `['Face3','Face3']`,
  `Joint093`/`Cylindrical041` -> `['Face7','Face7']`.

So the joint's failure is a direct consequence of the `?` marker, not of missing geometry.

## Analysis

The check is a **pure string test** with no element resolution, in
`src/Mod/Assembly/JointObject.py` (`execute()`, around lines 815-833):

```python
def execute(self, joint):
    errStr = joint.Label + ": " + QT_TRANSLATE_NOOP("Assembly", "Broken link in: ")
    if (
        hasattr(joint, "Reference1")
        and joint.Reference1 is not None
        and len(joint.Reference1) == 2
        and len(joint.Reference1[1]) != 0
        and (joint.Reference1[1][0].find("?") != -1)
    ):
        raise Exception(errStr + "Reference1")

    if (
        hasattr(joint, "Reference2")
        and joint.Reference2 is not None
        and len(joint.Reference2[1]) != 0
        and (joint.Reference2[1][0].find("?") != -1)
    ):
        raise Exception(errStr + "Reference2")
```

The same string test is used to reject references in
`src/Mod/Assembly/UtilsAssembly.py:1223` (`isRefValid()`), so an affected joint is also
treated as invalid by the placement/JCS code paths, not only by `execute()`.

The `?` prefix is FreeCAD's "missing element" marker: `Data::hasMissingElement()` and
`GeoFeature::hasMissingElement()` are used by the element-name mapper in
`src/App/PropertyLinks.cpp` (around lines 512-530) to decide whether a stored element name
needs re-resolution by geometry search. The marker is meaningful while the element really
is missing. It becomes **stale** when:

- the element resolves again, or
- the document is reloaded and the element is found, but the stored sub-name keeps its
  marker.

Nothing in the Assembly code clears the marker once the element is valid again, and
`execute()` never resolves the element to check. The result is a joint that can never
recover, which is a sticky permanent failure state.

There is a second, independent contributor in the observed session: the document had many
partially loaded sub-assemblies (`Changes to partial loaded document will not be saved`,
and repeated reloads of the same document). Recompute time varied between runs on the same
document (425 s, 351.7 s, 85.8 s), consistent with repeated partial-document loading rather
than a deadlock. Whether the marker is produced by partial loading or by an earlier
element-map regeneration, the recovery defect is the same.

## Resolution notes

Ordered by risk; each item is independently reviewable.

1. **Resolve before declaring broken** (smallest correct fix).
   In `JointObject.execute()`, do not raise merely because a sub-name contains `?`.
   Attempt to resolve the element against the referenced object (strip the marker and call
   `getSubObject()` / `hasMissingElement()`), and only raise if it genuinely cannot be
   found. Apply the same relaxation in `UtilsAssembly.isRefValid()`.

2. **Clear the stale marker once it resolves.**
   When the reference resolves without the marker, write the cleaned sub-name back to the
   property so the marker does not keep re-triggering, and so the file on disk is fixed as
   well. Care is needed to avoid touching the property on every recompute.

3. **Make the failure non-sticky in the UI.**
   A joint that cannot recover should be reportable without leaving its dependants
   permanently `Touched`; at minimum the `Invalid` state should not force an endless
   recompute loop.

4. **Regression test.**
   Build a joint whose `Reference*` sub-name carries a `?` marker while the referenced
   element exists, recompute, and assert the joint does not report a broken link and that
   the document settles (no objects left `Touched`). The test must fail against current
   code.

## Related but distinct symptom: `ShuttleBody: Link broken!`

The same session also printed, with no Python traceback:

```
ShuttleBody: Link broken!
Object: Body
File: Shuttle_v2.FCStd
```

That text comes from `LinkBaseExtension::extensionExecute()`
(`src/App/Link.cpp:332-355`), which returns the error when
`getTrueLinkedObject(true)` yields `nullptr`. `getTrueLinkedObject()` returns null when
the link target cannot be obtained, when the stored sub-name does not resolve, or when the
result is not attached (`src/App/Link.cpp:1694-1723`).

So this is a **genuine unresolved link**, not a stale marker:

| Symptom | Code path | Meaning |
| --- | --- | --- |
| `...: Link broken!` | `Link.cpp` `extensionExecute()` | `getTrueLinkedObject()` returned null: target or sub-name did not resolve |
| `...: Broken link in: Reference2` | `JointObject.py:833` | sub-name contains `?`, decided by a string test with no resolution attempt |

### What the failing chain looks like

`ShuttleBody` in `_0_TopAssembly` is an `App::Link` whose `LinkedObject` resolves to
`ShuttleAssembly#ShuttleBody`, and that intermediate is itself
**`State = ['Touched', 'Invalid', 'Expanded']`**. The error names `Body` in
`Shuttle_v2.FCStd`, and **that document was not loaded** in the session (45 documents
loaded, `Shuttle_v2` not among them).

The file on disk is intact: `Shuttle_v2.FCStd` contains an object named `Body`
(`PartDesign::Body`) among 120 objects. So this is a *partially loaded document* problem:
a link layer is `Invalid`, and the outer link cannot obtain a target it needs.

### Is this part of the joint issue?

**Partly, and only indirectly.**

- A link that cannot resolve is a plausible **source** of `?` markers: a joint referencing
  `ShuttleBody.<face>` records a missing element while `ShuttleBody` is broken, and that
  marker is then *correct*, not stale.
- It does **not** explain the case verified above. For `Joint091` the referenced object
  `GT2_6_X` resolved and `getSubObject('Face5')` returned a face, yet the sub-name still
  carried `?Face5`. That marker is unequivocally stale.

So there are **two related but distinct defects**:

1. `?` markers are never cleared once the element resolves, and `JointObject.execute()`
   raises on the marker without attempting resolution. This is the defect described above,
   and it is the one that keeps the document permanently `Touched`.
2. Links such as `ShuttleBody` fail to resolve because an intermediate link layer is
   `Invalid` while its document is only partially loaded. This can *produce* correct
   markers and is itself a defect (it correlates with the repeated
   `Reload partial document` / `Changes to partial loaded document will not be saved`
   lines, and with recompute times varying between runs on the same file: 425 s, 351.7 s,
   85.8 s).

Whether (2) is the original trigger that produced the markers, or whether the two are
independent, has not been established. A reproduction should establish the ordering.
Item (2) deserves its own issue.

## Relationship to the sub-assembly delete hang

This is a **separate defect** from "deleting a sub-assembly from a parent assembly hangs"
(see `issues/assembly-nested-subassembly-delete-hang.md`). That fix stops
`AssemblyLink::synchronizeComponents()` from recreating children during a delete. The
broken joints here reference gear/belt objects (`ToothedGear`, `GT2_6_X`), not children of
the deleted link, and the saved document contains no joint referencing that link's
children. The two problems were observed in the same session but have independent causes.

## AI policy compliance

Per `AI_POLICY.md`, the contributor files this report and must rewrite the prose. The code
references, the live-session values and the state strings above are factual inputs; the
analysis and resolution notes are a starting point, not a claim of human review or testing.
The measurements come from a debug build on one machine and should be re-taken before being
quoted in the filed issue.
