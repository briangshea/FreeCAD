# SPDX-License-Identifier: LGPL-2.1-or-later
# SPDX-FileNotice: Part of the FreeCAD project.

from typing import Final

from Base.Metadata import export

from App.Part import Part

@export(
    Include="Mod/Assembly/App/AssemblyLink.h",
    Namespace="Assembly",
)
class AssemblyLink(Part):
    """
    This class handles document objects in Assembly

    Author: Ondsel (development@ondsel.com)
    License: LGPL-2.1-or-later
    """

    Joints: Final[list]
    """A list of all joints this assembly link has."""

    def setDeleting(self, deleting: bool, /) -> None:
        """Mark this link as being deleted.

        While set, updateContents() does nothing, so the link cannot recreate the
        children a delete is removing. This is what keeps
        GroupExtension::removeObjectsFromDocument() terminating.
        """

    def isDeleting(self) -> bool:
        """Return whether this link is currently being deleted."""
