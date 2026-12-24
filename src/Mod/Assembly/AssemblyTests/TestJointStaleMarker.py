# SPDX-License-Identifier: LGPL-2.1-or-later
# SPDX-FileCopyrightText: 2026 FreeCAD contributors
# SPDX-FileNotice: Part of the FreeCAD project.

################################################################################
#                                                                              #
#   FreeCAD is free software: you can redistribute it and/or modify            #
#   it under the terms of the GNU Lesser General Public License as             #
#   published by the Free Software Foundation, either version 2.1              #
#   of the License, or (at your option) any later version.                     #
#                                                                              #
#   This library is distributed in the hope that it will be useful,            #
#   but WITHOUT ANY WARRANTY; without even the implied warranty of             #
#   MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the              #
#   GNU Lesser General Public License for more details.                         #
#                                                                              #
#   You should have received a copy of the GNU Lesser General Public           #
#   License along with FreeCAD. If not, see https://www.gnu.org/licenses       #
#                                                                              #
################################################################################

"""
Regression tests for stale '?' missing-element markers on assembly joints.

GeoFeature::_getElementName() prefixes an element name with '?' while the name cannot be
resolved. Nothing clears that prefix once the element resolves again, and JointObject's
former execute() raised on the marker without ever trying to resolve it, so a joint could
stay Invalid forever even though the geometry it referenced was present.

The reference shapes are written directly rather than through the GUI: assigning a sub-name
list to Reference1/Reference2 stores the string verbatim, which is what lets these tests
build the reported state without needing a saved document.
"""

import unittest

import FreeCAD as App
import Part

import JointObject
import UtilsAssembly  # noqa: F401  (ensures the Assembly module is loaded)

MARKER = "?"


def _marked(sub):
    return MARKER + sub


def _strip(sub):
    return sub.replace(MARKER, "")


class JointStaleMarkerBase(unittest.TestCase):
    """Builds an assembly with a joint whose references can be forced into a marked state."""

    def setUp(self):
        self._documents = []
        self._doc = self._track(App.newDocument("StaleMarker"))
        self._asm = self._doc.addObject("Assembly::AssemblyObject", "Assembly")
        self._box1 = self._doc.addObject("Part::Box", "Box1")
        self._box2 = self._doc.addObject("Part::Box", "Box2")
        self._box1.Length = 10.0
        self._box2.Length = 10.0
        self._doc.recompute()
        self._asm.addObject(self._box1)
        self._asm.addObject(self._box2)
        self._doc.recompute()

    def tearDown(self):
        for name in reversed(self._documents):
            if App.getDocument(name) is not None:
                App.closeDocument(name)

    def _track(self, doc):
        self._documents.append(doc.Name)
        return doc

    def _make_joint(self):
        joint = self._doc.addObject("App::FeaturePython", "Joint")
        JointObject.Joint(joint, 0)
        self._doc.recompute()
        return joint

    def _set_refs(self, joint, ref1, ref2):
        joint.Reference1 = ref1
        joint.Reference2 = ref2
        self._doc.recompute()

    def _arm_marked_refs(self, joint, ref1, ref2):
        """Store marked references without letting execute() repair them yet.

        Assigning Reference1/Reference2 fires onChanged(), which recomputes synchronously,
        so a marker written through a live proxy is cleared before a test can observe it.
        Holding the proxy's repair guard closed during the assignment reproduces the state a
        document has after loading a file that already contains the marker: the property holds
        the marked name and nothing has looked at it yet. Clearing the guard then lets the
        normal recompute do the repair.
        """
        proxy = joint.Proxy
        proxy._repairing_reference = True
        try:
            joint.Reference1 = ref1
            joint.Reference2 = ref2
        finally:
            proxy._repairing_reference = False
        return joint

    def _face_count(self, obj):
        return len(obj.Shape.Faces)

    def _execute_state(self, joint):
        """Call execute() directly so a failure is observed as a raise, not just an Invalid flag."""
        joint.Proxy.execute(joint)


class TestStaleMarkerRecovery(JointStaleMarkerBase):
    """A marker that no longer applies must be cleared instead of failing forever."""

    def test_stale_marker_joint_becomes_valid(self):
        """The element resolves, so execute() must not report a broken link."""
        joint = self._make_joint()
        self.assertEqual(self._face_count(self._box1), 6)
        # Force the reported state: a valid element name wearing a marker. Recompute is left
        # out here so the stored marker can be observed before anything repairs it.
        joint = self._make_joint()
        self._arm_marked_refs(
            joint,
            (self._box1, ["Face1", "Face1"]),
            (self._box2, [_marked("Face1"), _marked("Face1")]),
        )
        self.assertIn(MARKER, joint.Reference2[1][0], "test setup did not persist the marker")

        self._doc.recompute()

        self.assertNotIn(MARKER, joint.Reference2[1][0])
        self.assertNotIn("Invalid", joint.State)
        # And a direct call must not raise either.
        try:
            self._execute_state(joint)
        except Exception as exc:  # noqa: BLE001 - the raise is the bug
            self.fail(f"execute() reported a broken link for a valid element: {exc}")

    def test_stale_marker_is_cleared_from_property(self):
        """The repaired name must be written back so it stops re-triggering."""
        joint = self._make_joint()
        self._arm_marked_refs(
            joint,
            (self._box1, ["Face1", "Face1"]),
            (self._box2, [_marked("Face1"), _marked("Face1")]),
        )
        self.assertIn(MARKER, joint.Reference2[1][0], "test setup did not persist the marker")

        self._doc.recompute()

        self.assertEqual(joint.Reference2[1], ["Face1", "Face1"])

    def test_clearing_is_stable_across_recomputes(self):
        """Repairing must not resurrect the marker on later passes."""
        joint = self._make_joint()
        self._set_refs(
            joint,
            (self._box1, ["Face1", "Face1"]),
            (self._box2, [_marked("Face1"), _marked("Face1")]),
        )
        self._execute_state(joint)

        for _ in range(3):
            self._doc.recompute()
            self.assertEqual(joint.Reference2[1], ["Face1", "Face1"])
            self.assertNotIn("Invalid", joint.State)

    def test_marker_in_second_entry_is_cleared(self):
        """execute() and isRefValid() used to inspect only the first entry of the sub-list."""
        joint = self._make_joint()
        self._arm_marked_refs(
            joint,
            (self._box1, ["Face1", "Face1"]),
            (self._box2, ["Face1", _marked("Face1")]),
        )
        self.assertNotIn(MARKER, joint.Reference2[1][0])
        self.assertIn(MARKER, joint.Reference2[1][1], "test setup did not persist the marker")

        self._doc.recompute()

        self.assertEqual(joint.Reference2[1], ["Face1", "Face1"])


class TestRestoredProxy(JointStaleMarkerBase):
    """A proxy unpickled from a document never runs __init__, so optional state is missing."""

    def test_execute_works_without_guard_attribute(self):
        """execute() must not depend on __init__ having run; a loaded joint lacks the guard."""
        joint = self._make_joint()
        self._set_refs(
            joint,
            (self._box1, ["Face1", "Face1"]),
            (self._box2, ["Face1", "Face1"]),
        )
        # A restored proxy has no _repairing_reference attribute at all.
        del joint.Proxy.__dict__["_repairing_reference"]
        self.assertFalse(hasattr(joint.Proxy, "_repairing_reference"))

        try:
            self._execute_state(joint)
        except AttributeError as exc:
            self.fail(f"execute() depends on a __init__-only attribute: {exc}")

    def test_repair_works_without_guard_attribute(self):
        """A marked reference on a restored joint must still be repaired."""
        joint = self._make_joint()
        self._self_refs_ok = True
        self._set_refs(
            joint,
            (self._box1, ["Face1", "Face1"]),
            (self._box2, ["Face1", "Face1"]),
        )
        # Store the marker while the guard is held, so the repair cannot happen during the
        # assignment's own recompute -- then drop the attribute, as unpickling would.
        self._arm_marked_refs(
            joint,
            (self._box1, ["Face1", "Face1"]),
            (self._box2, [_marked("Face1"), _marked("Face1")]),
        )
        self.assertIn(MARKER, joint.Reference2[1][0], "test setup did not persist the marker")
        del joint.Proxy.__dict__["_repairing_reference"]
        self.assertFalse(hasattr(joint.Proxy, "_repairing_reference"))

        joint.Proxy.execute(joint)
        self.assertEqual(joint.Reference2[1], ["Face1", "Face1"])


class TestGenuineBreakageStillReported(JointStaleMarkerBase):
    """Negative controls: the fix must not silence references that really are broken."""

    def test_genuinely_missing_element_still_raises(self):
        """A marker on an element that does not exist must still be an error."""
        joint = self._make_joint()
        self.assertEqual(self._face_count(self._box2), 6)
        self._set_refs(
            joint,
            (self._box1, ["Face1", "Face1"]),
            (self._box2, [_marked("Face99"), _marked("Face99")]),
        )

        with self.assertRaises(Exception):
            self._execute_state(joint)

    def test_unmarked_missing_element_raises(self):
        """Without a marker, a missing element must keep failing as before."""
        joint = self._make_joint()
        self._set_refs(
            joint,
            (self._box1, ["Face1", "Face1"]),
            (self._box2, ["Face99", "Face99"]),
        )

        with self.assertRaises(Exception):
            self._execute_state(joint)

    def test_unmarked_unresolvable_reference_does_not_raise(self):
        """Only marked references are adjudicated; a plain unresolved link is left alone.

        Observed in a real document: a fixed joint referenced 'Body.DatumPlane.' on a
        component that was still Touched, with no marker anywhere. The old execute() only
        inspected markers and never raised for it, so raising here would be a regression.
        """
        joint = self._make_joint()
        self._set_refs(
            joint,
            (self._box1, ["Face1", "Face1"]),
            (self._box2, ["Missing.DatumPlane.", "Missing.DatumPlane."]),
        )
        self.assertFalse(UtilsAssembly.isRefResolvable(joint.Reference2))

        try:
            self._execute_state(joint)
        except Exception as exc:  # noqa: BLE001
            self.fail(f"execute() raised for an unmarked unresolved reference: {exc}")

    def test_nested_marker_that_cannot_resolve_raises(self):
        """A marker on an intermediate object name must not be silently discarded."""
        joint = self._make_joint()
        self._set_refs(
            joint,
            (self._box1, ["Face1", "Face1"]),
            (self._box2, ["?Box2.?Face1", "Face1"]),
        )

        with self.assertRaises(Exception):
            self._execute_state(joint)


class TestIsRefValid(JointStaleMarkerBase):
    """isRefValid() stays cheap and structural, but must stop rejecting stale markers."""

    def test_isRefValid_accepts_stale_marker(self):
        """A marker is not evidence of a broken reference."""
        ref = (self._box2, [_marked("Face1"), _marked("Face1")])
        self.assertTrue(UtilsAssembly.isRefValid(ref, 1))

    def test_isRefValid_rejects_short_sublist(self):
        """Every requested entry must be present."""
        self.assertFalse(UtilsAssembly.isRefValid((self._box2, ["Face1"]), 2))

    def test_isRefValid_rejects_missing_object(self):
        self.assertFalse(UtilsAssembly.isRefValid((None, ["Face1", "Face1"]), 1))

    def test_isRefValid_rejects_none(self):
        self.assertFalse(UtilsAssembly.isRefValid(None, 1))

    def test_isRefValid_checks_all_entries_for_markers(self):
        """A marker in any requested entry is tolerated structurally, not just in entry 0."""
        ref = (self._box2, ["Face1", _marked("Face1")])
        self.assertTrue(UtilsAssembly.isRefValid(ref, 2))


class TestIsRefResolvable(JointStaleMarkerBase):
    """isRefResolvable() is the semantic counterpart used by execute()."""

    def test_isRefResolvable_distinguishes_cases(self):
        obj = self._box2
        self.assertTrue(UtilsAssembly.isRefResolvable((obj, ["Face1", "Face1"])))
        # Stale marker over a real element.
        self.assertTrue(UtilsAssembly.isRefResolvable((obj, [_marked("Face1"), _marked("Face1")])))
        # Element genuinely absent.
        self.assertFalse(UtilsAssembly.isRefResolvable((obj, ["Face99", "Face99"])))
        # Marker over an absent element.
        self.assertFalse(UtilsAssembly.isRefResolvable((obj, [_marked("Face99"), "Face1"])))
        # Unresolvable intermediate object name.
        self.assertFalse(
            UtilsAssembly.isRefResolvable((obj, [_marked("Nope") + ".Face1", "Face1"]))
        )

    def test_isRefResolvable_handles_whole_object(self):
        """A reference to a whole object (empty sub-name) resolves."""
        self.assertTrue(UtilsAssembly.isRefResolvable((self._box2, ["", ""])))

    def test_isRefResolvable_rejects_bad_shapes(self):
        self.assertFalse(UtilsAssembly.isRefResolvable(None))
        self.assertFalse(UtilsAssembly.isRefResolvable((None, ["Face1"])))
        self.assertFalse(UtilsAssembly.isRefResolvable((self._box2, None)))


class TestStripMissingMarkers(unittest.TestCase):
    """The helper the other two rely on."""

    def test_removes_all_markers(self):
        self.assertEqual(UtilsAssembly.stripMissingMarkers("?Face5"), "Face5")
        self.assertEqual(UtilsAssembly.stripMissingMarkers("?Body.?Face5"), "Body.Face5")

    def test_leaves_clean_names_alone(self):
        self.assertEqual(UtilsAssembly.stripMissingMarkers("Body.Pad.Face5"), "Body.Pad.Face5")

    def test_passes_through_empty(self):
        self.assertEqual(UtilsAssembly.stripMissingMarkers(""), "")
        self.assertIsNone(UtilsAssembly.stripMissingMarkers(None))


if __name__ == "__main__":
    unittest.main()
