#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
# Build the real-weight numerical probe against a fixed ARM64 NCNN SDK.
set -euo pipefail

ROOT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
NCNN_CMAKE_DIR=${NCNN_CMAKE_DIR:?Set the fixed ARM64 SDK lib/cmake/ncnn directory}
NCNN_TOOLCHAIN_FILE=${NCNN_TOOLCHAIN_FILE:?Set the fixed NCNN ARM64 toolchain file}
NCNN_TARGET_LIB_DIR=${NCNN_TARGET_LIB_DIR:-"${ROOT_DIR}/GPU-SFTP/artifacts/ncnn-arm64/rootfs-ncnn/libs"}
TRAINED_PROBE_BUILD_DIR=${TRAINED_PROBE_BUILD_DIR:-"${ROOT_DIR}/build/trained-model-check"}
JOBS=${JOBS:-4}

test -f "${NCNN_CMAKE_DIR}/ncnnConfig.cmake"
test -f "${NCNN_TOOLCHAIN_FILE}"
cmake -S "${ROOT_DIR}/GPU-SFTP/tests/ncnn-bench" -B "${TRAINED_PROBE_BUILD_DIR}" \
    -DCMAKE_TOOLCHAIN_FILE="${NCNN_TOOLCHAIN_FILE}" \
    -Dncnn_DIR="${NCNN_CMAKE_DIR}" \
    -DNCNN_TARGET_LIB_DIR="${NCNN_TARGET_LIB_DIR}" \
    -DCMAKE_BUILD_TYPE=Release
cmake --build "${TRAINED_PROBE_BUILD_DIR}" -j"${JOBS}"
