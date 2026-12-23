//! Use only suspend-specific desktop inhibitors. A generic idle inhibitor can
//! suppress screen locking. Keep both the desktop cookie and login1 fd local.
use std::{
    ffi::{CStr, CString, c_char, c_int, c_void},
    io, ptr,
    sync::OnceLock,
};

type Handle = *mut c_void;
type Str = *const c_char;

#[repr(C)]
#[derive(Default)]
struct BusError {
    name: Str,
    message: Str,
    need_free: c_int,
}

// The slim build and non-systemd machines must not require a D-Bus runtime.
// Resolve the small public sd-bus ABI once, on the power thread's first use.
macro_rules! sd_bus {
    ($($name:ident: $ty:ty),+ $(,)?) => {
        struct Api { $($name: $ty),+ }
        impl Api {
            fn load() -> Option<Self> {
                // SAFETY: static NUL-terminated names and matching sd-bus.h signatures.
                // Keep the library loaded for the process lifetime of the function table.
                unsafe {
                    let lib = libc::dlopen(c"libsystemd.so.0".as_ptr(), libc::RTLD_NOW | libc::RTLD_LOCAL);
                    if lib.is_null() { return None; }
                    Some(Self { $($name: {
                        let symbol = libc::dlsym(lib, concat!(stringify!($name), "\0").as_ptr().cast());
                        if symbol.is_null() {
                            libc::dlclose(lib);
                            return None;
                        }
                        std::mem::transmute::<Handle, $ty>(symbol)
                    }),+ })
                }
            }
        }
    };
}

sd_bus! {
    sd_bus_open_user: unsafe extern "C" fn(*mut Handle) -> c_int,
    sd_bus_open_system: unsafe extern "C" fn(*mut Handle) -> c_int,
    sd_bus_close_unref: unsafe extern "C" fn(Handle) -> Handle,
    sd_bus_set_method_call_timeout: unsafe extern "C" fn(Handle, u64) -> c_int,
    sd_bus_call_method: unsafe extern "C" fn(Handle, Str, Str, Str, Str, *mut BusError, *mut Handle, Str, ...) -> c_int,
    sd_bus_message_read: unsafe extern "C" fn(Handle, Str, ...) -> c_int,
    sd_bus_message_get_sender: unsafe extern "C" fn(Handle) -> Str,
    sd_bus_message_unref: unsafe extern "C" fn(Handle) -> Handle,
    sd_bus_get_property_string: unsafe extern "C" fn(Handle, Str, Str, Str, Str, *mut BusError, *mut Str) -> c_int,
    sd_bus_error_free: unsafe extern "C" fn(*mut BusError),
}

const APP: &CStr = c"a13n-envd";
const REASON: &CStr = c"Handling remote work";
const LOGIN: &CStr = c"org.freedesktop.login1";
const LOGIN_PATH: &CStr = c"/org/freedesktop/login1";
const MANAGER: &CStr = c"org.freedesktop.login1.Manager";

#[derive(Clone, Copy, Debug)]
enum Desktop {
    Gnome,
    Kde,
}

impl Desktop {
    fn service(self) -> (&'static CStr, &'static CStr, &'static CStr) {
        match self {
            Self::Gnome => (
                c"org.gnome.SessionManager",
                c"/org/gnome/SessionManager",
                c"org.gnome.SessionManager",
            ),
            Self::Kde => (
                c"org.kde.Solid.PowerManagement",
                c"/org/kde/Solid/PowerManagement/PolicyAgent",
                c"org.kde.Solid.PowerManagement.PolicyAgent",
            ),
        }
    }
}

// Cookies can be reused after a desktop service restart. Release only on
// the original connection, never on a new owner of the well-known name.
struct DesktopCookie {
    desktop: Desktop,
    sender: CString,
    value: u32,
}

impl DesktopCookie {
    fn new(desktop: Desktop, sender: Option<&CStr>, value: u32) -> io::Result<Self> {
        let sender = sender
            .filter(|name| name.to_bytes().starts_with(b":"))
            .ok_or(io::ErrorKind::InvalidData)?;
        Ok(Self {
            desktop,
            sender: sender.to_owned(),
            value,
        })
    }
}

pub(super) struct Inhibitor {
    api: &'static Api,
    bus: Handle,
    cookie: Option<DesktopCookie>,
    // login1 returns a Unix fd owned by this message until unref.
    reply: Handle,
}

fn check(status: c_int) -> io::Result<()> {
    if status < 0 {
        Err(io::Error::from_raw_os_error(-status))
    } else {
        Ok(())
    }
}

impl Inhibitor {
    fn open(
        api: &'static Api,
        open: unsafe extern "C" fn(*mut Handle) -> c_int,
    ) -> io::Result<Self> {
        let mut bus = ptr::null_mut();
        // SAFETY: the writable output receives one new connection reference.
        check(unsafe { open(&mut bus) })?;
        let request = Self {
            api,
            bus,
            cookie: None,
            reply: ptr::null_mut(),
        };
        // SAFETY: bus remains owned until Drop. Timeout units are microseconds.
        check(unsafe { (api.sd_bus_set_method_call_timeout)(bus, 500_000) })?;
        Ok(request)
    }

    fn has_owner(&self, desktop: Desktop) -> io::Result<bool> {
        let mut reply = ptr::null_mut();
        let mut owned: c_int = 0;
        // SAFETY: NameHasOwner(s) returns a D-Bus boolean (C int). Consume the
        // reply before unref; the query does not activate the desktop service.
        unsafe {
            check((self.api.sd_bus_call_method)(
                self.bus,
                c"org.freedesktop.DBus".as_ptr(),
                c"/org/freedesktop/DBus".as_ptr(),
                c"org.freedesktop.DBus".as_ptr(),
                c"NameHasOwner".as_ptr(),
                ptr::null_mut(),
                &mut reply,
                c"s".as_ptr(),
                desktop.service().0.as_ptr(),
            ))?;
            let read =
                (self.api.sd_bus_message_read)(reply, c"b".as_ptr(), &mut owned as *mut c_int);
            (self.api.sd_bus_message_unref)(reply);
            check(read)?;
        }
        Ok(owned != 0)
    }

    fn inhibit_desktop(&mut self, desktop: Desktop) -> io::Result<()> {
        let (name, path, interface) = desktop.service();
        let mut cookie = 0u32;
        // SAFETY: the C varargs match each method signature. Both return a u32
        // cookie. GNOME flag 4 and KDE policy 1 inhibit suspend only.
        unsafe {
            let call = self.api.sd_bus_call_method;
            check(match desktop {
                Desktop::Gnome => call(
                    self.bus,
                    name.as_ptr(),
                    path.as_ptr(),
                    interface.as_ptr(),
                    c"Inhibit".as_ptr(),
                    ptr::null_mut(),
                    &mut self.reply,
                    c"susu".as_ptr(),
                    APP.as_ptr(),
                    0u32,
                    REASON.as_ptr(),
                    4u32,
                ),
                Desktop::Kde => call(
                    self.bus,
                    name.as_ptr(),
                    path.as_ptr(),
                    interface.as_ptr(),
                    c"AddInhibition".as_ptr(),
                    ptr::null_mut(),
                    &mut self.reply,
                    c"uss".as_ptr(),
                    1u32,
                    APP.as_ptr(),
                    REASON.as_ptr(),
                ),
            })?;
            if (self.api.sd_bus_message_read)(self.reply, c"u".as_ptr(), &mut cookie as *mut u32)
                <= 0
            {
                return Err(io::ErrorKind::InvalidData.into());
            }
            // The reply owns the nullable sender string until unref.
            let sender = (self.api.sd_bus_message_get_sender)(self.reply);
            let sender = (!sender.is_null()).then(|| CStr::from_ptr(sender));
            self.cookie = Some(DesktopCookie::new(desktop, sender, cookie)?);
        }
        Ok(())
    }

    fn inhibit_login(&mut self) -> io::Result<()> {
        let mut action: Str = ptr::null();
        // SAFETY: get_property_string returns an allocated, terminated string.
        let sleeps = unsafe {
            check((self.api.sd_bus_get_property_string)(
                self.bus,
                LOGIN.as_ptr(),
                LOGIN_PATH.as_ptr(),
                MANAGER.as_ptr(),
                c"IdleAction".as_ptr(),
                ptr::null_mut(),
                &mut action,
            ))?;
            let sleeps = sleep_action(CStr::from_ptr(action));
            libc::free(action.cast_mut().cast());
            sleeps
        };
        if !sleeps {
            return Err(io::Error::other(
                "no supported desktop or login1 idle sleep action",
            ));
        }
        request_sleep(|mode| {
            let mut error = BusError::default();
            // SAFETY: Inhibit takes four strings. The error and message outputs
            // are initialized to NULL and freed here and in Drop respectively.
            unsafe {
                let status = (self.api.sd_bus_call_method)(
                    self.bus,
                    LOGIN.as_ptr(),
                    LOGIN_PATH.as_ptr(),
                    MANAGER.as_ptr(),
                    c"Inhibit".as_ptr(),
                    &mut error,
                    &mut self.reply,
                    c"ssss".as_ptr(),
                    c"sleep".as_ptr(),
                    APP.as_ptr(),
                    REASON.as_ptr(),
                    mode.as_ptr(),
                );
                let unsupported = !error.name.is_null()
                    && CStr::from_ptr(error.name) == c"org.freedesktop.DBus.Error.InvalidArgs";
                (self.api.sd_bus_error_free)(&mut error);
                (check(status), unsupported)
            }
        })?;
        let mut fd: c_int = -1;
        // SAFETY: 'h' reads a borrowed Unix fd; the reply retains ownership.
        if unsafe {
            (self.api.sd_bus_message_read)(self.reply, c"h".as_ptr(), &mut fd as *mut c_int)
        } <= 0
            || fd < 0
        {
            return Err(io::ErrorKind::InvalidData.into());
        }
        Ok(())
    }

    fn release(&mut self) -> io::Result<()> {
        if let Some(cookie) = self.cookie.take() {
            let (_, path, interface) = cookie.desktop.service();
            let method = match cookie.desktop {
                Desktop::Gnome => c"Uninhibit",
                Desktop::Kde => c"ReleaseInhibition",
            };
            // SAFETY: pass the returned u32 cookie on the same live connection.
            check(unsafe {
                (self.api.sd_bus_call_method)(
                    self.bus,
                    cookie.sender.as_ptr(),
                    path.as_ptr(),
                    interface.as_ptr(),
                    method.as_ptr(),
                    ptr::null_mut(),
                    ptr::null_mut(),
                    c"u".as_ptr(),
                    cookie.value,
                )
            })?;
        }
        Ok(())
    }
}

impl Drop for Inhibitor {
    fn drop(&mut self) {
        let _ = self.release();
        // SAFETY: unref accepts NULL. Closing our private connection also
        // removes the desktop inhibition if explicit release failed.
        unsafe {
            (self.api.sd_bus_message_unref)(self.reply);
            (self.api.sd_bus_close_unref)(self.bus);
        }
    }
}

fn sleep_action(action: &CStr) -> bool {
    matches!(
        action.to_bytes(),
        b"sleep" | b"suspend" | b"hibernate" | b"hybrid-sleep" | b"suspend-then-hibernate"
    )
}

fn request_sleep(mut request: impl FnMut(&CStr) -> (io::Result<()>, bool)) -> io::Result<()> {
    match request(c"block-weak") {
        // Pre-v257 logind called this behavior "block". Do not escalate a
        // permission failure to a strong sleep inhibitor on modern systems.
        (Err(_), true) => request(c"block").0,
        (result, _) => result,
    }
}

pub(super) fn acquire() -> io::Result<Inhibitor> {
    static API: OnceLock<Option<Api>> = OnceLock::new();
    let api = API
        .get_or_init(Api::load)
        .as_ref()
        .ok_or_else(|| io::Error::other("sd-bus unavailable"))?;
    if let Ok(mut session) = Inhibitor::open(api, api.sd_bus_open_user) {
        for desktop in [Desktop::Gnome, Desktop::Kde] {
            if session.has_owner(desktop)? {
                session.inhibit_desktop(desktop)?;
                return Ok(session);
            }
        }
    }
    let mut system = Inhibitor::open(api, api.sd_bus_open_system)?;
    system.inhibit_login()?;
    Ok(system)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn desktop_cookie_targets_the_unique_reply_sender_only() {
        for desktop in [Desktop::Gnome, Desktop::Kde] {
            let original = DesktopCookie::new(desktop, Some(c":1.71"), 1).unwrap();
            let restarted = DesktopCookie::new(desktop, Some(c":1.72"), 1).unwrap();
            assert_eq!(original.sender.as_c_str(), c":1.71");
            assert_ne!(original.sender, restarted.sender);
            assert!(DesktopCookie::new(desktop, None, 1).is_err());
            assert!(DesktopCookie::new(desktop, Some(desktop.service().0), 1).is_err());
        }
    }

    #[test]
    fn login_inhibition_is_limited_to_idle_sleep_and_legacy_mode_errors() {
        for action in [c"ignore", c"lock", c"poweroff", c"reboot", c"unknown"] {
            assert!(!sleep_action(action));
        }
        for action in [
            c"sleep",
            c"suspend",
            c"hibernate",
            c"hybrid-sleep",
            c"suspend-then-hibernate",
        ] {
            assert!(sleep_action(action));
        }
        for legacy in [false, true] {
            let mut calls = Vec::new();
            let result = request_sleep(|mode| {
                calls.push(mode.to_owned());
                if mode == c"block-weak" {
                    (Err(io::ErrorKind::PermissionDenied.into()), legacy)
                } else {
                    (Ok(()), false)
                }
            });
            assert_eq!(result.is_ok(), legacy);
            assert_eq!(calls.len(), if legacy { 2 } else { 1 });
            assert_eq!(calls[0].as_c_str(), c"block-weak");
            if legacy {
                assert_eq!(calls[1].as_c_str(), c"block");
            }
        }
    }

    #[test]
    fn live_inhibitor_releases_on_supported_desktops() {
        match acquire() {
            Ok(mut request) => {
                eprintln!(
                    "acquired live inhibitor: {:?}",
                    request.cookie.as_ref().map(|cookie| cookie.desktop)
                );
                request.release().unwrap();
            }
            Err(error) => eprintln!("no available idle sleep inhibitor: {error}"),
        }
    }
}
