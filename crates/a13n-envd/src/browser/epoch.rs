//! Present a flattened browser session as a fresh logical CDP root for each tunnel.
use std::{
    collections::{BTreeMap, HashMap},
    time::Duration,
};

use futures_util::{SinkExt, StreamExt};
use serde::Deserialize;
use serde_json::{
    json,
    value::{RawValue, to_raw_value},
};
use tokio::time::timeout;
use tokio_tungstenite::tungstenite::Message;

use super::{Reason, clock::Clock, local::Socket, tunnel::MESSAGE_LIMIT};

// Only decode the envelope. CDP payloads can contain large strings, deep JSON and
// numbers that cannot be round-tripped through a floating-point representation.
type Envelope<'a> = BTreeMap<String, &'a RawValue>;

fn decode<'a, T: Deserialize<'a>>(text: &'a str) -> Result<T, Reason> {
    serde_json::from_str(text).map_err(|_| Reason::ProtocolError)
}

fn command_id(message: &Envelope<'_>) -> Result<i32, Reason> {
    let id: i32 = decode(message.get("id").ok_or(Reason::ProtocolError)?.get())?;
    (id > 0).then_some(id).ok_or(Reason::ProtocolError)
}

fn has_method(message: &Envelope<'_>) -> bool {
    message
        .get("method")
        .is_some_and(|method| decode::<String>(method.get()).is_ok_and(|name| !name.is_empty()))
}

pub(super) fn is_command(text: &str) -> bool {
    decode::<Envelope<'_>>(text)
        .is_ok_and(|message| command_id(&message).is_ok() && has_method(&message))
}

fn encode(envelope: &Envelope<'_>) -> Result<String, Reason> {
    let text = serde_json::to_string(envelope).map_err(|_| Reason::ProtocolError)?;
    if text.len() > MESSAGE_LIMIT {
        return Err(Reason::MessageTooLarge);
    }
    Ok(text)
}

pub(super) struct Epoch {
    root: String,
    base: i32,
    pub high: i32,
    parents: HashMap<String, String>,
}

impl Epoch {
    fn new(root: String, base: i32) -> Self {
        Self {
            root,
            base,
            high: base,
            parents: HashMap::new(),
        }
    }

    pub async fn attach(
        socket: &mut Socket,
        base: i32,
        clock: &Clock,
    ) -> Result<Option<Self>, Reason> {
        let request = json!({"id": -1, "method": "Target.attachToBrowserTarget"});
        let reply = control(socket, request, clock).await?;
        if reply.get("error").is_some() {
            return Ok(None);
        }
        let root = reply["result"]["sessionId"]
            .as_str()
            .filter(|id| !id.is_empty())
            .ok_or(Reason::ProtocolError)?;
        Ok(Some(Self::new(root.to_owned(), base)))
    }

    pub async fn detach(&self, socket: &mut Socket, clock: &Clock) -> Result<(), Reason> {
        let request = json!({"id": -2, "method": "Target.detachFromTarget", "params": {"sessionId": self.root}});
        let reply = control(socket, request, clock).await?;
        if !reply["result"].is_object() || reply.get("error").is_some() {
            return Err(Reason::ProtocolError);
        }
        Ok(())
    }

    pub fn command(&mut self, text: &str) -> Result<(String, bool), Reason> {
        let mut message: Envelope<'_> = decode(text)?;
        let id = command_id(&message)?;
        let wire = self.base.checked_add(id).ok_or(Reason::ProtocolError)?;
        self.high = self.high.max(wire);
        let shifted = to_raw_value(&wire).unwrap();
        message.insert("id".into(), &shifted);
        let root;
        if let Some(session) = message.get("sessionId") {
            let _: String = decode(session.get())?;
        } else {
            root = to_raw_value(&self.root).unwrap();
            message.insert("sessionId".into(), &root);
        }
        Ok((encode(&message)?, has_method(&message)))
    }

    pub fn incoming(&mut self, text: &str) -> Result<Option<String>, Reason> {
        let mut message: Envelope<'_> = decode(text)?;
        let session: Option<String> = message
            .get("sessionId")
            .map(|s| decode(s.get()))
            .transpose()?;
        let restored;
        if let Some(id) = message.get("id") {
            let id: i32 = decode(id.get())?;
            // Includes negative control IDs. Chrome can omit sessionId on errors.
            if id <= self.base || id > self.high {
                return Ok(None);
            }
            restored = to_raw_value(&(id - self.base)).unwrap();
            message.insert("id".into(), &restored);
        } else {
            let method: String = decode(message.get("method").ok_or(Reason::ProtocolError)?.get())?;
            let Some(parent) = session.as_deref() else {
                if method == "Target.detachedFromTarget" && child(&message)? == self.root {
                    return Err(Reason::LocalClosed);
                }
                return Ok(None);
            };
            if parent != self.root && !self.parents.contains_key(parent) {
                return Ok(None);
            }
            match method.as_str() {
                "Target.attachedToTarget" => {
                    self.parents.insert(child(&message)?, parent.to_owned());
                }
                "Target.detachedFromTarget" => {
                    let mut detached = vec![child(&message)?];
                    while let Some(session) = detached.pop() {
                        self.parents.remove(&session);
                        detached.extend(
                            self.parents
                                .iter()
                                .filter(|(_, p)| **p == session)
                                .map(|(id, _)| id.clone()),
                        );
                    }
                }
                _ => {}
            }
        }
        if session.as_deref() == Some(&self.root) {
            message.remove("sessionId");
        }
        encode(&message).map(Some)
    }
}

fn child(message: &Envelope<'_>) -> Result<String, Reason> {
    #[derive(Deserialize)]
    struct Params {
        #[serde(rename = "sessionId")]
        session: String,
    }
    let params: Params = decode(message.get("params").ok_or(Reason::ProtocolError)?.get())?;
    Ok(params.session)
}

async fn control(
    socket: &mut Socket,
    request: serde_json::Value,
    clock: &Clock,
) -> Result<serde_json::Value, Reason> {
    let deadline = clock()?.awake + Duration::from_secs(3);
    let exchange = async {
        socket
            .send(Message::text(request.to_string()))
            .await
            .map_err(|_| Reason::LocalClosed)?;
        loop {
            match socket.next().await {
                Some(Ok(Message::Text(text))) => {
                    let message: Envelope<'_> = decode(&text)?;
                    if let Some(id) = message.get("id")
                        && decode::<i32>(id.get())? == request["id"]
                    {
                        return decode(&text);
                    }
                }
                Some(Ok(Message::Ping(_) | Message::Pong(_))) => (), // next read flushes automatic Pong
                _ => return Err(Reason::LocalClosed),
            }
        }
    };
    tokio::pin!(exchange);
    // A platform timer may include suspend. Keep the same in-flight write/read
    // until the awake deadline, even if the timer wakes early.
    loop {
        let remaining = deadline.saturating_sub(clock()?.awake);
        if remaining.is_zero() {
            return Err(Reason::Timeout);
        }
        if let Ok(reply) = timeout(remaining, &mut exchange).await {
            if clock()?.awake >= deadline {
                return Err(Reason::Timeout);
            }
            return reply;
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn shifts_only_the_envelope_and_correlates_sessionless_errors() {
        let mut epoch = Epoch::new("B2".into(), 41);
        let params = format!(
            r#"{{"data":"{}","id":123456789012345678901234567890}}"#,
            "x".repeat(1_000_000)
        );
        let (text, active) = epoch
            .command(&format!(
                r#"{{"id":1,"method":"Runtime.evaluate","params":{params}}}"#
            ))
            .unwrap();
        assert!(active);
        let wire: Envelope<'_> = decode(&text).unwrap();
        assert_eq!(wire["id"].get(), "42");
        assert_eq!(wire["sessionId"].get(), r#""B2""#);
        assert_eq!(wire["params"].get(), params);
        for id in [-2, -1, 1, 41, 43] {
            assert_eq!(
                epoch
                    .incoming(&json!({"id":id,"result":{}}).to_string())
                    .unwrap(),
                None
            );
        }
        let reply = epoch
            .incoming(r#"{"id":42,"error":{"code":-32001}}"#)
            .unwrap()
            .unwrap();
        assert_eq!(
            decode::<serde_json::Value>(&reply).unwrap(),
            json!({"id":1,"error":{"code":-32001}})
        );
        let (page, _) = epoch
            .command(r#"{"id":2,"sessionId":"P","method":"Page.enable"}"#)
            .unwrap();
        assert_eq!(
            decode::<serde_json::Value>(&page).unwrap()["sessionId"],
            "P"
        );
    }

    #[test]
    fn shifted_envelopes_without_a_method_are_not_activity() {
        let mut epoch = Epoch::new("root".into(), 10);
        for text in [
            r#"{"id":1}"#,
            r#"{"id":2,"method":""}"#,
            r#"{"id":3,"method":true}"#,
        ] {
            let (_, active) = epoch.command(text).unwrap();
            assert!(!active);
        }
    }

    #[test]
    fn out_of_order_commands_keep_the_maximum_wire_id_as_the_next_fence() {
        let mut epoch = Epoch::new("B1".into(), 41);
        for id in [2, 1] {
            let (command, _) = epoch
                .command(&json!({"id":id,"method":"Target.getTargets"}).to_string())
                .unwrap();
            assert_eq!(
                decode::<serde_json::Value>(&command).unwrap()["id"],
                41 + id
            );
        }
        assert_eq!(epoch.high, 43);
        for id in [0, -1, i32::MAX] {
            assert_eq!(
                epoch.command(&json!({"id":id}).to_string()),
                Err(Reason::ProtocolError)
            );
        }
        let mut next = Epoch::new("B2".into(), epoch.high);
        next.command(r#"{"id":1,"method":"Target.getTargets"}"#)
            .unwrap();
        assert_eq!(next.incoming(r#"{"id":43,"result":{}}"#).unwrap(), None);
        assert!(next.incoming(r#"{"id":44,"result":{}}"#).unwrap().is_some());
    }

    #[test]
    fn tracks_flattened_descendants_and_drops_late_events_after_parent_detach() {
        let mut epoch = Epoch::new("B2".into(), 42);
        let mut event = |session, method, child| {
            epoch
                .incoming(
                    &json!({"method":method,"sessionId":session,"params":{"sessionId":child}})
                        .to_string(),
                )
                .unwrap()
        };
        assert!(event("B1", "Target.attachedToTarget", "old").is_none());
        assert!(event("old", "Page.loadEventFired", "").is_none());
        let page = event("B2", "Target.attachedToTarget", "page").unwrap();
        assert!(
            decode::<serde_json::Value>(&page)
                .unwrap()
                .get("sessionId")
                .is_none()
        );
        assert!(event("page", "Target.attachedToTarget", "iframe").is_some());
        assert!(event("iframe", "Runtime.consoleAPICalled", "").is_some());
        assert!(event("B2", "Target.detachedFromTarget", "page").is_some());
        assert!(event("page", "Page.loadEventFired", "").is_none());
        assert!(event("iframe", "Runtime.consoleAPICalled", "").is_none());
        assert!(
            epoch
                .incoming(r#"{"method":"Target.targetCreated"}"#)
                .unwrap()
                .is_none()
        );
    }
}
