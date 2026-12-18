//! One live capture cursor, independent of the Session's pointer observations.
use super::*;
use std::sync::Arc;

#[cfg(all(
    feature = "desktop",
    any(target_os = "linux", target_os = "macos", target_os = "windows")
))]
pub(crate) struct ScreenCapture {
    computer: Arc<Computer>,
    target_id: String,
    max_dimension: u32,
    diff: Option<Diff>,
    pub(crate) interval: Duration,
}

#[cfg(not(all(
    feature = "desktop",
    any(target_os = "linux", target_os = "macos", target_os = "windows")
)))]
pub(crate) struct ScreenCapture {
    pub(crate) interval: Duration,
}

pub(crate) struct ScreenDisplay {
    pub(crate) target_id: String,
    pub(crate) width: u32,
    pub(crate) height: u32,
}

pub(crate) struct ScreenRecord {
    pub(crate) header: [u8; 32],
    pub(crate) jpeg: Vec<u8>,
}

#[cfg(all(
    feature = "desktop",
    any(target_os = "linux", target_os = "macos", target_os = "windows")
))]
impl ScreenCapture {
    #[cfg(test)]
    pub(crate) fn test_fixture(computer: Arc<Computer>) -> (Self, ScreenDisplay) {
        let target_id = "test-screen".to_owned();
        (
            Self {
                computer,
                target_id: target_id.clone(),
                max_dimension: 100,
                diff: None,
                interval: Duration::from_millis(100),
            },
            ScreenDisplay {
                target_id,
                width: 100,
                height: 100,
            },
        )
    }

    pub(crate) fn open(
        computer: Arc<Computer>,
        params: &ComputerOpenScreenStreamParams,
    ) -> Result<(Self, ScreenDisplay), EIPError> {
        let geometry = computer
            .native
            .screen_geometry(params.target_id.as_deref())?;
        let target_id = geometry.target_id;
        let target = ScreenDisplay {
            target_id: target_id.clone(),
            width: geometry.width as u32,
            height: geometry.height as u32,
        };
        let capture = Self {
            computer,
            target_id,
            max_dimension: params.max_dimension,
            diff: params.diff_skip.then(Diff::default),
            interval: Duration::from_millis(u64::from(params.min_interval_ms)),
        };
        Ok((capture, target))
    }

    pub(crate) fn capture(&mut self, sequence: u64) -> Result<Option<ScreenRecord>, EIPError> {
        let (image, geometry) = self.computer.native.capture_raw(Some(&self.target_id))?;
        let captured_at_ms = chrono::Utc::now().timestamp_millis();
        if let Some(diff) = &mut self.diff
            && !diff.changed(&image, &geometry, Instant::now())
        {
            return Ok(None);
        }
        let dimension = self.max_dimension.min(image.width().max(image.height()));
        let capture = encode_capture(image, geometry, dimension, None)?;
        let mut header = [0; 32];
        header[..4].copy_from_slice(b"ESF1");
        header[4..12].copy_from_slice(&sequence.to_be_bytes());
        header[12..20].copy_from_slice(&captured_at_ms.to_be_bytes());
        header[20..24].copy_from_slice(&capture.width.to_be_bytes());
        header[24..28].copy_from_slice(&capture.height.to_be_bytes());
        header[28..].copy_from_slice(&(capture.bytes.len() as u32).to_be_bytes());
        Ok(Some(ScreenRecord {
            header,
            jpeg: capture.bytes,
        }))
    }
}

#[cfg(not(all(
    feature = "desktop",
    any(target_os = "linux", target_os = "macos", target_os = "windows")
)))]
impl ScreenCapture {
    pub(crate) fn open(
        _: Arc<Computer>,
        _: &ComputerOpenScreenStreamParams,
    ) -> Result<(Self, ScreenDisplay), EIPError> {
        Err(error(
            ErrorType::Unsupported,
            "screen capture is unavailable",
        ))
    }

    pub(crate) fn capture(&mut self, _: u64) -> Result<Option<ScreenRecord>, EIPError> {
        Err(error(
            ErrorType::Unsupported,
            "screen capture is unavailable",
        ))
    }
}

#[cfg(all(
    feature = "desktop",
    any(target_os = "linux", target_os = "macos", target_os = "windows")
))]
#[derive(Default)]
struct Diff(Option<(u64, Geometry, Instant)>);

#[cfg(all(
    feature = "desktop",
    any(target_os = "linux", target_os = "macos", target_os = "windows")
))]
impl Diff {
    fn changed(&mut self, image: &image::DynamicImage, geometry: &Geometry, now: Instant) -> bool {
        use image::GenericImageView;
        use std::hash::{DefaultHasher, Hash, Hasher};

        const REFRESH: Duration = Duration::from_secs(5);
        let (width, height) = image.dimensions();
        let mut signature = DefaultHasher::new();
        (width, height).hash(&mut signature);
        // Sample the center of each cell in a 64 × 36 grid before resizing.
        for y in 0..36 {
            for x in 0..64 {
                image
                    .get_pixel((2 * x + 1) * width / 128, (2 * y + 1) * height / 72)
                    .0
                    .hash(&mut signature);
            }
        }
        let signature = signature.finish();
        if let Some((previous, layout, sent_at)) = &self.0
            && *previous == signature
            && layout == geometry
            && now.duration_since(*sent_at) < REFRESH
        {
            return false;
        }
        self.0 = Some((signature, geometry.clone(), now));
        true
    }
}

#[cfg(all(
    test,
    feature = "desktop",
    any(target_os = "linux", target_os = "macos", target_os = "windows")
))]
mod tests {
    use super::*;

    #[test]
    fn diff_refreshes_static_frames_and_emits_on_pixels_or_geometry_change() {
        let mut diff = Diff::default();
        let geometry = Geometry {
            target_id: "display-1".into(),
            x: 0.0,
            y: 0.0,
            width: 1920.0,
            height: 1080.0,
        };
        let now = Instant::now();
        let black = image::DynamicImage::new_rgb8(1920, 1080);
        let white = image::RgbImage::from_pixel(1920, 1080, image::Rgb([255; 3])).into();
        assert!(diff.changed(&black, &geometry, now));
        assert!(!diff.changed(&black, &geometry, now + Duration::from_secs(4)));
        let next = now + Duration::from_secs(5);
        assert!(diff.changed(&black, &geometry, next));
        assert!(!diff.changed(&black, &geometry, next));
        assert!(diff.changed(&white, &geometry, next));
        assert!(diff.changed(
            &white,
            &Geometry {
                x: 50.0,
                ..geometry
            },
            next
        ));
    }
}
