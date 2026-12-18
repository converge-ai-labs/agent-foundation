//! Private commands on the bootstrap socket; never accepted by public EIP carriers.
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::time::{Duration, Instant, SystemTime};

#[derive(Deserialize, Serialize)]
pub(super) struct Budget {
    remaining: Duration,
    sampled_at: SystemTime,
}

impl Budget {
    pub(super) fn until(deadline: Instant) -> Self {
        Self {
            sampled_at: SystemTime::now(),
            remaining: deadline.saturating_duration_since(Instant::now()),
        }
    }

    pub(super) fn deadline(self) -> Instant {
        Instant::now() + self.remaining_at(SystemTime::now())
    }

    fn remaining_at(self, now: SystemTime) -> Duration {
        // Deduct broker queueing and transit when the clocks agree. A guest
        // clock behind the broker cannot give the request extra budget.
        self.remaining
            .saturating_sub(now.duration_since(self.sampled_at).unwrap_or_default())
    }
}

#[derive(Deserialize, Serialize)]
#[serde(tag = "kind", rename_all = "snake_case", deny_unknown_fields)]
pub(super) enum Command {
    Request {
        ticket: u64,
        payload: Value,
        environment: std::collections::BTreeMap<String, String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        budget: Option<Budget>,
    },
    ResetTransfer {
        ticket: u64,
        handle: String,
    },
    Resources {
        ticket: u64,
    },
    Close {
        ticket: u64,
        cause: crate::daemon::CloseCause,
    },
    Detach {
        ticket: u64,
    },
    Finish {
        ticket: u64,
        delivered: bool,
    },
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Reply {
    pub ticket: u64,
    pub payload: Value,
    pub requires_finish: bool,
}

/// Envelope overhead is bounded separately from the public request/response limit.
pub(super) const ENVELOPE_BYTES: usize = 32768;

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn worker_budget_deducts_time_in_the_carrier_queue() {
        let sampled_at = SystemTime::UNIX_EPOCH + Duration::from_secs(30);
        let budget = || Budget {
            sampled_at,
            remaining: Duration::from_secs(3),
        };
        assert_eq!(
            budget().remaining_at(sampled_at + Duration::from_secs(1)),
            Duration::from_secs(2)
        );
        assert_eq!(
            budget().remaining_at(sampled_at + Duration::from_secs(5)),
            Duration::ZERO
        );
        assert_eq!(
            budget().remaining_at(sampled_at - Duration::from_secs(1)),
            Duration::from_secs(3)
        );
    }
}
