use std::{
    ffi::{CStr, c_char, c_void},
    io, ptr,
};

#[link(name = "CoreFoundation", kind = "framework")]
unsafe extern "C" {
    fn CFStringCreateWithCString(
        allocator: *const c_void,
        text: *const c_char,
        encoding: u32,
    ) -> *const c_void;
    fn CFRelease(value: *const c_void);
}

#[link(name = "IOKit", kind = "framework")]
unsafe extern "C" {
    fn IOPMAssertionCreateWithName(
        kind: *const c_void,
        level: u32,
        reason: *const c_void,
        id: *mut u32,
    ) -> i32;
    fn IOPMAssertionRelease(id: u32) -> i32;
}

struct StringRef(*const c_void);

impl StringRef {
    fn new(text: &CStr) -> io::Result<Self> {
        // SAFETY: use the default allocator and a terminated UTF-8 string.
        let value = unsafe { CFStringCreateWithCString(ptr::null(), text.as_ptr(), 0x08000100) };
        if value.is_null() {
            return Err(io::ErrorKind::OutOfMemory.into());
        }
        Ok(Self(value))
    }
}

impl Drop for StringRef {
    fn drop(&mut self) {
        // SAFETY: this object owns one successful Create call.
        unsafe { CFRelease(self.0) };
    }
}

pub(super) struct Assertion(Option<u32>);

pub(super) fn acquire() -> io::Result<Assertion> {
    let kind = StringRef::new(c"PreventUserIdleSystemSleep")?;
    let reason = StringRef::new(c"a13n-envd is handling remote work")?;
    let mut id = 0;
    // SAFETY: both strings remain live through the call; id receives the assertion.
    let status = unsafe { IOPMAssertionCreateWithName(kind.0, 255, reason.0, &mut id) };
    if status != 0 {
        return Err(io::Error::other(format!(
            "IOPMAssertionCreateWithName: {status:#x}"
        )));
    }
    Ok(Assertion(Some(id)))
}

impl Assertion {
    fn release(&mut self) -> io::Result<()> {
        if let Some(id) = self.0.take() {
            // SAFETY: the assertion ID is owned here and released exactly once.
            let status = unsafe { IOPMAssertionRelease(id) };
            if status != 0 {
                return Err(io::Error::other(format!(
                    "IOPMAssertionRelease: {status:#x}"
                )));
            }
        }
        Ok(())
    }
}

impl Drop for Assertion {
    fn drop(&mut self) {
        let _ = self.release();
    }
}

#[test]
fn idle_system_sleep_assertion_can_be_created_and_released() {
    acquire().unwrap().release().unwrap();
}
