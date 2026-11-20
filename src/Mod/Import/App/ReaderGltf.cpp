// SPDX-License-Identifier: LGPL-2.1-or-later

/***************************************************************************
 *   Copyright (c) 2023 Werner Mayer <wmayer[at]users.sourceforge.net>     *
 *                                                                         *
 *   This file is part of FreeCAD.                                         *
 *                                                                         *
 *   FreeCAD is free software: you can redistribute it and/or modify it    *
 *   under the terms of the GNU Lesser General Public License as           *
 *   published by the Free Software Foundation, either version 2.1 of the  *
 *   License, or (at your option) any later version.                       *
 *                                                                         *
 *   FreeCAD is distributed in the hope that it will be useful, but        *
 *   WITHOUT ANY WARRANTY; without even the implied warranty of            *
 *   MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the GNU      *
 *   Lesser General Public License for more details.                       *
 *                                                                         *
 *   You should have received a copy of the GNU Lesser General Public      *
 *   License along with FreeCAD. If not, see                               *
 *   <https://www.gnu.org/licenses/>.                                      *
 *                                                                         *
 **************************************************************************/


#include <boost/core/ignore_unused.hpp>
#include <Standard_Version.hxx>
#include <BRep_Builder.hxx>
#include <Message_ProgressRange.hxx>
#include <Quantity_ColorRGBA.hxx>
#include <RWGltf_CafReader.hxx>
#include <TDF_Label.hxx>
#include <TDF_TagSource.hxx>
#include <XCAFDoc_DocumentTool.hxx>
#include <XCAFDoc_ColorTool.hxx>
#include <XCAFDoc_Location.hxx>
#include <XCAFDoc_ShapeTool.hxx>
#include <XCAFDoc_VisMaterial.hxx>
#include <XCAFDoc_VisMaterialTool.hxx>

#include "ReaderGltf.h"
#include "Tools.h"
#include <Base/Exception.h>
#include <Mod/Part/App/TopoShape.h>
#include <Mod/Part/App/Tools.h>

using namespace Import;

namespace
{
// The glTF node transformation matrix is stored with single-precision (float32)
// values. When OCCT promotes that matrix to a double-precision gp_Trsf, the
// rotation part is no longer exactly orthonormal, so its ScaleFactor() can be a
// hair above (or below) 1.0 (e.g. 1.0000000017). OCCT's TopoDS_Shape::Move()
// rejects any location whose scale factor differs from 1.0 by more than
// TopLoc_Location::ScalePrec() (1e-14), which makes glTF import fail with
// "Moving with scaling transformation is forbidden".
//
// A genuine scale (e.g. the 1000x mm/meters unit conversion) is far larger than
// this float32 rounding noise, so it is safe to snap a near-unit scale factor to
// exactly 1.0 while preserving the rotation and translation.
TopLoc_Location snapScaleToUnity(const TopLoc_Location& loc)
{
    if (loc.IsIdentity()) {
        return loc;
    }

    gp_Trsf trsf = loc.Transformation();
    const double scale = trsf.ScaleFactor();
    if (std::abs(std::abs(scale) - 1.0) > 1e-6) {
        // A real, non-unit scale should not be silently dropped.
        return loc;
    }

    trsf.SetScaleFactor(1.0);
    return TopLoc_Location(trsf);
}
}  // namespace

// NOLINTNEXTLINE
ReaderGltf::ReaderGltf(const Base::FileInfo& file)
    : file {file}
{}

// NOLINTNEXTLINE
void ReaderGltf::read(Handle(TDocStd_Document) hDoc, const Message_ProgressRange& theProgress)
{
    const double unit = 0.001;  // mm
    RWGltf_CafReader aReader;
    aReader.SetSystemLengthUnit(unit);
    aReader.SetSystemCoordinateSystem(RWMesh_CoordinateSystem_Zup);
    aReader.SetDocument(hDoc);
    aReader.SetParallel(true);

    TCollection_AsciiString filename(file.filePath().c_str());
    Standard_Boolean ret = aReader.Perform(filename, theProgress);
    if (!ret) {
        throw Base::FileException("Cannot read from file: ", file);
    }

    processDocument(hDoc);
}

// NOLINTNEXTLINE
void ReaderGltf::processDocument(Handle(TDocStd_Document) hDoc)
{
    Handle(XCAFDoc_ShapeTool) aShapeTool = XCAFDoc_DocumentTool::ShapeTool(hDoc->Main());

    TDF_LabelSequence shapeLabels;
    aShapeTool->GetShapes(shapeLabels);
    for (Standard_Integer i = 1; i <= shapeLabels.Length(); i++) {
        auto topLevelshape = shapeLabels.Value(i);
        TopoDS_Shape shape = aShapeTool->GetShape(topLevelshape);

        // Snap a near-unit scale factor (float32 rotation rounding noise) back to
        // exactly 1.0 so the location does not trip TopoDS_Shape::Move() later in
        // the import code. See snapScaleToUnity().
        Handle(XCAFDoc_Location) hLoc;
        if (topLevelshape.FindAttribute(XCAFDoc_Location::GetID(), hLoc)) {
            hLoc->Set(snapScaleToUnity(hLoc->Get()));
        }
        shape.Location(snapScaleToUnity(shape.Location()));

        if (!shape.IsNull()) {
            TDF_LabelSequence subShapeLabels;
            if (XCAFDoc_ShapeTool::GetSubShapes(topLevelshape, subShapeLabels)) {
                TopoDS_Shape compound = processSubShapes(hDoc, subShapeLabels);
                aShapeTool->SetShape(topLevelshape, compound);
            }
            else {
                aShapeTool->SetShape(topLevelshape, fixShape(shape));
            }
        }
    }
}

// NOLINTNEXTLINE
TopoDS_Shape ReaderGltf::processSubShapes(
    Handle(TDocStd_Document) hDoc,
    const TDF_LabelSequence& subShapeLabels
)
{
    TopoDS_Compound compound;
    Handle(XCAFDoc_ShapeTool) aShapeTool = XCAFDoc_DocumentTool::ShapeTool(hDoc->Main());
    Handle(XCAFDoc_ColorTool) aColorTool = XCAFDoc_DocumentTool::ColorTool(hDoc->Main());
    Handle(XCAFDoc_VisMaterialTool) aVisTool = XCAFDoc_DocumentTool::VisMaterialTool(hDoc->Main());

    BRep_Builder builder;
    builder.MakeCompound(compound);
    for (Standard_Integer i = 1; i <= subShapeLabels.Length(); i++) {
        auto faceLabel = subShapeLabels.Value(i);

        // OCCT handles colors of a glTF with material labels but the ImportOCAF(2) class
        // expects color labels. Thus, the material labels are converted into color labels.
        Handle(XCAFDoc_VisMaterial) aVisMat = aVisTool->GetShapeMaterial(faceLabel);

        Quantity_ColorRGBA rgba;
        bool hasVisMat {false};
        if (!aVisMat.IsNull()) {
            rgba = aVisMat->BaseColor();
            hasVisMat = true;
        }

        TopoDS_Shape face = aShapeTool->GetShape(faceLabel);
        TopoDS_Shape fixed = fixShape(face);
        builder.Add(compound, fixed);
        aShapeTool->SetShape(faceLabel, fixed);

        if (hasVisMat) {
            aColorTool->SetColor(faceLabel, rgba, XCAFDoc_ColorSurf);
        }
    }

    return {std::move(compound)};
}

bool ReaderGltf::cleanup() const
{
    return clean;
}

void ReaderGltf::setCleanup(bool value)
{
    clean = value;
}

TopoDS_Shape ReaderGltf::fixShape(TopoDS_Shape shape)  // NOLINT
{
    // The glTF reader creates a compound of faces that only contains the triangulation
    // but not the underlying surfaces. This leads to faces without boundaries.
    // The triangulation is used to create a valid shape.
    const double tolerance = 0.5;
    std::vector<Base::Vector3d> points;
    std::vector<Data::ComplexGeoData::Facet> facets;
    Part::TopoShape sh(shape);
    sh.getFaces(points, facets, tolerance);
    sh.setFaces(points, facets, tolerance);

    if (cleanup()) {
        sh.sewShape();
        try {
            return sh.removeSplitter();
        }
        catch (const Standard_Failure& e) {
            return sh.getShape();
        }
    }

    return sh.getShape();
}
