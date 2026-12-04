"""Matched GEMM128 arrivals for two independent Client queues."""


GEMM_PROFILE = "ml-exp-gemm128-b1"


def gemm_arrival_cases():
    patterns = (
        ("warmup", 2, 0),
        ("low-rate", 12, 3000),
        ("burst", 12, 0),
        ("high-rate", 12, 250),
    )
    return [
        (name, [{"vm": i % 2, "profile": GEMM_PROFILE, "arrival_ms": i * interval}
                for i in range(count)])
        for name, count, interval in patterns
    ]
