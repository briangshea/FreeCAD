# Fix: Parallel boolean progress-indicator deadlock

## Summary

FreeCAD hangs (self-deadlock) when a parallel OCCT boolean operation runs with a
`Part::ProgressIndicator` whose `UserBreak()` callback locks the process-global
`Base::SequencerP::mutex`. The GUI/main thread owns that mutex while parked in
`OSD_ThreadPool::Launcher::wait()`, and the OCCT worker threads park in
`Part::ProgressIndicator::UserBreak()` → `SequencerBase::wasCanceled()` trying to
acquire the same mutex. This is a circular wait: the thread that can release the
lock is waiting on the threads that need it.

Trigger observed: PartDesign subtractive-feature preview ("removed volume"
`Common` boolean) fired synchronously on the GUI thread from
`PartGui::QtPreviewUpdateScheduler::flush()`.

### Proven evidence

- Main thread (LWP 3356608) stack:
  `QtPreviewUpdateScheduler::flush` → `PreviewExtension::updatePreview` →
  `PartDesign::Feature::recomputePreview` → `FeatureAddSub::updatePreviewShape` →
  `TopoShape::makeElementBoolean` → `FCBRepAlgoAPI_BooleanOperation::Build` →
  `BRepAlgoAPI_BooleanOperation::Build` → `IntersectShapes` →
  `BOPAlgo_PaveFiller::Perform*` → `OSD_ThreadPool::Launcher::wait`.
- Worker threads (LWP 3359441, etc.):
  `Part::ProgressIndicator::UserBreak` → `SequencerLauncher::wasCanceled` →
  `SequencerBase::wasCanceled` → `pthread_mutex_lock(SequencerP::mutex)`.
- Raw lock read: `owner_lwp_tid = 3356608` (main), `__count = 1`.
- 3 workers blocked on the sequencer mutex in `UserBreak`; 31 idle in the
  OCCT/TBB pool; 0 CPU ticks over 2s across all 70 threads.

## Root cause

[`TopoShapeExpansion.cpp:6247`](src/Mod/Part/App/TopoShapeExpansion.cpp:6247) runs
the boolean in parallel and gives it a `Part::ProgressIndicator`:

```cpp
mk->SetRunParallel(Standard_True);
OSD_Parallel::SetUseOcctThreads(Standard_True);
...
mk->Build(std::make_unique<Part::ProgressIndicator>()->Start());
```

`Part::ProgressIndicator::UserBreak()` ([`ProgressIndicator.cpp:69`](src/Mod/Part/App/ProgressIndicator.cpp:69))
calls `SequencerLauncher::wasCanceled()` → `SequencerBase::wasCanceled()`
([`Sequencer.cpp:185`](src/Base/Sequencer.cpp:185)), which takes
`SequencerP::mutex` (a `std::recursive_mutex`, process-global). The
`Message_ProgressIndicator` callbacks (`UserBreak`, and `Show` via the launcher)
are invoked by OCCT **from worker threads** during `Build()`. If the calling
thread concurrently holds `SequencerP::mutex` (here: the GUI thread, held across
the synchronous preview build), the workers block, and the caller waits for the
workers → deadlock.

## Fix options

1. **Make `Part::ProgressIndicator` lock-free on `UserBreak()`.** Read the cancel
   flag without taking `SequencerP::mutex`. This removes the worker→sequencer
   edge entirely and is the smallest correct change.
2. **Disable parallel execution for preview booleans.** Add a flag to
   `makeElementBoolean` (or the preview call site) to skip `SetRunParallel(true)`
   / `SetUseOcctThreads(true)`. Simpler but only avoids the preview path; other
   parallel booleans remain vulnerable to the same race.
3. **Run the preview boolean off the GUI thread.** Larger architectural change,
   out of scope for a targeted fix.

**Chosen approach: Option 1** (lock-free `UserBreak`), because it removes the
fundamental cross-thread lock inversion rather than papering over one call site,
and it has a deterministic unit test. **Option 2 is retained as the backup plan**:
if Option 1 proves insufficient (e.g. `Show()`/`setText`/`setProgress` are also
invoked from worker threads and still deadlock, or the atomic migration has
unexpected fallout), disable `SetRunParallel`/`SetUseOcctThreads` for the preview
boolean at [`TopoShapeExpansion.cpp:6247`](src/Mod/Part/App/TopoShapeExpansion.cpp:6247).

## Detailed design (Option 1)

`SequencerBase` already stores `_bCanceled` as a plain `bool`, but every access
goes through `SequencerP::mutex`. The fix makes the cancel flag atomic and adds a
lock-free read path used by `ProgressIndicator::UserBreak()`.

1. In [`src/Base/Sequencer.h`](src/Base/Sequencer.h):
   - Change `bool _bCanceled` to `std::atomic<bool> _bCanceled {false};`
     (include `<atomic>`).
   - Add a public `bool wasCanceled() const noexcept` overload that reads the
     atomic without the mutex (or make the existing `wasCanceled()` atomic and
     document the new threading contract).
2. In [`src/Base/Sequencer.cpp`](src/Base/Sequencer.cpp):
   - `resetData()` and `tryToCancel()`/`rejectCancel()` update the atomic via
     `store(..., std::memory_order_relaxed)` (or `seq_cst` if we want strict
     ordering); the flag is a boolean indicator, so `relaxed` is sufficient and
     avoids overhead on the hot worker path.
   - `wasCanceled()` reads with `load(std::memory_order_relaxed)` and no lock.
3. In [`src/Mod/Part/App/ProgressIndicator.cpp`](src/Mod/Part/App/ProgressIndicator.cpp):
   - `UserBreak()` keeps calling `progress->wasCanceled()`, now lock-free.
   - `Show()` also routes through the launcher; audit whether `setText`/
     `setProgress` are called from worker threads and, if so, make those paths
     safe too (see Open questions). Minimal fix is `UserBreak` only, because
     `Show()` is what the backtrace did not show blocking on; confirm during
     implementation.

The key invariant: **no `Message_ProgressIndicator` callback may take a mutex
that the caller already holds while blocking on the OCCT thread pool.**

## Tests

### 1. Unit test: `UserBreak` is lock-free (no mutex acquisition)

File: [`tests/src/Mod/Part/App/ProgressIndicator.cpp`](tests/src/Mod/Part/App/ProgressIndicator.cpp) (new).

- Construct `Part::ProgressIndicator`.
- From a worker thread, hold `Base::SequencerP::mutex` (via a
  `SequencerLauncher` created on the main thread that is still in scope) and,
  from another thread, call `UserBreak()`. Assert it returns promptly (bounded
  time) rather than blocking.
- Concretely: create `Base::SequencerLauncher launcher("x", 1)` on the main
  thread (this makes the main thread the top launcher owner), then spawn a
  thread that calls `indicator.UserBreak()` while the main thread also holds a
  `std::lock_guard` on the sequencer mutex through a re-entrant operation. With
  the fix, `UserBreak()` must not deadlock.

Note: `SequencerP::mutex` is file-internal to `Sequencer.cpp`. To test
lock-freedom without reaching into internals, the test can assert behaviour
indirectly: run `UserBreak()` from N threads concurrently while a long operation
owns the launcher, under a timeout, and assert completion. If a direct
white-box hook is desired, expose a `wasCanceledUnsafe()` test seam — but prefer
the behavioural test to avoid adding production-only API.

### 2. Regression test: parallel boolean does not deadlock under a held sequencer

File: [`tests/src/Mod/Part/App/TopoShapeExpansion.cpp`](tests/src/Mod/Part/App/TopoShapeExpansion.cpp) (extend).

- New test `makeElementBooleanParallelDoesNotDeadlockUnderSequencer`:
  - Create two overlapping `TopoShape` solids.
  - Hold a `Base::SequencerLauncher` (top launcher) on the calling thread to
    simulate the GUI holding the sequencer.
  - Call `makeElementBoolean(Common, {a, b}, "Preview")` (which sets parallel
    mode) and assert it completes (returns a valid result) without hanging.
  - Guard with a test-level timeout via a watchdog thread + `std::atomic<bool>`
    or rely on gtest's own hang detection; assert the result is non-empty.

This reproduces the exact producer (main thread owns the launcher) → consumer
(OCCT workers call `UserBreak`) cycle. Without the fix it deadlocks; with it, it
completes. The test must be run under a timeout so a regression fails loudly
rather than hanging CI.

### 3. Confirm `tryToCancel`/`rejectCancel` still round-trip

File: [`tests/src/Base/Sequencer.cpp`](tests/src/Base/Sequencer.cpp) (new, if not
already covered).

- `SequencerBase::tryToCancel()` then `wasCanceled() == true`;
  `rejectCancel()` then `wasCanceled() == false`, exercising the new atomic path.

## File inventory

### Modified
- [`src/Base/Sequencer.h`](src/Base/Sequencer.h) — atomic `_bCanceled`, lock-free `wasCanceled()`.
- [`src/Base/Sequencer.cpp`](src/Base/Sequencer.cpp) — atomic store/load in `resetData`, `tryToCancel`, `rejectCancel`, `wasCanceled`.
- [`src/Mod/Part/App/ProgressIndicator.cpp`](src/Mod/Part/App/ProgressIndicator.cpp) — `UserBreak()` uses the lock-free path (and audit `Show()`).

### Added
- [`tests/src/Mod/Part/App/ProgressIndicator.cpp`](tests/src/Mod/Part/App/ProgressIndicator.cpp) — lock-free `UserBreak` test.
- [`tests/src/Base/Sequencer.cpp`](tests/src/Base/Sequencer.cpp) — cancel flag round-trip test (if not already present).

### Possibly modified (build wiring)
- [`tests/src/Mod/Part/App/CMakeLists.txt`](tests/src/Mod/Part/App/CMakeLists.txt) — add `ProgressIndicator.cpp`.
- [`tests/src/Base/CMakeLists.txt`](tests/src/Base/CMakeLists.txt) — add `Sequencer.cpp` if new.

### Dependencies
`Sequencer.h`/`.cpp` (Base) → `ProgressIndicator.cpp` (Part App) → boolean call
sites. Tests depend on the Part App and Base test targets.

## Open questions to resolve during implementation

1. Is `Part::ProgressIndicator::Show()` also invoked from worker threads? If so,
   `setText`/`setProgress` (both lock the sequencer mutex) have the same latent
   bug and need the same treatment (e.g., defer or make lock-free). The captured
   backtrace only shows `UserBreak`, so confirm by instrumenting.
2. Memory ordering: `relaxed` vs `acquire/release` for `_bCanceled`. A boolean
   cancellation flag is typically fine with `relaxed`; document the choice.
3. Whether to also pursue Option 2 (disable parallel for preview booleans) to
   reduce GUI-thread latency. Defer; not required for the deadlock fix.

## Validation plan

- Build the `Part_tests_run` and `Base_tests_run` targets.
- Run the new/updated tests. The regression test must pass with the fix and
  (demonstrably) deadlock/timeout without it.
- Manual: reproduce the original preview action in the GUI (the
  `BeltWheelToothed` subtractive preview) and confirm it no longer hangs.

## Diagram

```mermaid
flowchart TD
    A[GUI thread] --> B[owns SequencerP mutex]
    B --> C[makeElementBoolean parallel]
    C --> D[OSD_ThreadPool Launcher wait]
    D --> E[waits for OCCT workers]
    F[OCCT worker] --> G[ProgressIndicator UserBreak]
    G --> H[SequencerBase wasCanceled]
    H --> I[lock SequencerP mutex]
    I --> J[blocked: owned by GUI thread]
    E -.->|cycle| F
    K[Fix: atomic wasCanceled] --> L[removes I lock]
    L --> M[no cross-thread cycle]
```
