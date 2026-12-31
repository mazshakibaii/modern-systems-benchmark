// wbolt list — minimal worktree lister benchmark.
// Discovers the main worktree + linked worktrees from .git metadata,
// prints: <branch> <short-sha> <files> <bytes> <path>
// Also supports `hash` mode which additionally FNV-1a hashes file contents.
#include <algorithm>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <string>
#include <vector>

namespace fs = std::filesystem;

struct Worktree {
    std::string branch;
    std::string sha;
    std::string path;
    std::string gitdir;
};

static std::string trim(std::string s) {
    while (!s.empty() && (s.back() == '\n' || s.back() == '\r' || s.back() == ' ')) s.pop_back();
    return s;
}

static std::string read_file(const fs::path& p) {
    std::ifstream in(p, std::ios::binary);
    if (!in) return {};
    return std::string((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
}

static fs::path find_root(fs::path p) {
    std::error_code ec;
    p = fs::absolute(p, ec);
    while (!p.empty()) {
        if (fs::exists(p / ".git", ec)) return p.lexically_normal();
        if (p == p.root_path()) break;
        p = p.parent_path();
    }
    return {};
}

static std::string resolve_head(const fs::path& gitdir) {
    std::string head = trim(read_file(gitdir / "HEAD"));
    fs::path common = gitdir;
    std::error_code ec;
    if (fs::exists(gitdir / "commondir", ec)) {
        common = fs::weakly_canonical(gitdir / trim(read_file(gitdir / "commondir")), ec);
    }
    std::string ref, sha;
    if (head.rfind("ref: ", 0) == 0) {
        ref = head.substr(5);
        sha = trim(read_file(common / ref));
        if (sha.empty()) {
            std::ifstream in(common / "packed-refs");
            std::string line;
            while (std::getline(in, line)) {
                if (line.size() > 41 && line[0] != '#' && line[0] != '^') {
                    std::string h = line.substr(0, 40);
                    std::string r = line.substr(41);
                    if (r == ref) { sha = h; break; }
                }
            }
        }
    } else {
        sha = head;
    }
    return ref + "\n" + sha;
}

static std::string short_branch(const std::string& ref) {
    const std::string p = "refs/heads/";
    return ref.rfind(p, 0) == 0 ? ref.substr(p.size()) : ref;
}

static uint64_t fnv1a(const std::string& data) {
    uint64_t h = 14695981039346656037ULL;
    for (unsigned char c : data) {
        h ^= c;
        h *= 1099511628211ULL;
    }
    return h;
}

struct Stats { uint64_t files = 0, bytes = 0, hash = 0; };

static void walk(const fs::path& dir, bool do_hash, Stats& st) {
    std::error_code ec;
    fs::directory_iterator it(dir, fs::directory_options::skip_permission_denied, ec), end;
    for (; it != end; it.increment(ec)) {
        if (ec) break;
        const fs::path& p = it->path();
        std::string name = p.filename().string();
        if (name == ".git") continue;
        fs::file_status s = it->symlink_status(ec);
        if (ec) continue;
        if (fs::is_directory(s)) {
            walk(p, do_hash, st);
        } else if (fs::is_regular_file(s)) {
            st.files++;
            auto sz = fs::file_size(p, ec);
            if (!ec) st.bytes += sz;
            if (do_hash) {
                std::string data = read_file(p);
                st.hash ^= fnv1a(data);
            }
        }
    }
}

int main(int argc, char** argv) {
    bool do_hash = false;
    const char* root_arg = ".";
    for (int i = 1; i < argc; i++) {
        if (std::strcmp(argv[i], "hash") == 0) do_hash = true;
        else if (std::strcmp(argv[i], "list") == 0) {}
        else root_arg = argv[i];
    }
    fs::path root = find_root(root_arg);
    if (root.empty()) { std::cerr << "not a git repo\n"; return 1; }

    std::vector<Worktree> wts;
    fs::path dotgit = root / ".git";
    fs::path gitdir = dotgit;
    if (fs::is_regular_file(dotgit)) gitdir = trim(read_file(dotgit)).substr(8);
    Worktree main_wt;
    main_wt.path = root.string();
    if (!main_wt.path.empty() && main_wt.path.back() == '/') main_wt.path.pop_back();
    main_wt.gitdir = gitdir.string();
    std::string h = resolve_head(gitdir);
    auto nl = h.find('\n');
    main_wt.branch = short_branch(nl == std::string::npos ? h : h.substr(0, nl));
    main_wt.sha = nl == std::string::npos ? "" : h.substr(nl + 1);
    wts.push_back(main_wt);

    std::error_code ec;
    fs::path wtmeta = gitdir / "worktrees";
    if (fs::exists(wtmeta, ec)) {
        for (auto& e : fs::directory_iterator(wtmeta, ec)) {
            fs::path gd = e.path();
            std::string gdfile = trim(read_file(gd / "gitdir"));
            if (gdfile.size() < 6 || gdfile.substr(gdfile.size() - 5) != "/.git") continue;
            Worktree w;
            w.path = gdfile.substr(0, gdfile.size() - 5);
            w.gitdir = gd.string();
            std::string hh = resolve_head(gd);
            auto n = hh.find('\n');
            w.branch = short_branch(n == std::string::npos ? hh : hh.substr(0, n));
            w.sha = n == std::string::npos ? "" : hh.substr(n + 1);
            wts.push_back(w);
        }
    }
    std::sort(wts.begin(), wts.end(), [](const Worktree& a, const Worktree& b) { return a.path < b.path; });

    uint64_t total_files = 0, total_bytes = 0, total_hash = 0;
    for (auto& w : wts) {
        Stats st;
        walk(w.path, do_hash, st);
        total_files += st.files;
        total_bytes += st.bytes;
        total_hash ^= st.hash;
        std::string short_sha = w.sha.size() >= 7 ? w.sha.substr(0, 7) : w.sha;
        std::string line = w.branch + " " + short_sha + " " + std::to_string(st.files) + " " +
                           std::to_string(st.bytes) + " " + w.path + "\n";
        std::fwrite(line.data(), 1, line.size(), stdout);
    }
    std::string summary = "worktrees=" + std::to_string(wts.size()) + " files=" + std::to_string(total_files) +
                          " bytes=" + std::to_string(total_bytes) + "\n";
    std::fwrite(summary.data(), 1, summary.size(), stdout);
    if (do_hash) {
        std::string hs = "hash=" + std::to_string(total_hash) + "\n";
        std::fwrite(hs.data(), 1, hs.size(), stdout);
    }
    return 0;
}
