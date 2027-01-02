#!/usr/bin/env bash
# Run in a clean build directory containing the verified source/ and zig/ trees.
set -euo pipefail
target=$1
version=$2
export HOME="$PWD/home" TMPDIR="$PWD/tmp" ZIG_GLOBAL_CACHE_DIR="$PWD/cache" ZIG_LOCAL_CACHE_DIR="$PWD/$target/cache"
export TMP="$TMPDIR" TEMP="$TMPDIR" XDG_CACHE_HOME="$ZIG_GLOBAL_CACHE_DIR"
unset SDKROOT MACOSX_DEPLOYMENT_TARGET CPATH CPLUS_INCLUDE_PATH C_INCLUDE_PATH LIBRARY_PATH
mkdir -p "$HOME" "$TMPDIR" "$target/tools"
export ZIG="$PWD/zig/zig"
flags="-ffile-prefix-map=$PWD=."
link=-s
options=()
arch=x86_64
case "$target" in
  osx-arm64)
    system=Darwin
    triple=aarch64-macos.13.3-none
    arch=arm64
    options+=("-DCMAKE_OSX_SYSROOT=$PWD/zig/lib/libc/darwin" -DGGML_ACCELERATE=OFF -DGGML_BLAS=OFF)
    if [[ $(uname -s) == Linux ]]; then
      options+=("-DCMAKE_INSTALL_NAME_TOOL=${3:?Give the path to llvm-install-name-tool}")
    fi ;;
  win-x64) system=Windows; triple=x86_64-windows-gnu ;;
  linux-x64) system=Linux; triple=x86_64-linux-musl; link="-static -s" ;;
  *) exit 1 ;;
esac

for tool in cc c++ ar ranlib rc; do
  compiler=""
  if [[ "$tool" == cc || "$tool" == c++ ]]; then compiler="-target $triple -mcpu=baseline"; fi
  printf '#!/bin/sh\nexec "$ZIG" %s %s "$@"\n' "$tool" "$compiler" > "$target/tools/$tool"
  chmod +x "$target/tools/$tool"
done
cxx="$flags"
if [[ "$arch" == x86_64 ]]; then
  # Clang 20 requires this encoding for explicitly targeted AVX512 functions.
  # The baseline stays x86-64. The upstream CPU checks select those functions.
  cxx+=" -mevex512"
  options+=(-DGGML_AVX=OFF -DGGML_SSE42=OFF -DGGML_FMA=OFF -DGGML_F16C=OFF -DGGML_AVX2=OFF -DGGML_BMI2=OFF)
fi
tools="$PWD/$target/tools"
cmake -S source -B "$target" -G "Unix Makefiles" \
  -DCMAKE_SYSTEM_NAME="$system" -DCMAKE_SYSTEM_PROCESSOR="$arch" \
  -DCMAKE_C_COMPILER="$tools/cc" -DCMAKE_CXX_COMPILER="$tools/c++" \
  -DCMAKE_AR="$tools/ar" -DCMAKE_RANLIB="$tools/ranlib" -DCMAKE_RC_COMPILER="$tools/rc" \
  -DCMAKE_C_FLAGS="$flags" -DCMAKE_CXX_FLAGS="$cxx" -DCMAKE_EXE_LINKER_FLAGS="$link" \
  -DCMAKE_BUILD_TYPE=Release -DCMAKE_DISABLE_FIND_PACKAGE_Git=ON \
  -DAUDIOCPP_VERSION="$version" -DAUDIOCPP_DEPLOYMENT_BUILD=ON -DAUDIOCPP_BUILD_NATIVE_MODEL_MANAGER=OFF \
  -DAUDIOCPP_MODEL_SET=custom -DAUDIOCPP_MODELS=demucs,dettato \
  -DENGINE_ENABLE_METAL=OFF -DENGINE_ENABLE_ANE=OFF -DENGINE_ENABLE_LLAMAFILE=OFF \
  -DENGINE_ENABLE_NATIVE_CPU=OFF -DENGINE_ENABLE_CPU_ALL_VARIANTS=OFF \
  -DENGINE_ENABLE_OPENMP=OFF -DGGML_OPENMP=OFF "${options[@]}"
cmake --build "$target" --parallel 6 --target audiocpp_cli
