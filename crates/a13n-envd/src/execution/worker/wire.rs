//! Private commands on the bootstrap socket; never accepted by public EIP carriers.
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::time::{Duration, Instant};

#[derive(Deserialize, Serialize)]
#[serde(tag = "kind", rename_all = "snake_case", deny_unknown_fields)]
pub(super) enum Command {
    Request {
        ticket: u64,
        payload: Value,
        environment: std::collections::BTreeMap<String, String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        remaining_ms: Option<u64>,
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

pub(super) fn remaining_ms(deadline: Instant, now: Instant) -> u64 {
    u64::try_from(deadline.saturating_duration_since(now).as_millis()).unwrap_or(u64::MAX)
}

pub(super) fn local_deadline(remaining_ms: u64, now: Instant) -> Instant {
    now.checked_add(Duration::from_millis(remaining_ms))
        .unwrap_or(now)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_relative_time_crosses_the_worker_wire() {
        let broker = Instant::now();
        let deadline = broker + Duration::from_secs(4);
        let frame = |now| Command::Request {
            ticket: 1,
            payload: Value::Null,
            environment: Default::default(),
            remaining_ms: Some(remaining_ms(deadline, now)),
        };
        let json = serde_json::to_value(frame(broker + Duration::from_secs(3))).unwrap();
        assert_eq!(json["remaining_ms"], 1000);
        assert!(json.get("sampled_at").is_none());
        let Command::Request {
            remaining_ms: Some(remaining),
            ..
        } = serde_json::from_value(json).unwrap()
        else {
            panic!("request budget")
        };
        // Unrelated worker clock origins, on either side of the broker sample,
        // receive the same duration. No wall clock is sampled or serialized.
        for worker in [
            broker - Duration::from_secs(3600),
            broker + Duration::from_secs(3600),
        ] {
            assert_eq!(
                local_deadline(remaining, worker) - worker,
                Duration::from_secs(1)
            );
        }
        let expired = serde_json::to_value(frame(deadline)).unwrap();
        assert_eq!(expired["remaining_ms"], 0);
    }
}
