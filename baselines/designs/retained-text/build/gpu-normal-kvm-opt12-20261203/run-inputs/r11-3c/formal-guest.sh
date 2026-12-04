#!/bin/sh
set -u
stty -echo 2>/dev/null || true
. /root/normal-formal.env
for parameter in /sys/module/realm_gpu/parameters/bo_stats /sys/module/panthor_client/parameters/private_stats /sys/module/client_comm_vmshm/parameters/rpc_stats; do
    value=$(cat "$parameter") || exit 125
    echo "NORMAL_PROFILE parameter=$parameter value=$value"
    case "$value" in N|0) ;; *) exit 125 ;; esac
done
echo "NORMAL_CLEAR_REUSED_BO=$(cat /sys/module/realm_gpu/parameters/clear_reused_bo)"
seed=0
for word in $(cat /proc/cmdline); do
    case "$word" in gpu_smoke_seed=*) seed=${word#*=} ;; esac
done
export GPU_BENCH_CONTROL=stdio GPU_BENCH_BACKEND=panvk
export GPU_BENCH_SEED=$seed GPU_NATIVE_INPUT_SEED=$seed
export GPU_BENCH_WIDTH=$WIDTH GPU_BENCH_HEIGHT=$HEIGHT GPU_BENCH_CHANNELS=3
export GPU_BENCH_EXPECT_ELEMENTS=$ELEMENTS GPU_BENCH_REFERENCE_ONLY=0
export GPU_BENCH_CLASSIFICATION=1
if [ "$KIND" = model ]; then
    export LD_LIBRARY_PATH=/root/ncnn/libs
    export NCNN_VULKAN_DRIVER=/root/ncnn/libs/libvulkan_panfrost.so
    export GPU_BENCH_REFERENCE=/root/normal-reference-$seed.bin
    (
        /root/dual-model-bench /root/normal-model.param /root/normal-model.bin 5 "$ITERATIONS"
        echo "$?" >/tmp/model.rc
    ) 2>&1 | tee /tmp/model.log
    rc=$(cat /tmp/model.rc)
    echo "NORMAL_WORKER_RC=$rc"
    if grep -qE 'MESA: error|vkCreateDevice failed|DUAL_MODEL_RESULT=FAIL|private task failed|PRIVATE_BIND_ERROR|RPC timeout' /tmp/model.log; then
        rc=1
    fi
    if ! grep -q 'DUAL_MODEL_RESULT=PASS reference=CPU all_outputs=1' /tmp/model.log; then
        rc=1
    fi
elif [ "$KIND" = detection ]; then
    export LD_LIBRARY_PATH=/root/ncnn/libs
    export NCNN_VULKAN_DRIVER=/root/ncnn/libs/libvulkan_panfrost.so
    export MESA_SHADER_CACHE_DISABLE=true
    export GPU_BENCH_CONTROL=stdio GPU_BENCH_BACKEND=panvk GPU_BENCH_REFERENCE_ONLY=0
    export GPU_BENCH_WIDTH=640 GPU_BENCH_HEIGHT=640 GPU_BENCH_SEED=$seed
    export GPU_BENCH_FRAME_ROOT=/root/dual-assets GPU_BENCH_REFERENCE_ROOT=/root/dual-assets
    (
        /root/dual-assets/dual-yolo-sequence /root/dual-assets/yolov8n.ncnn.param /root/dual-assets/yolov8n.ncnn.bin 5 "$ITERATIONS"
        echo "$?" >/tmp/model.rc
    ) 2>&1 | tee /tmp/model.log
    rc=$(cat /tmp/model.rc)
    echo "NORMAL_WORKER_RC=$rc"
    if grep -qE 'MESA: error|vkCreateDevice failed|DUAL_SEQUENCE_RESULT=FAIL|private task failed|PRIVATE_BIND_ERROR|RPC timeout' /tmp/model.log; then
        rc=1
    fi
    if ! grep -q 'DUAL_SEQUENCE_RESULT=PASS raw_outputs=ALL cpu_nms=CHECKED' /tmp/model.log; then
        rc=1
    fi
else
    export LD_LIBRARY_PATH=/root/glmark2/libs
    glmark=/root/glmark2/bin/glmark2-es2-null-noop
    data=/root/glmark2/share/glmark2
    "$glmark" --validate --off-screen=1 --size 800x600 --data-path "$data" --frame-end finish >/tmp/validation.log 2>&1
    vrc=$?
    cat /tmp/validation.log
    successes=$(grep -c 'Validation: Success' /tmp/validation.log)
    failures=$(grep -c 'Validation: Failure' /tmp/validation.log)
    unknown=$(grep -c 'Validation: Unknown' /tmp/validation.log)
    failure_line=$(grep 'Validation: Failure' /tmp/validation.log)
    renderer=$(grep 'GL_RENDERER:' /tmp/validation.log)
    echo "NORMAL_VALIDATION success=$successes failure=$failures unknown=$unknown rc=$vrc"
    echo "GLMARK_VALIDATE_SUCCESS=$successes"
    echo "GLMARK_VALIDATE_FAILURE=$failures"
    echo "GLMARK_VALIDATE_UNKNOWN=$unknown"
    echo "GLMARK_RENDERER=$renderer"
    if [ "$vrc" -ne 0 ] || [ "$successes/$failures/$unknown" != 26/1/6 ] ||
       [ "$failure_line" != '[function] fragment-complexity=medium:fragment-steps=5: Validation: Failure' ]; then
        echo NORMAL_WORKLOAD_RC=1
        exit 1
    fi
    echo NORMAL_GRAPHICS_READY
    IFS= read -r command
    if [ "$command" != NORMAL_GRAPHICS_START ]; then exit 2; fi
    "$glmark" --off-screen=3 --size "${WIDTH}x${HEIGHT}" --data-path "$data" --frame-end finish >/tmp/benchmark.log 2>&1
    brc=$?
    cat /tmp/benchmark.log
    score_line=$(grep 'glmark2 Score:' /tmp/benchmark.log)
    set -- $score_line
    score=${3:-0}
    case "$score" in ''|*[!0-9]*) score=0 ;; esac
    scenes=$(grep -c 'FPS:' /tmp/benchmark.log)
    submit_errors=$(grep -c 'panfrost_batch_submit failed\|PANTHOR_BO_CREATE failed\|DRM_IOCTL_PANTHOR_VM_BIND failed\|MESA: error: export failed' /tmp/benchmark.log)
    renderer=$(grep 'GL_RENDERER:' /tmp/benchmark.log)
    echo "GLMARK_RENDERER=$renderer"
    echo "GLMARK_SIZE=${WIDTH}x${HEIGHT}"
    echo "GLMARK_SCORE=${score:-0}"
    echo "GLMARK_SCENES=$scenes"
    echo "GLMARK_SUBMIT_ERRORS=$submit_errors"
    rc=0
    if [ "$brc" -ne 0 ] || [ "$score" -le 0 ] || [ "$scenes" -ne 33 ] ||
       [ "$submit_errors" -ne 0 ] || ! grep -q 'Mali-G610' /tmp/benchmark.log; then
        rc=1
    fi
    echo "NORMAL_GRAPHICS_DONE rc=$rc"
fi
dmesg
echo "NORMAL_WORKLOAD_RC=$rc"
exit "$rc"
