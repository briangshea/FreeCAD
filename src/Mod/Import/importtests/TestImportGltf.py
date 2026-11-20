# SPDX-License-Identifier: LGPL-2.1-or-later
# SPDX-FileCopyrightText: 2026 Furgo
# SPDX-FileNotice: Part of the FreeCAD project.

################################################################################
#                                                                              #
#   FreeCAD is free software: you can redistribute it and/or modify            #
#   it under the terms of the GNU Lesser General Public License as             #
#   published by the Free Software Foundation, either version 2.1              #
#   of the License, or (at your option) any later version.                     #
#                                                                              #
#   FreeCAD is distributed in the hope that it will be useful,                 #
#   but WITHOUT ANY WARRANTY; without even the implied warranty                #
#   of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.                    #
#   See the GNU Lesser General Public License for more details.                #
#                                                                              #
#   You should have received a copy of the GNU Lesser General Public           #
#   License along with FreeCAD. If not, see https://www.gnu.org/licenses       #
#                                                                              #
################################################################################

"""glTF / glb import tests."""

import Import
from importtests.TestImportBase import TestImportBase
from importtests.fixtures import fixture_path


class TestImportGltf(TestImportBase):
    """Tests for the glTF (glb) importer."""

    def test_import_float32_rotation_node(self):
        """
        Import a glb whose node transform is a rotation stored with single-precision
        (float32) values.

        When OCCT promotes that matrix to double precision, its scale factor is a hair
        above 1.0 (e.g. 1.0000000017), which used to make TopoDS_Shape::Move() throw
        "Moving with scaling transformation is forbidden". Regression test for that bug.
        """
        Import.insert(
            name=fixture_path("gltf_float32_rotation.glb"), docName=self.document.Name
        )

        features = list(
            filter(lambda x: x.isDerivedFrom("Part::Feature"), self.document.Objects)
        )
        self.assertEqual(len(features), 1)
        feature = features[0]

        # The node rotation must survive as a placement (no scaling), and the import
        # must complete without raising.
        self.assertIsNotNone(feature.Shape)
        self.assertTrue(feature.Shape.isValid())
