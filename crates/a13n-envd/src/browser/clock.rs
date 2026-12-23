//! Retention measures awake grace and elapsed time independently of wall-clock changes.
use std::time::Duration;

use super::Reason;

pub(super) type Clock = dyn Fn() -> Result<Sample, Reason> + Send + Sync;

#[derive(Clone, Copy, Default)]
pub(super) struct Sample {
    pub awake: Duration,
    pub elapsed: Duration,
}

impl Sample {
    pub fn suspended_since(self, previous: Self) -> bool {
        self.elapsed.saturating_sub(previous.elapsed)
            > self.awake.saturating_sub(previous.awake) + Duration::from_secs(20)
    }
}

#[derive(Clone, Copy)]
pub(super) struct Hold {
    pub detached: Duration,
    pub last_remote: Duration,
}

impl Hold {
    pub fn expired(self, now: Sample) -> bool {
        now.awake >= self.detached + Duration::from_secs(300)
            || now.elapsed >= self.last_remote + Duration::from_secs(12 * 3600)
    }
}

#[cfg(any(target_os = "linux", target_os = "macos"))]
fn read_clock(id: libc::clockid_t) -> Result<Duration, Reason> {
    let mut ts = libc::timespec {
        tv_sec: 0,
        tv_nsec: 0,
    };
    // SAFETY: ts is writable and lives through this synchronous call.
    if unsafe { libc::clock_gettime(id, &mut ts) } != 0 {
        return Err(Reason::LocalClosed);
    }
    Ok(Duration::new(ts.tv_sec as u64, ts.tv_nsec as u32))
}

#[cfg(target_os = "linux")]
pub(super) fn now() -> Result<Sample, Reason> {
    Ok(Sample {
        awake: read_clock(libc::CLOCK_MONOTONIC)?,
        elapsed: read_clock(libc::CLOCK_BOOTTIME)?,
    })
}

#[cfg(target_os = "macos")]
pub(super) fn now() -> Result<Sample, Reason> {
    // Darwin exposes mach_continuous_time in nanoseconds as CLOCK_MONOTONIC_RAW.
    Ok(Sample {
        awake: read_clock(libc::CLOCK_UPTIME_RAW)?,
        elapsed: read_clock(libc::CLOCK_MONOTONIC_RAW)?,
    })
}

#[cfg(windows)]
pub(super) fn now() -> Result<Sample, Reason> {
    use windows_sys::Win32::System::WindowsProgramming::{
        QueryInterruptTime, QueryUnbiasedInterruptTime,
    };
    let (mut awake, mut elapsed) = (0, 0);
    // SAFETY: each output points to an initialized u64. Both clocks return 100 ns ticks.
    unsafe {
        if QueryUnbiasedInterruptTime(&mut awake) == 0 {
            return Err(Reason::LocalClosed);
        }
        QueryInterruptTime(&mut elapsed);
    }
    Ok(Sample {
        awake: Duration::from_nanos(awake * 100),
        elapsed: Duration::from_nanos(elapsed * 100),
    })
}

#[cfg(not(any(target_os = "linux", target_os = "macos", windows)))]
pub(super) fn now() -> Result<Sample, Reason> {
    Err(Reason::LocalClosed)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn awake_and_sleep_inclusive_deadlines_are_independent() {
        let hold = Hold {
            detached: Duration::from_secs(10),
            last_remote: Duration::from_secs(5),
        };
        let sample = |awake, elapsed| Sample {
            awake: Duration::from_secs(awake),
            elapsed: Duration::from_secs(elapsed),
        };
        assert!(!hold.expired(sample(309, 43204)));
        assert!(hold.expired(sample(310, 310)));
        assert!(hold.expired(sample(11, 43205)));
        assert!(!sample(120, 140).suspended_since(sample(10, 10)));
        assert!(sample(120, 141).suspended_since(sample(10, 10)));
    }
}
