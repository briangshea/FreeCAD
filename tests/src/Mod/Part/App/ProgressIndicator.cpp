// SPDX-License-Identifier: LGPL-2.1-or-later

#include <gtest/gtest.h>

#include <atomic>
#include <chrono>
#include <cstddef>
#include <functional>
#include <thread>
#include <utility>

#include "src/App/InitApplication.h"
#include <App/Application.h>
#include <Base/Interpreter.h>
#include <Base/Sequencer.h>
#include <Message_ProgressScope.hxx>
#include <Mod/Part/App/ProgressIndicator.h>

namespace
{

void waitFor(const std::atomic<bool>& flag, std::chrono::milliseconds timeout)
{
    const auto deadline = std::chrono::steady_clock::now() + timeout;
    while (!flag.load(std::memory_order_acquire)
           && std::chrono::steady_clock::now() < deadline) {
        std::this_thread::sleep_for(std::chrono::milliseconds(1));
    }
}

/// Sequencer whose setProgress() blocks while SequencerP::mutex is held by
/// SequencerLauncher::setProgress(), mirroring the GUI ProgressBar re-entrancy
/// window. It also exposes the otherwise protected cancellation API.
class ProbeSequencer: public Base::SequencerBase
{
public:
    using Base::SequencerBase::rejectCancel;
    using Base::SequencerBase::tryToCancel;
    using Base::SequencerBase::wasCanceled;

    /// Invoked with SequencerP::mutex held; the callback may block to keep it held.
    std::function<void()> onProgress;

    bool progressReached {false};

protected:
    void setProgress(std::size_t /*value*/) override
    {
        progressReached = true;
        if (onProgress) {
            auto action = std::move(onProgress);
            onProgress = nullptr;
            action();
        }
    }
};

}  // namespace

class ProgressIndicatorDeadlockTest: public ::testing::Test
{
protected:
    static void SetUpTestSuite()
    {
        tests::initApplication();
        Base::Interpreter().runString("import Part");
    }
};

/// Reproduces the deadlock cycle: one thread holds SequencerP::mutex (via
/// SequencerLauncher::setProgress) while another calls ProgressIndicator::UserBreak().
/// Before the fix UserBreak() takes the same mutex and cannot return until the
/// holder releases it; afterwards it reads the cancel flag without locking and
/// returns promptly.
///
/// All three participants are joined before the fixtures are destroyed so the test
/// reports a clean pass/fail instead of crashing on torn-down state.
TEST_F(ProgressIndicatorDeadlockTest, userBreakDoesNotBlockWhileSequencerHeld)
{
    Part::ProgressIndicator indicator;

    ProbeSequencer probe;

    std::atomic<bool> lockHeld {false};
    std::atomic<bool> releaseNow {false};
    std::atomic<bool> userBreakReturned {false};

    probe.onProgress = [&] {
        lockHeld.store(true, std::memory_order_release);
        // Hold SequencerP::mutex until the test has finished observing UserBreak().
        while (!releaseNow.load(std::memory_order_acquire)) {
            std::this_thread::sleep_for(std::chrono::milliseconds(1));
        }
    };

    Base::SequencerLauncher launcher("progress-indicator-probe", 1);

    // Thread that acquires the sequencer mutex and parks in setProgress().
    std::thread holder([&] {
        launcher.setProgress(0);
    });
    waitFor(lockHeld, std::chrono::seconds(5));
    ASSERT_TRUE(lockHeld.load()) << "could not acquire the sequencer mutex for the probe";

    // Thread calling the progress callback the way an OCCT worker does.
    std::thread breaker([&] {
        indicator.UserBreak();
        userBreakReturned.store(true, std::memory_order_release);
    });

    // Give UserBreak() ample time to return while the mutex is provably held.
    waitFor(userBreakReturned, std::chrono::milliseconds(1500));
    const bool returnedWhileHeld = userBreakReturned.load(std::memory_order_acquire);

    // Release everything and join before any fixture goes out of scope.
    releaseNow.store(true, std::memory_order_release);
    holder.join();
    breaker.join();

    EXPECT_TRUE(returnedWhileHeld)
        << "ProgressIndicator::UserBreak() blocked on the sequencer mutex held by the caller";
}

/// Show() is called by OCCT workers whenever the progress position changes, so it
/// must not take SequencerP::mutex: the GUI thread holds that mutex while waiting in
/// OSD_ThreadPool::Launcher::wait(), which is the same cycle UserBreak() had.
TEST_F(ProgressIndicatorDeadlockTest, showDoesNotBlockWhileSequencerHeld)
{
    Part::ProgressIndicator indicator;

    ProbeSequencer probe;

    std::atomic<bool> lockHeld {false};
    std::atomic<bool> releaseNow {false};
    std::atomic<bool> showReturned {false};

    probe.onProgress = [&] {
        lockHeld.store(true, std::memory_order_release);
        while (!releaseNow.load(std::memory_order_acquire)) {
            std::this_thread::sleep_for(std::chrono::milliseconds(1));
        }
    };

    Base::SequencerLauncher launcher("progress-indicator-show-probe", 1);

    std::thread holder([&] {
        launcher.setProgress(0);
    });
    waitFor(lockHeld, std::chrono::seconds(5));
    ASSERT_TRUE(lockHeld.load()) << "could not acquire the sequencer mutex for the probe";

    std::thread shower([&] {
        // Show() always calls setText() first, so an empty scope still reaches the
        // sequencer mutex this test is about.
        Message_ProgressScope scope(Message_ProgressRange(), "", 10.0);
        indicator.Show(scope, Standard_True);
        showReturned.store(true, std::memory_order_release);
    });

    waitFor(showReturned, std::chrono::milliseconds(1500));
    const bool returnedWhileHeld = showReturned.load(std::memory_order_acquire);

    releaseNow.store(true, std::memory_order_release);
    holder.join();
    shower.join();

    EXPECT_TRUE(returnedWhileHeld)
        << "ProgressIndicator::Show() blocked on the sequencer mutex held by the caller";
}

/// The cancellation flag must round trip through tryToCancel()/rejectCancel().
TEST_F(ProgressIndicatorDeadlockTest, cancelFlagRoundTrips)
{
    ProbeSequencer probe;

    EXPECT_FALSE(probe.wasCanceled());

    probe.tryToCancel();
    EXPECT_TRUE(probe.wasCanceled());

    probe.rejectCancel();
    EXPECT_FALSE(probe.wasCanceled());
}
