//! Per-attempt workspaces in a reusable slot (#653).
//!
//! Each attempt gets its own HOME, checkout, tmp and output directories, mode 0700, under the guest user's home, and
//! the runner admits an attempt only to a home that `dev-env-reset@<slot>` has replaced since the slot's last attempt.
//!
//! Every attempt runs as the same guest UID, so the mode keeps out other users, not the next attempt: the reset is
//! what does that. It trashes the whole home, and with it anything an attempt left outside its workspace. The guest
//! can delete its own files but cannot replace its home's mount point, so the host-side [`HomeId`] proves a reset where
//! a marker in the home would not.
//!
//! A session task's turn runs in its slot's [`Dock`] instead, bound into the guest at [`DOCK`]: an empty HOME and
//! checkout every turn, at the same guest paths in every slot, [`SESSION_HOME`] and [`SESSION_WORK`]. What outlives
//! the turn is on the session's remote and in the queue (`crate::snapshot`), never in the dock.

use std::fmt::Write as _;
use std::fs;
use std::io;
use std::os::unix::fs::{DirBuilderExt as _, MetadataExt as _, PermissionsExt as _};
use std::path::{Path, PathBuf};

use serde::{Deserialize, Serialize};

use crate::RelPath;

/// Under the guest home; the first attempt after a reset creates it, so it exists only if one already ran.
pub const ROOT: &str = "attempts";

#[derive(Debug, thiserror::Error, PartialEq, Eq)]
pub enum Error {
    #[error("the attempt id is empty")]
    AttemptId,
    #[error("guest home {0:?} must be absolute, with no trailing `/`")]
    Home(String),
    #[error("the argv is empty or its command {0:?} holds `=`, which env would read as a variable")]
    Command(String),
    #[error("the slot's home is the one its last attempt ran in: it was not reset")]
    NotReset,
    #[error("native-state tag must be a safe single path component: {0:?}")]
    NativeTag(String),
    #[error("{0}")]
    Io(String),
}

/// Where a slot's dock appears in its guest.
pub const DOCK: &str = "/session";
/// A session's HOME in the guest while attached: the same in every slot on every host.
pub const SESSION_HOME: &str = "/session/cur/home";
/// A dedicated Codex home, outside the Home Manager links copied into the session home.
pub const CODEX_HOME: &str = "/session/cur/home/.exec-pool-codex";
/// Its checkout, the agent's working directory under it.
pub const SESSION_WORK: &str = "/session/cur/work";
/// The transcript the turn resumes, beside them, for the guest to copy into its HOME.
pub const DOCK_TRANSCRIPT: &str = "/session/cur/transcript.jsonl";

fn io_err(path: &Path) -> impl Fn(io::Error) -> Error + '_ {
    move |e| Error::Io(format!("{}: {e}", path.display()))
}

fn safe_component(value: &str) -> bool {
    !value.is_empty()
        && value.len() <= 128
        && value
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-')
}

fn real_dir(path: &Path) -> Result<fs::Metadata, Error> {
    let metadata = path.symlink_metadata().map_err(io_err(path))?;
    if !metadata.is_dir() || metadata.file_type().is_symlink() {
        return Err(Error::Io(format!(
            "{} is not a real directory",
            path.display()
        )));
    }
    Ok(metadata)
}

fn sync_parent(path: &Path) -> Result<(), Error> {
    let parent = path
        .parent()
        .ok_or_else(|| Error::Io(format!("{} has no parent directory", path.display())))?;
    fs::File::open(parent)
        .and_then(|file| file.sync_all())
        .map_err(io_err(parent))
}

fn private_root_dir(path: &Path, owner: (u32, u32)) -> Result<(), Error> {
    match fs::DirBuilder::new().mode(0o700).create(path) {
        Ok(()) => {
            std::os::unix::fs::lchown(path, Some(owner.0), Some(owner.1)).map_err(io_err(path))?;
            fs::set_permissions(path, fs::Permissions::from_mode(0o700)).map_err(io_err(path))?;
            sync_parent(path)?;
        }
        Err(error) if error.kind() == io::ErrorKind::AlreadyExists => {}
        Err(error) => return Err(io_err(path)(error)),
    }
    let metadata = real_dir(path)?;
    if (metadata.uid(), metadata.gid()) != owner || metadata.permissions().mode() & 0o7777 != 0o700
    {
        return Err(Error::Io(format!(
            "{} is not an owner-matched 0700 directory",
            path.display()
        )));
    }
    Ok(())
}

fn new_private_root_dir(path: &Path, owner: (u32, u32)) -> Result<(), Error> {
    fs::DirBuilder::new()
        .mode(0o700)
        .create(path)
        .map_err(|error| {
            if error.kind() == io::ErrorKind::AlreadyExists {
                Error::Io(format!(
                    "native-state tag already exists: {}",
                    path.display()
                ))
            } else {
                io_err(path)(error)
            }
        })?;
    std::os::unix::fs::lchown(path, Some(owner.0), Some(owner.1)).map_err(io_err(path))?;
    fs::set_permissions(path, fs::Permissions::from_mode(0o700)).map_err(io_err(path))?;
    sync_parent(path)
}

/// A slot's dock on the host, `<root>/dock/<slot>`: `cur` holds one session turn's HOME and checkout.
///
/// All of it is root's but `home` and `work`, so the guest cannot replace what the helper removes. The helper makes
/// `cur` afresh for a turn and removes it once the turn's work is on its remote.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Dock {
    dir: PathBuf,
}

impl Dock {
    #[must_use]
    pub fn new(root: &Path, slot: &str) -> Self {
        Self {
            dir: root.join("dock").join(slot),
        }
    }

    /// What the guest sees at `/session/cur`.
    #[must_use]
    pub fn cur(&self) -> PathBuf {
        self.dir.join("cur")
    }

    /// Removes `cur` and all in it, links removed, never followed.
    ///
    /// # Errors
    /// What the removal reports.
    pub fn clear(&self) -> Result<(), Error> {
        let cur = self.cur();
        match cur.symlink_metadata() {
            Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(()),
            Err(e) => Err(io_err(&cur)(e)),
            Ok(m) if m.is_dir() => fs::remove_dir_all(&cur).map_err(io_err(&cur)),
            Ok(_) => fs::remove_file(&cur).map_err(io_err(&cur)),
        }
    }

    /// Moves this turn's native Codex home outside the guest's `/session` bind.
    ///
    /// The destination is `<root>/native-state/<slot>/<tag>/home`; its ancestors match the dock root's owner and are
    /// private (root-owned in production). The rename stays on the same filesystem and never replaces an existing
    /// tag. It fences guest pathname lookups but cannot revoke open file descriptors. A failed durability sync after
    /// the rename reports the retained destination; it is never moved back automatically.
    ///
    /// # Errors
    /// The tag is unsafe, a source or hold directory is not a real directory, the destination already exists, or an
    /// IO operation fails. A failure after the rename names the retained path.
    pub fn detach_native(&self, tag: &str) -> Result<PathBuf, Error> {
        use std::os::unix::fs::MetadataExt as _;

        if !safe_component(tag) {
            return Err(Error::NativeTag(tag.to_owned()));
        }

        let dock_root = self
            .dir
            .parent()
            .ok_or_else(|| Error::Io(format!("{} has no root parent", self.dir.display())))?;
        let root = dock_root
            .parent()
            .ok_or_else(|| Error::Io(format!("{} has no dock root", self.dir.display())))?;
        real_dir(root)?;
        let dock_owner = real_dir(dock_root)?;
        let owner = (dock_owner.uid(), dock_owner.gid());
        let slot_name = self
            .dir
            .file_name()
            .and_then(|name| name.to_str())
            .ok_or_else(|| Error::Io(format!("{} has no slot name", self.dir.display())))?;
        if !safe_component(slot_name) {
            return Err(Error::Io(format!(
                "{} has an unsafe slot name",
                self.dir.display()
            )));
        }
        real_dir(&self.dir)?;
        let cur = self.cur();
        real_dir(&cur)?;
        let source_parent = cur.join("home");
        real_dir(&source_parent)?;
        let source = source_parent.join(".exec-pool-codex");
        real_dir(&source)?;

        let native_root = root.join("native-state");
        private_root_dir(&native_root, owner)?;
        let slot_dir = native_root.join(slot_name);
        private_root_dir(&slot_dir, owner)?;
        let hold = slot_dir.join(tag);
        new_private_root_dir(&hold, owner)?;
        let destination = hold.join("home");
        if let Err(error) = fs::rename(&source, &destination) {
            return match fs::remove_dir(&hold) {
                Ok(()) => Err(io_err(&destination)(error)),
                Err(cleanup) => Err(Error::Io(format!(
                    "rename to {} failed: {error}; empty hold directory {} could not be removed: {cleanup}",
                    destination.display(),
                    hold.display()
                ))),
            };
        }

        let durable = [
            fs::File::open(&hold),
            fs::File::open(&slot_dir),
            fs::File::open(&source_parent),
        ]
        .into_iter()
        .try_for_each(|directory| directory.and_then(|file| file.sync_all()));
        if let Err(error) = durable {
            return Err(Error::Io(format!(
                "native home retained at {} after rename, but directory sync failed: {error}",
                destination.display()
            )));
        }
        Ok(destination)
    }

    /// A turn's `cur`, after [`Dock::clear`]: root's 0711, its `home` and `work` empty and owned by `owner` (the slot
    /// home's uid and gid) 0700, and `transcript` beside them as [`DOCK_TRANSCRIPT`], root's and the owner's group's,
    /// 0640.
    ///
    /// # Errors
    /// What the removal or creating it reports.
    pub fn make(&self, (uid, gid): (u32, u32), transcript: Option<&[u8]>) -> Result<(), Error> {
        self.clear()?;
        let cur = self.cur();
        fs::DirBuilder::new()
            .mode(0o711)
            .create(&cur)
            .map_err(io_err(&cur))?;
        // DirBuilder's mode is masked by the umask
        fs::set_permissions(&cur, fs::Permissions::from_mode(0o711)).map_err(io_err(&cur))?;
        for sub in ["home", "work"] {
            let d = cur.join(sub);
            fs::DirBuilder::new()
                .mode(0o700)
                .create(&d)
                .map_err(io_err(&d))?;
            std::os::unix::fs::lchown(&d, Some(uid), Some(gid)).map_err(io_err(&d))?;
        }
        if let Some(bytes) = transcript {
            let path = cur.join("transcript.jsonl");
            fs::write(&path, bytes).map_err(io_err(&path))?;
            fs::set_permissions(&path, fs::Permissions::from_mode(0o640)).map_err(io_err(&path))?;
            std::os::unix::fs::lchown(&path, None, Some(gid)).map_err(io_err(&path))?;
        }
        Ok(())
    }
}

/// The host's slot home directory by device and inode; a reset makes a new directory, while the old one stays
/// allocated in the trash, so the pair changes.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct HomeId {
    pub dev: u64,
    pub ino: u64,
}

impl HomeId {
    /// # Errors
    /// The path cannot be read, or is a symlink or not a directory.
    pub fn of(path: &Path) -> io::Result<Self> {
        let m = path.symlink_metadata()?;
        if !m.is_dir() {
            return Err(io::Error::other(format!(
                "{} is not a directory",
                path.display()
            )));
        }
        Ok(Self {
            dev: m.dev(),
            ino: m.ino(),
        })
    }
}

/// Whether an attempt may start in a slot whose home is now `now`, given the home its last attempt ran in.
///
/// # Errors
/// [`Error::NotReset`] when the two are the same directory.
pub fn admit(last: Option<HomeId>, now: HomeId) -> Result<(), Error> {
    if last == Some(now) {
        Err(Error::NotReset)
    } else {
        Ok(())
    }
}

/// One attempt's directories in the guest, all absolute.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Workspace {
    root: String,
    dir: String,
}

impl Workspace {
    /// `guest_home/attempts/<hex of the attempt id>-<epoch>`: one path component whatever the id holds.
    ///
    /// # Errors
    /// An empty attempt id, or a guest home that is not absolute or ends in `/`.
    pub fn new(guest_home: &str, attempt_id: &str, lease_epoch: u64) -> Result<Self, Error> {
        if attempt_id.is_empty() {
            return Err(Error::AttemptId);
        }
        if !guest_home.starts_with('/') || guest_home.ends_with('/') || guest_home.contains('\0') {
            return Err(Error::Home(guest_home.to_owned()));
        }
        let root = format!("{guest_home}/{ROOT}");
        let mut dir = format!("{root}/");
        for b in attempt_id.bytes() {
            let _ = write!(dir, "{b:02x}");
        }
        let _ = write!(dir, "-{lease_epoch}");
        Ok(Self { root, dir })
    }

    #[must_use]
    pub fn dir(&self) -> &str {
        &self.dir
    }

    /// The attempt's HOME: its config, caches and agent state.
    #[must_use]
    pub fn home(&self) -> String {
        format!("{}/home", self.dir)
    }

    /// Where the task's repository is cloned.
    #[must_use]
    pub fn checkout(&self) -> String {
        format!("{}/work", self.dir)
    }

    /// Where a passed check's hand-off clones the task's branch bare and pushes from, beside the checkout, outside it.
    #[must_use]
    pub fn hand_off_dir(&self) -> String {
        format!("{}/hand-off.git", self.dir)
    }

    #[must_use]
    pub fn tmp(&self) -> String {
        format!("{}/tmp", self.dir)
    }

    /// What the attempt hands back; the only directory the host should stage artifacts from.
    #[must_use]
    pub fn out(&self) -> String {
        format!("{}/out", self.dir)
    }

    /// A session turn's guest commands that create the workspace's `tmp` and `out` only: its HOME and checkout are the
    /// attached tree's. The first fails when [`ROOT`] exists, as [`Workspace::create`]'s does.
    #[must_use]
    pub fn create_scratch(&self, mkdir: &str) -> [Vec<String>; 2] {
        let s = |v: &[&str]| v.iter().map(|&x| x.to_owned()).collect::<Vec<_>>();
        [
            s(&[mkdir, "-m", "0700", "--", &self.root]),
            s(&[
                mkdir,
                "-m",
                "0700",
                "--",
                &self.dir,
                &self.tmp(),
                &self.out(),
            ]),
        ]
    }

    /// `argv` run in a session turn: in `workdir` under [`SESSION_WORK`] with HOME [`SESSION_HOME`] and this
    /// workspace's TMPDIR, through `env`.
    ///
    /// # Errors
    /// An empty argv, or a command holding `=`.
    pub fn run_session(
        &self,
        env: &str,
        workdir: &RelPath,
        argv: &[String],
    ) -> Result<Vec<String>, Error> {
        let cmd = argv.first().ok_or_else(|| Error::Command(String::new()))?;
        if cmd.contains('=') {
            return Err(Error::Command(cmd.clone()));
        }
        let mut out = vec![
            env.to_owned(),
            "-C".to_owned(),
            format!("{SESSION_WORK}/{}", workdir.as_str()),
            "--".to_owned(),
            format!("HOME={SESSION_HOME}"),
            format!("TMPDIR={}", self.tmp()),
        ];
        out.extend(argv.iter().cloned());
        Ok(out)
    }

    /// The guest commands that create the workspace, run in order, stopping at the first that fails. The first fails
    /// when [`ROOT`] exists, so a home an attempt already used is refused before anything else is made in it; mkdir
    /// does not follow a symlink in a name's last component.
    #[must_use]
    pub fn create(&self, mkdir: &str) -> [Vec<String>; 2] {
        let s = |v: &[&str]| v.iter().map(|&x| x.to_owned()).collect::<Vec<_>>();
        [
            s(&[mkdir, "-m", "0700", "--", &self.root]),
            s(&[
                mkdir,
                "-m",
                "0700",
                "--",
                &self.dir,
                &self.home(),
                &self.checkout(),
                &self.tmp(),
                &self.out(),
            ]),
        ]
    }

    /// `argv` run in `workdir` under the checkout with this attempt's HOME and TMPDIR, through `env` (a store path).
    ///
    /// # Errors
    /// An empty argv, or a command holding `=`.
    pub fn run(&self, env: &str, workdir: &RelPath, argv: &[String]) -> Result<Vec<String>, Error> {
        let cmd = argv.first().ok_or_else(|| Error::Command(String::new()))?;
        if cmd.contains('=') {
            return Err(Error::Command(cmd.clone()));
        }
        let mut out = vec![
            env.to_owned(),
            "-C".to_owned(),
            format!("{}/{}", self.checkout(), workdir.as_str()),
            "--".to_owned(),
            format!("HOME={}", self.home()),
            format!("TMPDIR={}", self.tmp()),
        ];
        out.extend(argv.iter().cloned());
        Ok(out)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn dock_with_native(name: &str) -> Result<(PathBuf, Dock, PathBuf), Error> {
        let root =
            std::env::temp_dir().join(format!("exec-pool-detach-{}-{name}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        let dock = Dock::new(&root, "pool1");
        let home = dock.cur().join("home");
        fs::create_dir_all(&home).map_err(io_err(&home))?;
        let native = home.join(".exec-pool-codex");
        fs::DirBuilder::new()
            .mode(0o700)
            .create(&native)
            .map_err(io_err(&native))?;
        fs::write(native.join("state"), b"snapshot").map_err(io_err(&native))?;
        Ok((root, dock, native))
    }

    fn ws() -> Result<Workspace, Error> {
        Workspace::new("/home/lukas", "a/../b", 3)
    }

    #[test]
    fn a_turns_dock_is_made_empty_and_its_transcript_kept_from_the_guests_others()
    -> Result<(), Error> {
        let root = std::env::temp_dir().join(format!("exec-pool-dock-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        let d = Dock::new(&root, "pool1");
        fs::create_dir_all(root.join("dock/pool1")).map_err(io_err(&root))?;
        let me = fs::metadata(&root).map_err(io_err(&root))?;
        d.make((me.uid(), me.gid()), Some(b"{}\n"))?;
        fs::write(d.cur().join("work/left"), "x").map_err(io_err(&root))?;
        let mode = |p: &Path| {
            fs::metadata(p)
                .map(|m| m.permissions().mode() & 0o7777)
                .ok()
        };
        assert_eq!(mode(&d.cur()), Some(0o711));
        assert_eq!(mode(&d.cur().join("home")), Some(0o700));
        assert_eq!(mode(&d.cur().join("transcript.jsonl")), Some(0o640));
        d.make((me.uid(), me.gid()), None)?;
        assert!(!d.cur().join("work/left").exists() && !d.cur().join("transcript.jsonl").exists());
        d.clear()?;
        d.clear()?;
        assert!(!d.cur().exists());
        fs::remove_dir_all(&root).map_err(io_err(&root))
    }

    #[test]
    fn detached_native_home_is_private_outside_the_dock_and_survives_clear() -> Result<(), Error> {
        use std::os::unix::fs::MetadataExt as _;

        let (root, dock, source) = dock_with_native("detach")?;
        let before = fs::metadata(&source).map_err(io_err(&source))?;
        let detached = dock.detach_native("attempt-1")?;
        assert_eq!(detached, root.join("native-state/pool1/attempt-1/home"));
        assert!(!source.exists());
        assert_eq!(
            fs::read(detached.join("state")).map_err(io_err(&detached))?,
            b"snapshot"
        );
        let after = fs::metadata(&detached).map_err(io_err(&detached))?;
        assert_eq!(after.uid(), before.uid());
        assert_eq!(after.permissions().mode() & 0o7777, 0o700);
        let hold =
            fs::metadata(detached.parent().ok_or_else(|| {
                Error::Io("detached native home has no hold directory".to_owned())
            })?)
            .map_err(io_err(&detached))?;
        let dock_root = fs::metadata(root.join("dock")).map_err(io_err(&root))?;
        assert_eq!((hold.uid(), hold.gid()), (dock_root.uid(), dock_root.gid()));
        assert_eq!(hold.permissions().mode() & 0o7777, 0o700);

        dock.clear()?;
        fs::create_dir_all(&source).map_err(io_err(&source))?;
        fs::write(source.join("state"), b"replacement").map_err(io_err(&source))?;
        assert_eq!(
            fs::read(detached.join("state")).map_err(io_err(&detached))?,
            b"snapshot"
        );
        fs::remove_dir_all(&root).map_err(io_err(&root))
    }

    #[test]
    fn detach_rejects_existing_tags_and_unsafe_tags() -> Result<(), Error> {
        let (root, dock, _) = dock_with_native("tag")?;
        assert_eq!(
            dock.detach_native("../escape"),
            Err(Error::NativeTag("../escape".to_owned()))
        );
        let detached = dock.detach_native("attempt-2")?;
        let source = dock.cur().join("home/.exec-pool-codex");
        fs::create_dir_all(&source).map_err(io_err(&source))?;
        fs::write(source.join("state"), b"new turn").map_err(io_err(&source))?;
        assert!(dock.detach_native("attempt-2").is_err());
        assert_eq!(
            fs::read(source.join("state")).map_err(io_err(&source))?,
            b"new turn"
        );
        assert!(detached.join("state").exists());
        fs::remove_dir_all(&root).map_err(io_err(&root))
    }

    #[test]
    fn detach_rejects_symlink_sources_and_hold_directories() -> Result<(), Error> {
        let (root, dock, source) = dock_with_native("symlink-source")?;
        let target = root.join("target");
        fs::create_dir(&target).map_err(io_err(&target))?;
        fs::remove_dir_all(&source).map_err(io_err(&source))?;
        std::os::unix::fs::symlink(&target, &source).map_err(io_err(&source))?;
        assert!(dock.detach_native("source-link").is_err());
        fs::remove_dir_all(&root).map_err(io_err(&root))?;

        let (root, dock, _) = dock_with_native("symlink-hold")?;
        let native_root = root.join("native-state");
        let slot = native_root.join("pool1");
        fs::create_dir_all(&slot).map_err(io_err(&slot))?;
        fs::set_permissions(&native_root, fs::Permissions::from_mode(0o700))
            .map_err(io_err(&native_root))?;
        fs::set_permissions(&slot, fs::Permissions::from_mode(0o700)).map_err(io_err(&slot))?;
        let target = root.join("other-hold");
        fs::create_dir(&target).map_err(io_err(&target))?;
        let hold = slot.join("linked");
        std::os::unix::fs::symlink(&target, &hold).map_err(io_err(&hold))?;
        assert!(dock.detach_native("linked").is_err());
        fs::remove_dir_all(&root).map_err(io_err(&root))
    }

    #[test]
    fn detach_rejects_a_non_private_native_state_parent() -> Result<(), Error> {
        let (root, dock, _) = dock_with_native("private-parent")?;
        let native = root.join("native-state");
        fs::create_dir_all(&native).map_err(io_err(&native))?;
        fs::set_permissions(&native, fs::Permissions::from_mode(0o755)).map_err(io_err(&native))?;
        assert!(dock.detach_native("attempt-3").is_err());
        fs::remove_dir_all(&root).map_err(io_err(&root))
    }

    #[test]
    fn each_attempt_and_epoch_has_its_own_directory_under_the_root() -> Result<(), Error> {
        let w = ws()?;
        assert_eq!(w.dir(), "/home/lukas/attempts/612f2e2e2f62-3");
        assert_eq!(w.home(), "/home/lukas/attempts/612f2e2e2f62-3/home");
        assert_ne!(Workspace::new("/home/lukas", "a/../b", 4)?, w);
        assert_ne!(Workspace::new("/home/lukas", "a/../c", 3)?, w);
        Ok(())
    }

    #[test]
    fn refuses_an_empty_id_and_a_home_that_is_not_absolute() {
        assert_eq!(Workspace::new("/h", "", 1), Err(Error::AttemptId));
        for h in ["home", "/home/", ""] {
            assert_eq!(Workspace::new(h, "a", 1), Err(Error::Home(h.to_owned())));
        }
    }

    #[test]
    fn creation_makes_the_root_alone_first_and_everything_private() -> Result<(), Error> {
        let [root, rest] = ws()?.create("mkdir");
        assert_eq!(root, ["mkdir", "-m", "0700", "--", "/home/lukas/attempts"]);
        assert!(rest.iter().take(4).eq(root.iter().take(4)));
        assert_eq!(rest.len(), 9);
        assert!(
            rest.iter()
                .skip(4)
                .all(|d| d.starts_with("/home/lukas/attempts/612f2e2e2f62-3"))
        );
        Ok(())
    }

    #[test]
    fn the_command_runs_in_the_checkout_with_the_attempts_home_and_tmp()
    -> Result<(), Box<dyn std::error::Error>> {
        let w = ws()?;
        let workdir = RelPath::try_from("crates/x".to_owned())?;
        let argv = w.run("env", &workdir, &["cargo".to_owned(), "A=b".to_owned()])?;
        assert_eq!(
            argv,
            [
                "env",
                "-C",
                "/home/lukas/attempts/612f2e2e2f62-3/work/crates/x",
                "--",
                "HOME=/home/lukas/attempts/612f2e2e2f62-3/home",
                "TMPDIR=/home/lukas/attempts/612f2e2e2f62-3/tmp",
                "cargo",
                "A=b",
            ]
        );
        assert_eq!(
            w.run("env", &workdir, &[]),
            Err(Error::Command(String::new()))
        );
        assert_eq!(
            w.run("env", &workdir, &["X=1".to_owned()]),
            Err(Error::Command("X=1".to_owned()))
        );
        Ok(())
    }

    #[test]
    fn only_a_replaced_home_admits_the_next_attempt() -> io::Result<()> {
        let t = std::env::temp_dir().join(format!("exec-pool-ws-{}", std::process::id()));
        let (a, b) = (t.join("a"), t.join("b"));
        std::fs::create_dir_all(&a)?;
        std::fs::create_dir_all(&b)?;
        let first = HomeId::of(&a)?;
        assert_eq!(admit(None, first), Ok(()));
        assert_eq!(admit(Some(first), HomeId::of(&a)?), Err(Error::NotReset));
        // the reset's rename to the trash, then a new home where the old one was
        std::fs::rename(&a, t.join("trashed"))?;
        std::fs::rename(&b, &a)?;
        assert_eq!(admit(Some(first), HomeId::of(&a)?), Ok(()));
        std::os::unix::fs::symlink(t.join("trashed"), t.join("link"))?;
        assert!(HomeId::of(&t.join("link")).is_err());
        std::fs::remove_dir_all(&t)
    }
}
