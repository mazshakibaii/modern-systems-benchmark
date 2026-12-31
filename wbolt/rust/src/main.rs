// wbolt list — minimal worktree lister benchmark (Rust std only).
// Same benchmark spec as bench/cpp/wbolt.cpp and bench/blood/main.blood.
use std::env;
use std::fs;
use std::io::{self, Write};
use std::path::{Path, PathBuf};

#[derive(Default, Clone, Copy)]
struct Stats {
    files: u64,
    bytes: u64,
    hash: u64,
}

struct Worktree {
    branch: String,
    sha: String,
    path: String,
}

fn read_or_empty(path: &Path) -> String {
    fs::read_to_string(path).unwrap_or_default()
}

fn find_root(start: &str) -> PathBuf {
    let mut p = fs::canonicalize(start).unwrap_or_else(|_| PathBuf::from(start));
    loop {
        if p.join(".git").exists() {
            return p;
        }
        match p.parent() {
            Some(parent) if parent != p => p = parent.to_path_buf(),
            _ => return PathBuf::new(),
        }
    }
}

fn resolve_head(gitdir: &Path) -> (String, String) {
    let head = read_or_empty(&gitdir.join("HEAD")).trim().to_string();
    let common: PathBuf = if gitdir.join("commondir").exists() {
        let rel = read_or_empty(&gitdir.join("commondir")).trim().to_string();
        fs::canonicalize(gitdir.join(rel)).unwrap_or_else(|_| gitdir.to_path_buf())
    } else {
        gitdir.to_path_buf()
    };
    if let Some(refname) = head.strip_prefix("ref: ") {
        let refname = refname.to_string();
        let mut sha = read_or_empty(&common.join(&refname)).trim().to_string();
        if sha.is_empty() {
            let packed = read_or_empty(&common.join("packed-refs"));
            for line in packed.lines() {
                if line.starts_with('#') || line.starts_with('^') {
                    continue;
                }
                let mut parts = line.split_whitespace();
                if let (Some(h), Some(r)) = (parts.next(), parts.next()) {
                    if r == refname {
                        sha = h.to_string();
                        break;
                    }
                }
            }
        }
        return (refname, sha);
    }
    ("detached".to_string(), head)
}

fn short_branch(refname: &str) -> String {
    refname.strip_prefix("refs/heads/").unwrap_or(refname).to_string()
}

fn fnv1a(data: &[u8]) -> u64 {
    let mut h: u64 = 14695981039346656037;
    for &b in data {
        h ^= b as u64;
        h = h.wrapping_mul(1099511628211);
    }
    h
}

fn walk(dir: &Path, do_hash: bool) -> Stats {
    let mut total = Stats::default();
    let entries = match fs::read_dir(dir) {
        Ok(rd) => rd,
        Err(_) => return total,
    };
    for entry in entries.flatten() {
        let name = entry.file_name();
        if name == ".git" {
            continue;
        }
        let child = entry.path();
        let ft = match entry.file_type() {
            Ok(ft) => ft,
            Err(_) => continue,
        };
        if ft.is_dir() {
            let sub = walk(&child, do_hash);
            total.files += sub.files;
            total.bytes += sub.bytes;
            total.hash ^= sub.hash;
        } else if ft.is_file() {
            let len = match entry.metadata() {
                Ok(m) => m.len(),
                Err(_) => continue,
            };
            total.files += 1;
            total.bytes += len;
            if do_hash {
                match fs::read(&child) {
                    Ok(data) => total.hash ^= fnv1a(&data),
                    Err(_) => continue,
                }
            }
        }
    }
    total
}

fn main() {
    let args: Vec<String> = env::args().collect();
    let do_hash = args.iter().any(|a| a == "hash");
    let root_arg = args
        .iter()
        .skip(1)
        .find(|a| a.as_str() != "list" && a.as_str() != "hash")
        .map(String::as_str)
        .unwrap_or(".");
    let root = find_root(root_arg);
    if root.as_os_str().is_empty() {
        let _ = writeln!(io::stderr(), "not a git repo");
        std::process::exit(1);
    }
    let dotgit = root.join(".git");
    let dotgit_is_file = fs::metadata(&dotgit).map(|m| m.is_file()).unwrap_or(false);
    let gitdir: PathBuf = if dotgit_is_file {
        let raw = read_or_empty(&dotgit);
        let trimmed = raw.trim();
        if let Some(rest) = trimmed.strip_prefix("gitdir: ") {
            PathBuf::from(rest)
        } else {
            PathBuf::from(trimmed)
        }
    } else {
        dotgit.clone()
    };

    let mut wts: Vec<Worktree> = Vec::new();
    let (branch, sha) = resolve_head(&gitdir);
    wts.push(Worktree {
        branch: short_branch(&branch),
        sha,
        path: root.to_string_lossy().into_owned(),
    });

    let wtmeta = gitdir.join("worktrees");
    if let Ok(entries) = fs::read_dir(&wtmeta) {
        for entry in entries.flatten() {
            let gd = entry.path();
            let gdfile = read_or_empty(&gd.join("gitdir"));
            let trimmed = gdfile.trim();
            if let Some(path) = trimmed.strip_suffix("/.git") {
                let (branch, sha) = resolve_head(&gd);
                wts.push(Worktree {
                    branch: short_branch(&branch),
                    sha,
                    path: path.to_string(),
                });
            }
        }
    }
    wts.sort_by(|a, b| a.path.cmp(&b.path));

    let stdout = io::stdout();
    let mut out = io::BufWriter::new(stdout.lock());
    let mut total_files = 0u64;
    let mut total_bytes = 0u64;
    let mut total_hash = 0u64;
    for w in &wts {
        let st = walk(Path::new(&w.path), do_hash);
        total_files += st.files;
        total_bytes += st.bytes;
        total_hash ^= st.hash;
        let short_sha = if w.sha.len() >= 7 { &w.sha[..7] } else { &w.sha };
        let _ = writeln!(out, "{} {} {} {} {}", w.branch, short_sha, st.files, st.bytes, w.path);
    }
    let _ = writeln!(
        out,
        "worktrees={} files={} bytes={}",
        wts.len(),
        total_files,
        total_bytes
    );
    if do_hash {
        let _ = writeln!(out, "hash={}", total_hash);
    }
}
