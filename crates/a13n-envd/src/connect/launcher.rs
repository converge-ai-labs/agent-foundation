//! Local launcher notifications, separate from EIP and never containing device credentials.

use std::io::Write;
use std::sync::atomic::{AtomicBool, Ordering};

static ENABLED: AtomicBool = AtomicBool::new(false);

pub(crate) fn enable() -> std::io::Result<()> {
    #[cfg(unix)]
    {
        ENABLED.store(true, Ordering::Relaxed);
        Ok(())
    }
    #[cfg(not(unix))]
    Err(std::io::Error::other("launcher mode requires Unix"))
}

pub(crate) fn enabled() -> bool {
    ENABLED.load(Ordering::Relaxed)
}

pub(crate) async fn wait() -> std::io::Result<()> {
    #[cfg(unix)]
    return wait_for_eof(libc::STDIN_FILENO).await;
    #[cfg(not(unix))]
    std::future::pending().await
}

#[cfg(unix)]
async fn wait_for_eof(fd: std::os::fd::RawFd) -> std::io::Result<()> {
    // The launcher is the sole reader. Probe before reading so the future can
    // be dropped before namespace reexec, with no blocking stdin worker left.
    let mut poll = libc::pollfd {
        fd,
        events: libc::POLLIN,
        revents: 0,
    };
    let mut bytes = [0_u8; 256];
    loop {
        match unsafe { libc::poll(&mut poll, 1, 0) } {
            0 => {}
            -1 => {
                let error = std::io::Error::last_os_error();
                if error.kind() != std::io::ErrorKind::Interrupted {
                    return Err(error);
                }
            }
            _ => match unsafe { libc::read(fd, bytes.as_mut_ptr().cast(), bytes.len()) } {
                0 => return Ok(()),
                -1 => {
                    let error = std::io::Error::last_os_error();
                    if !matches!(
                        error.kind(),
                        std::io::ErrorKind::Interrupted | std::io::ErrorKind::WouldBlock
                    ) {
                        return Err(error);
                    }
                }
                _ => {}
            },
        }
        tokio::time::sleep(std::time::Duration::from_millis(25)).await;
    }
}

pub(crate) fn emit(event: &str, fields: serde_json::Value) {
    if enabled() {
        let mut output = std::io::stdout().lock();
        let _ = writeln!(
            output,
            "{}",
            serde_json::json!({"event": event, "data": fields})
        );
        let _ = output.flush();
    }
}

#[cfg(all(test, unix))]
mod tests {
    #[tokio::test]
    async fn launcher_eof_remains_observable_after_cancelling_the_pairing_waiter() {
        use std::{os::fd::AsRawFd, os::unix::net::UnixStream, time::Duration};
        let (read, write) = UnixStream::pair().unwrap();
        assert!(
            tokio::time::timeout(
                Duration::from_millis(5),
                super::wait_for_eof(read.as_raw_fd())
            )
            .await
            .is_err()
        );
        drop(write);
        tokio::time::timeout(
            Duration::from_secs(1),
            super::wait_for_eof(read.as_raw_fd()),
        )
        .await
        .unwrap()
        .unwrap();
    }
}
