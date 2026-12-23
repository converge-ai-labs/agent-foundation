use std::{
    io,
    os::windows::io::{AsRawHandle, FromRawHandle, OwnedHandle},
};
use windows_sys::Win32::{
    Foundation::INVALID_HANDLE_VALUE,
    System::{
        Power::{
            PowerClearRequest, PowerCreateRequest, PowerRequestSystemRequired, PowerSetRequest,
        },
        SystemServices::POWER_REQUEST_CONTEXT_VERSION,
        Threading::{POWER_REQUEST_CONTEXT_SIMPLE_STRING, REASON_CONTEXT, REASON_CONTEXT_0},
    },
};

pub(super) struct Request(Option<OwnedHandle>);

pub(super) fn acquire() -> io::Result<Request> {
    let mut reason: Vec<u16> = "a13n-envd is handling remote work\0"
        .encode_utf16()
        .collect();
    let context = REASON_CONTEXT {
        Version: POWER_REQUEST_CONTEXT_VERSION,
        Flags: POWER_REQUEST_CONTEXT_SIMPLE_STRING,
        Reason: REASON_CONTEXT_0 {
            SimpleReasonString: reason.as_mut_ptr(),
        },
    };
    // SAFETY: the reason is NUL-terminated and live for the synchronous create.
    let raw = unsafe { PowerCreateRequest(&context) };
    if raw == INVALID_HANDLE_VALUE || raw.is_null() {
        return Err(io::Error::last_os_error());
    }
    // SAFETY: PowerCreateRequest returned a new owned handle, closed by OwnedHandle.
    let handle = unsafe { OwnedHandle::from_raw_handle(raw) };
    // SAFETY: handle remains live; request system availability only, never display availability.
    if unsafe { PowerSetRequest(raw, PowerRequestSystemRequired) } == 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(Request(Some(handle)))
}

impl Request {
    fn clear(&mut self) -> io::Result<()> {
        if let Some(handle) = self.0.take() {
            // SAFETY: one matching clear before the live handle is closed.
            if unsafe { PowerClearRequest(handle.as_raw_handle(), PowerRequestSystemRequired) } == 0
            {
                return Err(io::Error::last_os_error());
            }
        }
        Ok(())
    }
}

impl Drop for Request {
    fn drop(&mut self) {
        let _ = self.clear();
    }
}

#[test]
fn system_request_can_be_set_and_cleared() {
    acquire().unwrap().clear().unwrap();
}
