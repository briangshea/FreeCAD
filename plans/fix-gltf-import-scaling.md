# Fix glTF/glb import failure: "Moving with scaling transformation is forbidden"

## Issue

Importing a glTF/glb file (e.g. `model.glb`) failed with:

```
<class 'Base.FreeCADError'>: Moving with scaling transformation is forbidden
```

## Cause

glTF stores node transformation matrices in single precision (`float32`). OCCT's
`RWGltf_CafReader` promotes that matrix to a double-precision `gp_Trsf`, making the
rotation part no longer exactly orthonormal, so its `ScaleFactor()` becomes
`1.0000000017871102` (determinant still 1). The import code later applies that location
via `TopoDS_Shape::Move()`/`Moved()`, which OCCT rejects for any scale factor differing
from 1.0 by more than `1e-14`.

## Fix

In [`ReaderGltf::processDocument()`](src/Mod/Import/App/ReaderGltf.cpp:104), snap a
near-unit scale factor back to exactly 1.0 (preserving rotation and translation) on both
the `XCAFDoc_Location` attribute and the shape location, using a new file-local
`snapScaleToUnity()` helper. Genuine scales (>1e-6 from 1.0) are left untouched.

## Files changed

- `src/Mod/Import/App/ReaderGltf.cpp` — the fix.
- `src/Mod/Import/importtests/TestImportGltf.py` — new regression test.
- `src/Mod/Import/importtests/fixtures/gltf_float32_rotation.glb` — new fixture.
- `src/Mod/Import/importtests/fixtures/README.md` — fixture documentation.
- `src/Mod/Import/TestImport.py` — import the new test class.
- `src/Mod/Import/CMakeLists.txt` — register test + fixture.
