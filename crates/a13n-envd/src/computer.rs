//! Session-owned observations over a shared desktop. No desktop ownership or leases.
#![allow(
    clippy::result_large_err,
    reason = "EIP error values are the protocol boundary"
)]
#![cfg_attr(
    not(any(
        all(feature = "desktop", target_os = "macos"),
        all(feature = "desktop", target_os = "linux"),
        all(feature = "desktop", target_os = "windows")
    )),
    allow(
        dead_code,
        reason = "native backend requires macOS, Linux X11 or Windows"
    )
)]

use crate::{eip::*, operation::ShortIdAllocator};
use std::{
    collections::VecDeque,
    sync::Mutex,
    time::{Duration, Instant},
};

pub(crate) mod clipboard;
pub(crate) mod screen;
pub(crate) mod startup;

#[cfg(all(feature = "desktop", target_os = "macos"))]
mod macos;
#[cfg(all(feature = "desktop", target_os = "macos"))]
mod macos_clipboard;
#[cfg(all(feature = "desktop", target_os = "macos"))]
use macos as native;
#[cfg(all(feature = "desktop", target_os = "linux"))]
mod x11;
#[cfg(all(feature = "desktop", target_os = "linux"))]
mod x11_clipboard;
#[cfg(all(feature = "desktop", target_os = "linux"))]
use x11 as native;
#[cfg(all(feature = "desktop", target_os = "windows"))]
pub(crate) mod windows;
#[cfg(all(feature = "desktop", target_os = "windows"))]
mod windows_clipboard;
#[cfg(all(feature = "desktop", target_os = "windows"))]
use windows as native;
#[cfg(not(any(
    all(feature = "desktop", target_os = "macos"),
    all(feature = "desktop", target_os = "linux"),
    all(feature = "desktop", target_os = "windows")
)))]
mod native {
    use super::*;
    #[derive(Default)]
    pub(super) struct Backend {}
    impl Backend {
        pub(super) fn read_clipboard(
            &self,
            _: u32,
            _: &dyn Fn() -> bool,
        ) -> Result<ComputerReadClipboardResult, EIPError> {
            Err(unsupported())
        }
        pub(super) fn write_clipboard(
            &self,
            _: &str,
            _: &dyn Fn() -> bool,
        ) -> Result<Effect, EIPError> {
            Err(unsupported())
        }
        pub(super) fn close_clipboard(&self) {}
        pub(super) fn accessibility_geometry(&self, _: &str) -> Result<Geometry, EIPError> {
            Err(unsupported())
        }
        pub(super) fn describe(&self) -> Result<ComputerDescribeResult, EIPError> {
            Err(unsupported())
        }
        pub(super) fn capture(
            &self,
            _: Option<&str>,
            _: u32,
            _: Option<(&Basis, &ComputerRegion)>,
        ) -> Result<Capture, EIPError> {
            Err(unsupported())
        }
        pub(super) fn execute(
            &self,
            _: &Action,
            _: Option<&Basis>,
            _: &dyn Fn() -> bool,
        ) -> Result<Effect, EIPError> {
            Err(unsupported())
        }
    }
    fn unsupported() -> EIPError {
        error(
            ErrorType::Unsupported,
            "computer use requires macOS, Linux X11 or Windows",
        )
    }
}

const MAX_OBSERVATIONS: usize = 16;
const OBSERVATION_TTL: Duration = Duration::from_secs(120);
pub(crate) const MAX_IMAGE_BYTES: usize = 4 * 1024 * 1024;

#[derive(Clone, Debug, PartialEq)]
struct Geometry {
    target_id: String,
    x: f64,
    y: f64,
    width: f64,
    height: f64,
}

struct Capture {
    geometry: Geometry,
    width: u32,
    height: u32,
    bytes: Vec<u8>,
}

#[derive(Clone)]
pub(crate) struct Basis {
    observation: ComputerObservation,
    geometry: Geometry,
    created: Instant,
}

fn accessibility_frame() -> AccessibilityDescriptionFrames {
    if cfg!(all(feature = "desktop", target_os = "windows")) {
        AccessibilityDescriptionFrames::UiaPhysicalScreen
    } else if cfg!(all(feature = "desktop", target_os = "macos")) {
        AccessibilityDescriptionFrames::AxScreen
    } else {
        AccessibilityDescriptionFrames::AtspiScreen
    }
}

impl Basis {
    fn accessibility_projection(
        &self,
        id: &str,
        bounds: &AccessibilityNativeBounds,
    ) -> Option<AccessibilityImageProjection> {
        let g = &self.geometry;
        if bounds.frame != accessibility_frame()
            || bounds
                .display_id
                .as_ref()
                .is_some_and(|id| *id != g.target_id)
            || bounds.x < g.x
            || bounds.y < g.y
            || bounds.x + bounds.width > g.x + g.width
            || bounds.y + bounds.height > g.y + g.height
        {
            return None;
        }
        let scale_x = f64::from(self.observation.width) / g.width;
        let scale_y = f64::from(self.observation.height) / g.height;
        Some(AccessibilityImageProjection {
            source_observation_id: id.to_owned(),
            status: AccessibilityImageProjectionStatus::Projected,
            left: Some((bounds.x - g.x) * scale_x),
            top: Some((bounds.y - g.y) * scale_y),
            right: Some((bounds.x + bounds.width - g.x) * scale_x),
            bottom: Some((bounds.y + bounds.height - g.y) * scale_y),
        })
    }

    fn validate_region(&self, region: &ComputerRegion) -> Result<(), EIPError> {
        if region.left >= region.right
            || region.top >= region.bottom
            || region.right > self.observation.width
            || region.bottom > self.observation.height
        {
            return Err(error(
                ErrorType::InvalidParams,
                "region is outside the observation or empty",
            ));
        }
        Ok(())
    }

    fn point(&self, point: &ComputerPoint) -> Result<(f64, f64), EIPError> {
        if point.x >= self.observation.width || point.y >= self.observation.height {
            return Err(error(
                ErrorType::InvalidParams,
                "point is outside the observation",
            ));
        }
        Ok((
            self.geometry.x
                + f64::from(point.x) * self.geometry.width / f64::from(self.observation.width),
            self.geometry.y
                + f64::from(point.y) * self.geometry.height / f64::from(self.observation.height),
        ))
    }
}

// Shared image processing keeps native-pixel crop semantics identical across backends.
#[cfg(any(
    all(feature = "desktop", target_os = "macos"),
    all(feature = "desktop", target_os = "linux"),
    all(feature = "desktop", target_os = "windows")
))]
fn encode_capture(
    mut image: image::DynamicImage,
    geometry: Geometry,
    mut max_dimension: u32,
    zoom: Option<(&Basis, &ComputerRegion)>,
) -> Result<Capture, EIPError> {
    if let Some((basis, region)) = zoom {
        basis.validate_region(region)?;
        if geometry != basis.geometry {
            return Err(error(
                ErrorType::Conflict,
                "display layout changed; capture a fresh image",
            ));
        }
        // Raw dimensions can differ from logical display dimensions (for example Retina).
        let lower = |edge: u32, raw: u32, source: u32| {
            (u64::from(edge) * u64::from(raw) / u64::from(source)) as u32
        };
        let upper = |edge: u32, raw: u32, source: u32| {
            (u64::from(edge) * u64::from(raw)).div_ceil(u64::from(source)) as u32
        };
        let left = lower(region.left, image.width(), basis.observation.width);
        let top = lower(region.top, image.height(), basis.observation.height);
        let right = upper(region.right, image.width(), basis.observation.width);
        let bottom = upper(region.bottom, image.height(), basis.observation.height);
        image = image.crop_imm(left, top, right - left, bottom - top);
        // A detail image preserves native pixels; enlargement cannot restore detail.
        max_dimension = max_dimension.min(image.width().max(image.height()));
    }
    let image = image
        .resize(
            max_dimension,
            max_dimension,
            image::imageops::FilterType::Triangle,
        )
        .to_rgb8();
    let mut bytes = Vec::new();
    image::codecs::jpeg::JpegEncoder::new_with_quality(&mut bytes, 80)
        .encode_image(&image)
        .map_err(|_| {
            error(
                ErrorType::ProviderUnavailable,
                "screen image encoding failed",
            )
        })?;
    if bytes.is_empty() || bytes.len() > MAX_IMAGE_BYTES {
        return Err(error(
            ErrorType::QuotaExceeded,
            "screenshot exceeds the image byte limit",
        ));
    }
    Ok(Capture {
        geometry,
        width: image.width(),
        height: image.height(),
        bytes,
    })
}

pub(crate) enum Action {
    Click(ComputerClickParams),
    Move(ComputerMoveParams),
    Drag(ComputerDragParams),
    Scroll(ComputerScrollParams),
    TypeText(ComputerTypeTextParams),
    PressKeys(ComputerPressKeysParams),
}

impl Action {
    fn observation_id(&self) -> Option<&str> {
        match self {
            Self::Click(p) => Some(&p.observation_id),
            Self::Move(p) => Some(&p.observation_id),
            Self::Drag(p) => Some(&p.observation_id),
            Self::Scroll(p) => Some(&p.observation_id),
            Self::TypeText(_) | Self::PressKeys(_) => None,
        }
    }

    fn validate(&self, basis: Option<&Basis>) -> Result<(), EIPError> {
        if let Some(basis) = basis {
            match self {
                Self::Click(p) => {
                    basis.point(&p.point)?;
                }
                Self::Move(p) => {
                    basis.point(&p.point)?;
                }
                Self::Drag(p) => {
                    basis.point(&p.start)?;
                    basis.point(&p.end)?;
                }
                Self::Scroll(p) => {
                    basis.point(&p.point)?;
                    let limit = match p.unit.unwrap_or(ComputerScrollUnit::Pixels) {
                        ComputerScrollUnit::Pixels => 10_000,
                        ComputerScrollUnit::Steps => 100,
                    };
                    if p.delta_x.unsigned_abs() > limit || p.delta_y.unsigned_abs() > limit {
                        return Err(error(
                            ErrorType::InvalidParams,
                            "scroll delta exceeds 10000 pixels or 100 steps",
                        ));
                    }
                }
                _ => {}
            }
        }
        match self {
            Self::TypeText(p) if p.text.is_empty() || p.text.len() > 16_384 => Err(error(
                ErrorType::InvalidParams,
                "text must contain 1 to 16384 UTF-8 bytes",
            )),
            Self::PressKeys(p)
                if p.keys.is_empty()
                    || p.keys.len() > 8
                    || p.keys.iter().any(|k| key_code(k).is_none()) =>
            {
                Err(error(
                    ErrorType::InvalidParams,
                    "keys must contain 1 to 8 supported key names",
                ))
            }
            _ => Ok(()),
        }
    }
}

pub(crate) struct Effect {
    pub(crate) effect: ComputerEffect,
    pub(crate) cleanup_complete: bool,
}

pub(crate) struct Computer {
    ids: ShortIdAllocator,
    observations: Mutex<VecDeque<Basis>>,
    native: native::Backend,
    clipboard_budget: Mutex<Option<crate::filesystem::StagingReservation>>,
}

impl Computer {
    pub(crate) fn new(ids: ShortIdAllocator) -> Self {
        Self {
            ids,
            observations: Mutex::new(VecDeque::new()),
            native: native::Backend::default(),
            clipboard_budget: Mutex::new(None),
        }
    }

    pub(crate) fn describe(&self) -> Result<ComputerDescribeResult, EIPError> {
        self.native.describe()
    }

    fn accessibility_basis(&self, id: &str) -> Result<Basis, EIPError> {
        let basis = self.basis(id)?;
        if self
            .native
            .accessibility_geometry(&basis.geometry.target_id)?
            != basis.geometry
        {
            return Err(error(
                ErrorType::Conflict,
                "screenshot display transform changed",
            ));
        }
        Ok(basis)
    }

    pub(crate) fn accessibility_point(
        &self,
        id: &str,
        point: &ComputerPoint,
    ) -> Result<AccessibilityNativePoint, EIPError> {
        let basis = self.accessibility_basis(id)?;
        let (x, y) = basis.point(point)?;
        Ok(AccessibilityNativePoint {
            frame: accessibility_frame(),
            x,
            y,
        })
    }

    pub(crate) fn project_accessibility(
        &self,
        id: &str,
        value: &mut serde_json::Value,
    ) -> Result<(), EIPError> {
        // A live node read remains useful when projection is unavailable.
        let basis = self.accessibility_basis(id).ok();
        Self::set_accessibility_projection(id, value, basis.as_ref())
    }

    pub(crate) fn unavailable_accessibility_projection(
        id: &str,
        value: &mut serde_json::Value,
    ) -> Result<(), EIPError> {
        Self::set_accessibility_projection(id, value, None)
    }

    fn set_accessibility_projection(
        id: &str,
        value: &mut serde_json::Value,
        basis: Option<&Basis>,
    ) -> Result<(), EIPError> {
        if let Some(nodes) = value
            .get_mut("nodes")
            .and_then(serde_json::Value::as_array_mut)
        {
            for node in nodes {
                let bounds = node.get("bounds").cloned().and_then(|value| {
                    serde_json::from_value::<AccessibilityNativeBounds>(value).ok()
                });
                let projection = basis
                    .and_then(|basis| {
                        bounds
                            .as_ref()
                            .and_then(|bounds| basis.accessibility_projection(id, bounds))
                    })
                    .unwrap_or_else(|| AccessibilityImageProjection {
                        source_observation_id: id.to_owned(),
                        status: AccessibilityImageProjectionStatus::Unavailable,
                        left: None,
                        top: None,
                        right: None,
                        bottom: None,
                    });
                node["image_projection"] = serde_json::to_value(projection)
                    .map_err(|_| error(ErrorType::InternalError, "projection encoding failed"))?;
            }
        }
        Ok(())
    }

    pub(crate) fn read_clipboard(
        &self,
        max_bytes: u32,
        interrupted: &dyn Fn() -> bool,
    ) -> Result<ComputerReadClipboardResult, EIPError> {
        if !(1..=clipboard::MAX_TEXT_BYTES as u32).contains(&max_bytes) {
            return Err(error(
                ErrorType::InvalidParams,
                "max_bytes must be between 1 and 16384",
            ));
        }
        let _access = clipboard::gate(interrupted)?;
        let result = self.native.read_clipboard(max_bytes, interrupted)?;
        clipboard::check(interrupted)?;
        Ok(result)
    }

    pub(crate) fn write_clipboard(
        &self,
        text: &str,
        interrupted: &dyn Fn() -> bool,
    ) -> Result<Effect, EIPError> {
        let text = clipboard::write_text(text)?;
        let _access = clipboard::gate(interrupted)?;
        self.native.write_clipboard(&text, interrupted)
    }

    pub(crate) fn reserve_clipboard(
        &self,
        filesystem: &crate::filesystem::DeviceFilesystem,
    ) -> Result<(), EIPError> {
        let mut budget = self
            .clipboard_budget
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner);
        if budget.is_none() {
            // One retained payload plus bounded native conversion, transfer and
            // result buffers. Active access is serialized by the desktop gate.
            *budget = Some(
                filesystem
                    .reserve_staging((clipboard::MAX_NATIVE_BYTES * 4) as u64)
                    .map_err(|_| {
                        error(
                            ErrorType::QuotaExceeded,
                            "clipboard memory budget unavailable",
                        )
                    })?,
            );
        }
        Ok(())
    }

    pub(crate) fn close(&self) {
        self.native.close_clipboard();
        self.clipboard_budget
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner)
            .take();
    }

    pub(crate) fn observe(
        &self,
        params: &ComputerObserveParams,
    ) -> Result<(Basis, Vec<u8>), EIPError> {
        let capture =
            self.native
                .capture(params.target_id.as_deref(), params.max_dimension, None)?;
        if capture.bytes.is_empty() || capture.bytes.len() > MAX_IMAGE_BYTES {
            return Err(error(
                ErrorType::QuotaExceeded,
                "screenshot exceeds the image byte limit",
            ));
        }
        let observation = ComputerObservation {
            observation_id: self.ids.next("obs").map_err(|_| {
                error(
                    ErrorType::InternalError,
                    "observation identifier unavailable",
                )
            })?,
            target_id: capture.geometry.target_id.clone(),
            width: capture.width,
            height: capture.height,
            mime_type: "image/jpeg".to_owned(),
            captured_at: chrono::Utc::now(),
        };
        Ok((
            Basis {
                observation,
                geometry: capture.geometry,
                created: Instant::now(),
            },
            capture.bytes,
        ))
    }

    pub(crate) fn publish_observation(&self, basis: Basis) -> ComputerObservation {
        let observation = basis.observation.clone();
        let mut observations = self
            .observations
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner);
        observations.retain(|basis| basis.created.elapsed() < OBSERVATION_TTL);
        while observations.len() >= MAX_OBSERVATIONS {
            observations.pop_front();
        }
        observations.push_back(basis);
        observation
    }

    fn basis(&self, id: &str) -> Result<Basis, EIPError> {
        self.observations
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner)
            .iter()
            .find(|b| b.observation.observation_id == id && b.created.elapsed() < OBSERVATION_TTL)
            .cloned()
            .ok_or_else(|| {
                error(
                    ErrorType::Conflict,
                    "observation is unavailable; capture a fresh image",
                )
            })
    }

    pub(crate) fn zoom(
        &self,
        params: &ComputerZoomParams,
    ) -> Result<(ComputerZoomImage, Vec<u8>), EIPError> {
        let basis = self.basis(&params.observation_id)?;
        basis.validate_region(&params.region)?;
        let capture = self.native.capture(
            Some(&basis.geometry.target_id),
            params.max_dimension,
            Some((&basis, &params.region)),
        )?;
        Ok((
            ComputerZoomImage {
                source_observation_id: basis.observation.observation_id,
                target_id: basis.geometry.target_id,
                source_width: basis.observation.width,
                source_height: basis.observation.height,
                region: params.region.clone(),
                image_width: capture.width,
                image_height: capture.height,
                mime_type: "image/jpeg".to_owned(),
                captured_at: chrono::Utc::now(),
            },
            capture.bytes,
        ))
    }

    pub(crate) fn execute(
        &self,
        action: &Action,
        interrupted: &dyn Fn() -> bool,
    ) -> Result<Effect, EIPError> {
        let basis = action
            .observation_id()
            .map(|id| self.basis(id))
            .transpose()?;
        action.validate(basis.as_ref())?;
        if interrupted() {
            return Ok(Effect {
                effect: ComputerEffect::NotExecuted,
                cleanup_complete: true,
            });
        }
        self.native.execute(action, basis.as_ref(), interrupted)
    }
}

// Physical ANSI key names. Text entry uses Unicode, not keyboard-layout inference.
fn key_code(key: &str) -> Option<u16> {
    Some(match key {
        "a" => 0,
        "s" => 1,
        "d" => 2,
        "f" => 3,
        "h" => 4,
        "g" => 5,
        "z" => 6,
        "x" => 7,
        "c" => 8,
        "v" => 9,
        "b" => 11,
        "q" => 12,
        "w" => 13,
        "e" => 14,
        "r" => 15,
        "y" => 16,
        "t" => 17,
        "1" => 18,
        "2" => 19,
        "3" => 20,
        "4" => 21,
        "6" => 22,
        "5" => 23,
        "=" => 24,
        "9" => 25,
        "7" => 26,
        "-" => 27,
        "8" => 28,
        "0" => 29,
        "]" => 30,
        "o" => 31,
        "u" => 32,
        "[" => 33,
        "i" => 34,
        "p" => 35,
        "enter" => 36,
        "l" => 37,
        "j" => 38,
        "'" => 39,
        "k" => 40,
        ";" => 41,
        "\\" => 42,
        "," => 43,
        "/" => 44,
        "n" => 45,
        "m" => 46,
        "." => 47,
        "tab" => 48,
        "space" => 49,
        "`" => 50,
        "backspace" => 51,
        "escape" => 53,
        "meta" => 55,
        "shift" => 56,
        "alt" => 58,
        "control" => 59,
        "f1" => 122,
        "f2" => 120,
        "f3" => 99,
        "f4" => 118,
        "f5" => 96,
        "f6" => 97,
        "f7" => 98,
        "f8" => 100,
        "f9" => 101,
        "f10" => 109,
        "f11" => 103,
        "f12" => 111,
        "home" => 115,
        "end" => 119,
        "page_up" => 116,
        "page_down" => 121,
        "delete" => 117,
        "left" => 123,
        "right" => 124,
        "down" => 125,
        "up" => 126,
        _ => return None,
    })
}

fn error(kind: ErrorType, message: &str) -> EIPError {
    crate::daemon::protocol_error(kind, message)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn accessibility_projection_preserves_target_origin_scale_and_frame() {
        let basis = basis();
        let mut bounds = AccessibilityNativeBounds {
            frame: accessibility_frame(),
            x: -180.0,
            y: 50.0,
            width: 40.0,
            height: 20.0,
            display_id: Some("display_1".to_owned()),
        };
        // The fixture's native target is (-200, 30, 200, 100), image 100 x 50.
        let projected = basis.accessibility_projection("obs_1", &bounds).unwrap();
        assert_eq!(
            (
                projected.left,
                projected.top,
                projected.right,
                projected.bottom
            ),
            (Some(10.0), Some(10.0), Some(30.0), Some(20.0))
        );
        bounds.frame = AccessibilityDescriptionFrames::AtspiParent;
        assert!(basis.accessibility_projection("obs_1", &bounds).is_none());
        bounds.frame = accessibility_frame();
        bounds.display_id = Some("other-display".to_owned());
        assert!(basis.accessibility_projection("obs_1", &bounds).is_none());
        bounds.display_id = None;
        bounds.width = 300.0;
        assert!(basis.accessibility_projection("obs_1", &bounds).is_none());
    }

    fn basis() -> Basis {
        Basis {
            observation: ComputerObservation {
                observation_id: "obs_1".into(),
                target_id: "display_1".into(),
                width: 100,
                height: 50,
                mime_type: "image/jpeg".into(),
                captured_at: chrono::Utc::now(),
            },
            geometry: Geometry {
                target_id: "display_1".into(),
                x: -200.0,
                y: 30.0,
                width: 200.0,
                height: 100.0,
            },
            created: Instant::now(),
        }
    }

    #[test]
    #[cfg(any(
        all(feature = "desktop", target_os = "macos"),
        all(feature = "desktop", target_os = "linux"),
        all(feature = "desktop", target_os = "windows")
    ))]
    fn zoom_crops_native_pixels_before_resize_and_covers_fractional_edges() {
        let basis = basis();
        // Native pixels deliberately differ from display geometry, as with Retina.
        let raw = image::RgbImage::from_fn(301, 151, |x, _| {
            image::Rgb([if x < 153 { 0 } else { 255 }; 3])
        });
        let region = ComputerRegion {
            left: 50,
            top: 25,
            right: 100,
            bottom: 50,
        };
        let capture = encode_capture(
            image::DynamicImage::ImageRgb8(raw),
            basis.geometry.clone(),
            1280,
            Some((&basis, &region)),
        )
        .unwrap();
        assert_eq!((capture.width, capture.height), (151, 76));
        let decoded = image::load_from_memory(&capture.bytes).unwrap().to_rgb8();
        assert!(decoded.get_pixel(1, 30)[0] < 30);
        assert!(decoded.get_pixel(20, 30)[0] > 230);
        assert_eq!(
            basis.point(&ComputerPoint { x: 50, y: 25 }).unwrap(),
            (-100.0, 80.0)
        );
        let tiny = ComputerRegion {
            left: 99,
            top: 49,
            right: 100,
            bottom: 50,
        };
        let capture = encode_capture(
            image::DynamicImage::new_rgb8(301, 151),
            basis.geometry.clone(),
            256,
            Some((&basis, &tiny)),
        )
        .unwrap();
        assert_eq!((capture.width, capture.height), (4, 4));
        let mut changed = basis.geometry.clone();
        changed.x += 1.0;
        assert!(
            encode_capture(
                image::DynamicImage::new_rgb8(301, 151),
                changed,
                1280,
                Some((&basis, &region))
            )
            .is_err()
        );
    }

    #[test]
    fn zoom_rejects_expired_and_invalid_regions_without_native_capture() {
        let computer = Computer::new(ShortIdAllocator::for_generation(1));
        let mut stored = basis();
        for region in [
            ComputerRegion {
                left: 1,
                top: 0,
                right: 1,
                bottom: 1,
            },
            ComputerRegion {
                left: 0,
                top: 0,
                right: 101,
                bottom: 50,
            },
            ComputerRegion {
                left: 0,
                top: 0,
                right: 100,
                bottom: 51,
            },
        ] {
            assert!(stored.validate_region(&region).is_err());
        }
        stored.created = Instant::now() - OBSERVATION_TTL;
        computer.observations.lock().unwrap().push_back(stored);
        let request = ComputerZoomParams {
            context: EIPCallContext {
                operation_id: "zoom-test".into(),
                timeout_ms: None,
            },
            observation_id: "obs_1".into(),
            region: ComputerRegion {
                left: 0,
                top: 0,
                right: 100,
                bottom: 50,
            },
            max_dimension: 1280,
        };
        assert!(
            matches!(computer.zoom(&request), Err(e) if e.message.contains("observation is unavailable"))
        );
    }

    #[test]
    fn coordinates_use_observed_pixels_and_native_origin() {
        let basis = basis();
        assert_eq!(
            basis.point(&ComputerPoint { x: 25, y: 10 }).unwrap(),
            (-150.0, 50.0)
        );
        assert!(basis.point(&ComputerPoint { x: 100, y: 0 }).is_err());
    }
    #[test]
    fn expired_and_unknown_observations_fail_before_native_dispatch() {
        let computer = Computer::new(ShortIdAllocator::for_generation(1));
        let mut expired = basis();
        expired.created = Instant::now() - OBSERVATION_TTL;
        computer.observations.lock().unwrap().push_back(expired);
        for id in ["obs_1", "obs_missing"] {
            let action = Action::Move(ComputerMoveParams {
                context: EIPCallContext {
                    operation_id: "test-input".into(),
                    timeout_ms: None,
                },
                observation_id: id.into(),
                point: ComputerPoint { x: 0, y: 0 },
            });
            let result = computer.execute(&action, &|| panic!("must reject the reference first"));
            assert!(
                matches!(result, Err(error) if error.message.contains("observation is unavailable"))
            );
        }
    }

    #[test]
    fn interrupted_input_does_not_enter_native_backend() {
        let computer = Computer::new(ShortIdAllocator::for_generation(1));
        computer.observations.lock().unwrap().push_back(basis());
        let action = Action::Move(ComputerMoveParams {
            context: EIPCallContext {
                operation_id: "test-input".into(),
                timeout_ms: None,
            },
            observation_id: "obs_1".into(),
            point: ComputerPoint { x: 99, y: 49 },
        });
        let result = computer.execute(&action, &|| true).unwrap();
        assert_eq!(result.effect, ComputerEffect::NotExecuted);
        assert!(result.cleanup_complete);
    }

    #[test]
    fn native_input_bounds_reject_oversized_unicode_keys_and_scroll() {
        for text in [String::new(), "a".repeat(16_385), "界".repeat(5_462)] {
            let action = Action::TypeText(ComputerTypeTextParams {
                context: EIPCallContext {
                    operation_id: "test-input".into(),
                    timeout_ms: None,
                },
                text,
            });
            assert!(action.validate(None).is_err());
        }
        let action = Action::TypeText(ComputerTypeTextParams {
            context: EIPCallContext {
                operation_id: "test-input".into(),
                timeout_ms: None,
            },
            text: "a".repeat(16_384),
        });
        assert!(action.validate(None).is_ok());
        for keys in [vec![], vec!["meta".into(); 9], vec!["unknown".into()]] {
            assert!(
                Action::PressKeys(ComputerPressKeysParams {
                    context: EIPCallContext {
                        operation_id: "test-input".into(),
                        timeout_ms: None,
                    },
                    keys
                })
                .validate(None)
                .is_err()
            );
        }
        for delta in [i32::MIN, -10_001, 10_001, i32::MAX] {
            let action = Action::Scroll(ComputerScrollParams {
                context: EIPCallContext {
                    operation_id: "test-input".into(),
                    timeout_ms: None,
                },
                observation_id: "obs_1".into(),
                point: ComputerPoint { x: 0, y: 0 },
                delta_x: delta,
                delta_y: 0,
                unit: None,
            });
            assert!(action.validate(Some(&basis())).is_err());
        }
    }

    #[test]
    fn step_scroll_has_a_separate_bound_and_legacy_describe_omits_new_fields() {
        let mut params = ComputerScrollParams {
            context: EIPCallContext {
                operation_id: "scroll-test".into(),
                timeout_ms: None,
            },
            observation_id: "obs_1".into(),
            point: ComputerPoint { x: 0, y: 0 },
            delta_x: 0,
            delta_y: 100,
            unit: Some(ComputerScrollUnit::Steps),
        };
        assert!(
            Action::Scroll(params.clone())
                .validate(Some(&basis()))
                .is_ok()
        );
        params.delta_y = 101;
        assert!(
            Action::Scroll(params.clone())
                .validate(Some(&basis()))
                .is_err()
        );
        params.unit = None;
        assert!(Action::Scroll(params).validate(Some(&basis())).is_ok());
        let value = serde_json::to_value(ComputerDescribeResult {
            targets: vec![],
            observe_ready: true,
            input_ready: true,
            scroll_units: vec![],
        })
        .unwrap();
        assert_eq!(
            value,
            serde_json::json!({"observe_ready": true, "input_ready": true})
        );
    }

    #[test]
    fn keyboard_names_are_explicit() {
        assert_eq!(key_code("meta"), Some(55));
        assert_eq!(key_code("unknown"), None);
    }
}
