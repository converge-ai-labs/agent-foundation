//! Monotonic time with and without suspended intervals.
use std::time::Duration;

#[derive(Clone, Copy, Default)]
pub(crate) struct Sample {
    pub awake: Duration,
    pub elapsed: Duration,
}

impl Sample {
    pub fn suspended_for(self, previous: Self) -> Duration {
        self.elapsed
            .saturating_sub(previous.elapsed)
            .saturating_sub(self.awake.saturating_sub(previous.awake))
    }

    pub fn suspended_since(self, previous: Self) -> bool {
        self.suspended_for(previous) > Duration::from_secs(20)
    }
}

#[cfg(windows)]
impl Sample {
    pub(crate) fn windows() -> Option<Self> {
        use windows_sys::Win32::System::WindowsProgramming::{
            QueryInterruptTime, QueryUnbiasedInterruptTime,
        };
        let (mut awake, mut elapsed) = (0, 0);
        // SAFETY: each output points to an initialized u64. Both clocks return 100 ns ticks.
        unsafe {
            if QueryUnbiasedInterruptTime(&mut awake) == 0 {
                return None;
            }
            QueryInterruptTime(&mut elapsed);
        }
        Some(Self {
            awake: Duration::from_nanos(awake * 100),
            elapsed: Duration::from_nanos(elapsed * 100),
        })
    }
}
