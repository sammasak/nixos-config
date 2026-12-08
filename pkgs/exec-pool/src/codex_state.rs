//! Bounded native Codex state, carried with a park in the existing queue transaction.
//!
//! The queue treats the payload as opaque. The harness adapter must validate its contents before constructing it.

/// The pinned harness whose native storage this format represents.
pub const HARNESS_VERSION: &str = "0.162.1";
/// The portable state envelope version.
pub const FORMAT_VERSION: i32 = 1;
/// The per-session transfer bound, matching Claude's transcript bound.
pub const MAX_BYTES: usize = 32 << 20;

/// A native identity and its state are inseparable; the pool UUID is never substituted for this identity.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CodexState {
    native_session: String,
    body: Vec<u8>,
}

impl CodexState {
    /// Validates the canonical native UUID and the payload bound.
    ///
    /// # Errors
    /// The invalid field's name; archive validation belongs to the harness adapter.
    pub fn new(native_session: String, body: Vec<u8>) -> Result<Self, &'static str> {
        if native_session.len() != 36
            || !native_session.bytes().enumerate().all(|(i, b)| {
                if matches!(i, 8 | 13 | 18 | 23) {
                    b == b'-'
                } else {
                    b.is_ascii_digit() || (b'a'..=b'f').contains(&b)
                }
            })
        {
            return Err("codex native session");
        }
        if body.is_empty() || body.len() > MAX_BYTES {
            return Err("codex state");
        }
        Ok(Self {
            native_session,
            body,
        })
    }

    #[must_use]
    pub fn native_session(&self) -> &str {
        &self.native_session
    }

    #[must_use]
    pub fn body(&self) -> &[u8] {
        &self.body
    }
}
