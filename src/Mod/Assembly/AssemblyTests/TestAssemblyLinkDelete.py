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
#   GNU Lesser General Public License for more details.                        #
#                                                                              #
#   You should have received a copy of the GNU Lesser General Public           #
#   License along with FreeCAD. If not, see https://www.gnu.org/licenses       #
#                                                                              #
################################################################################

"""
Regression test: deleting a linked sub-assembly must terminate.

The generated children of an AssemblyLink are derived data: synchronizeComponents()
recreates any component of the linked assembly that is missing from the link's Group.
GroupExtension::removeObjectsFromDocument() loops until the group is empty, so if the
link keeps regenerating what the delete just removed, the loop never ends.

The fix is a "deleting" flag on AssemblyLink that makes updateContents() a no-op while
the link is being torn down.
"""

import os
import tempfile
import unittest

import FreeCAD as App

import UtilsAssembly  # noqa: F401  (ensures the Assembly module is loaded)


def _msg(text, end="\n"):
    """Write messages to the console including the line ending."""
    App.Console.PrintMessage(text + end)


class TestAssemblyLinkDelete(unittest.TestCase):
    """A link's generated children must stay removed once the delete has run."""

    def setUp(self):
        self._documents = []
        self._tmpdir = tempfile.mkdtemp(prefix="fc_asm_link_delete_")

    def tearDown(self):
        for name in reversed(self._documents):
            if App.getDocument(name) is not None:
                App.closeDocument(name)
        for entry in os.listdir(self._tmpdir):
            try:
                os.unlink(os.path.join(self._tmpdir, entry))
            except OSError:
                pass
        try:
            os.rmdir(self._tmpdir)
        except OSError:
            pass

    def _track(self, doc):
        self._documents.append(doc.Name)
        return doc

    def _make_linked_pair(self, rigid):
        """Return (top, link, sub, source_assembly) with the link populated.

        Both documents are saved into a temporary directory: a cross-document
        AssemblyLink refuses to resolve until the linked document has a file name.
        """
        # Source assembly with two components, so regeneration is observable.
        sub = self._track(App.newDocument("DeleteTestSub"))
        sub_assembly = sub.addObject("Assembly::AssemblyObject", "Assembly")
        for index in range(2):
            box = sub.addObject("Part::Box", "Box" + ("" if index == 0 else str(index)))
            box.Length = 10
            sub_assembly.addObject(box)
        sub.recompute()
        sub.saveAs(os.path.join(self._tmpdir, "sub.FCStd"))

        # Parent assembly holding a link to the source assembly.
        top = self._track(App.newDocument("DeleteTestTop"))
        top_assembly = top.addObject("Assembly::AssemblyObject", "Assembly")
        link = top.addObject("Assembly::AssemblyLink", "SubLink")
        top_assembly.addObject(link)
        top.saveAs(os.path.join(self._tmpdir, "top.FCStd"))
        link.LinkedObject = sub_assembly
        link.Rigid = rigid
        top.recompute()
        App.setActiveDocument(top.Name)
        return top, link, sub, sub_assembly

    def _check(self, rigid):
        label = "rigid" if rigid else "flexible"
        _msg("  Link deletion, %s sub-assembly" % label)

        top, link, sub, sub_assembly = self._make_linked_pair(rigid)

        self.assertGreater(
            len(link.Group),
            0,
            "link generated no children, so this fixture does not exercise the bug",
        )
        generated = {obj.Name for obj in link.Group if obj is not None}
        source_names = {obj.Name for obj in sub_assembly.Group if obj is not None}
        _msg("    generated children: %s" % sorted(generated))

        # This is the call that loops forever without the fix.
        link.setDeleting(True)
        link.removeObjectsFromDocument()

        self.assertEqual(len(link.Group), 0, "link.Group still holds children after delete")
        for name in generated:
            self.assertIsNone(top.getObject(name), "generated child '%s' survived" % name)

        # A later recompute must not bring the children back.
        top.recompute()
        self.assertEqual(
            len(link.Group),
            0,
            "children were regenerated by a recompute after the delete",
        )

        # The linked source assembly must be untouched.
        for name in source_names:
            self.assertIsNotNone(
                sub.getObject(name),
                "source object '%s' was deleted from the linked document" % name,
            )

    def test_delete_rigid_subassembly_terminates(self):
        """Deleting a rigid sub-assembly link terminates and removes its children."""
        self._check(rigid=True)

    def test_delete_flexible_subassembly_terminates(self):
        """Deleting a flexible sub-assembly link terminates and removes its children."""
        self._check(rigid=False)


if __name__ == "__main__":
    unittest.main()
