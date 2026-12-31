#!/usr/bin/env bash
# Build every tradebench binary whose compiler is on PATH. Others are skipped.
#
#   ./build.sh                 build everything available
#   ./build.sh gcc rust silk   build only these
#   ./build.sh memory-setup    build the extra C++ variants used by the
#                              memory-setup experiment (see RESULTS.md)
#
# Set GCC=g++-16 to choose a GCC. Add GCC_PORTABLE=1 when that GCC is newer than
# the system it will run on (as in the published run: Homebrew GCC 16 binaries in
# an Ubuntu 22.04 container). It links libstdc++ and libgcc statically.
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p {cpp,rust,silk,kova,blood}/bin

have() {
  command -v "$1" >/dev/null && return 0
  echo "skip: $1 not found on PATH"
  return 1
}

# build_cpp <name> <compiler> <flags>
build_cpp() {
  have "$2" || return 0
  echo "== C++ ($1)"
  "$2" $3 cpp/tradebench.cpp -o "cpp/bin/tradebench-$1"
  "$2" $3 cpp/tradebench_atomic.cpp -o "cpp/bin/tradebench-$1-atomic"
}

# build_cpp_memory_setup <name> <compiler> <flags>
build_cpp_memory_setup() {
  have "$2" || return 0
  echo "== C++ ($1) memory-setup variants"
  local out="cpp/bin/tradebench-$1-atomic"
  "$2" $3 -DTB_NO_HUGEPAGE cpp/tradebench_atomic.cpp -o "$out-no-hugepage"
  "$2" $3 -DTB_FILL_LINKS cpp/tradebench_atomic.cpp -o "$out-fill-links"
  "$2" $3 -DTB_NO_HUGEPAGE -DTB_FILL_LINKS cpp/tradebench_atomic.cpp -o "$out-both"
}

build_rust() {
  have cargo || return 0
  echo "== Rust"
  (cd rust && cargo build --release)
  cp rust/target/release/tradebench        rust/bin/tradebench-rust
  cp rust/target/release/tradebench_safe   rust/bin/tradebench-rust-safe
  cp rust/target/release/tradebench_atomic rust/bin/tradebench-rust-atomic
}

build_silk() {
  have silk || return 0
  echo "== Silk"
  (
    cd silk
    silk build --release --backend=llvm --progress=off
    cp .silk-cache/out/app bin/tradebench-silk
    silk -O2 --backend=llvm -fbounds-checks src/main_safe.silk -o bin/tradebench-silk-safe
    silk -O2 --backend=llvm src/main_atomic.silk -o bin/tradebench-silk-atomic
    silk -O2 --backend=llvm -fbounds-checks src/main_atomic_safe.silk -o bin/tradebench-silk-atomic-safe
  )
}

# build_kova_package <package dir> <binary name>
build_kova_package() {
  (cd "$1" && kova build --release --target=linux-x86_64 --no-cache)
  cp "$1/kova-out/release/tradebench" "kova/bin/$2"
}

build_kova() {
  have kova || return 0
  echo "== Kova"
  build_kova_package kova             tradebench-kova
  build_kova_package kova/safe        tradebench-kova-safe
  build_kova_package kova/atomic      tradebench-kova-atomic
  build_kova_package kova/atomic_safe tradebench-kova-atomic-safe
}

build_blood() {
  have blood || return 0
  echo "== Blood"
  (cd blood && blood build --release -o bin/tradebench-blood)
  (cd blood/atomic && blood build --release -o ../bin/tradebench-blood-atomic)
}

GCC="${GCC:-g++}"
GNU_FLAGS="-std=c++20 -O3"
GCC_FLAGS="$GNU_FLAGS"
if [ "${GCC_PORTABLE:-0}" = 1 ]; then
  GCC_FLAGS+=" -static-libstdc++ -static-libgcc cpp/gcc_glibc_compat.cpp"
  GCC_FLAGS+=" -Wl,--dynamic-linker=/lib64/ld-linux-x86-64.so.2"
fi
FTLC_FLAGS="-std=c++23 -O3"

targets=("$@")
[ ${#targets[@]} -eq 0 ] && targets=(gcc clang ftlc rust silk kova blood)

for target in "${targets[@]}"; do
  case "$target" in
    gcc)   build_cpp gcc   "$GCC"  "$GCC_FLAGS" ;;
    clang) build_cpp clang clang++ "$GNU_FLAGS" ;;
    ftlc)  build_cpp ftlc  ftlc    "$FTLC_FLAGS" ;;
    rust | silk | kova | blood) "build_$target" ;;
    memory-setup)
      build_cpp_memory_setup gcc   "$GCC"  "$GCC_FLAGS"
      build_cpp_memory_setup clang clang++ "$GNU_FLAGS"
      build_cpp_memory_setup ftlc  ftlc    "$FTLC_FLAGS"
      ;;
    *) echo "unknown target: $target" >&2; exit 2 ;;
  esac
done
