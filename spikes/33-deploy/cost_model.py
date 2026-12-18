"""Compute monthly hosting cost estimates for feat-033 Q2 (traceable arithmetic).

All rates come from official provider pricing pages checked 2026-12-17.
Run:
    uv run --no-sync python spikes/33-deploy/cost_model.py
"""

from __future__ import annotations

import json
from typing import Any

SECONDS_PER_MONTH = 30 * 24 * 3600  # 2,592,000 s (standard 30-day billing month)
HOURS_PER_MONTH = 30 * 24  # 720 h


def cloud_run_monthly(
    searches: int,
    avg_active_s: float,
    vcpu: float,
    gib: float,
    min_instances: int = 0,
    image_gib_compressed: float = 0.0,
) -> dict[str, Any]:
    """Tier 1 region (e.g. us-central1, europe-west1), request-based billing."""
    # Free tier (per billing account, monthly, Tier 1 equivalent)
    free_vcpu_s = 180_000.0
    free_gib_s = 360_000.0
    free_reqs = 2_000_000.0

    # Tier 1 overage rates (USD)
    rate_vcpu_active = 0.00002400
    rate_vcpu_idle = 0.00000250
    rate_gib = 0.00000250
    rate_req = 0.40 / 1_000_000

    active_time_s = searches * avg_active_s
    active_vcpu_s = active_time_s * vcpu
    active_gib_s = active_time_s * gib

    idle_time_s = max(0.0, min_instances * SECONDS_PER_MONTH - active_time_s) if min_instances else 0.0
    idle_vcpu_s = idle_time_s * vcpu
    idle_gib_s = idle_time_s * gib

    # Note: free tier covers active request-based usage; even if idle were excluded vs included,
    # compute both conservatively (free tier applied to active + total memory).
    # Conservative: idle min-instance vCPU billed directly; active vCPU gets free tier first.
    bill_active_vcpu_s = max(0.0, active_vcpu_s - free_vcpu_s)
    bill_gib_s = max(0.0, (active_gib_s + idle_gib_s) - free_gib_s)
    bill_reqs = max(0.0, searches - free_reqs)

    cost_vcpu_active = bill_active_vcpu_s * rate_vcpu_active
    cost_vcpu_idle = idle_vcpu_s * rate_vcpu_idle
    cost_gib = bill_gib_s * rate_gib
    cost_req = bill_reqs * rate_req

    # Artifact Registry: first 0.5 GiB-month free, then $0.10 / GiB-month.
    ar_bill_gib = max(0.0, image_gib_compressed - 0.5)
    cost_ar = ar_bill_gib * 0.10

    # Also record the stricter bound where idle memory is NOT covered by the 360k GiB-s free tier.
    bill_active_gib_only = max(0.0, active_gib_s - free_gib_s)
    total_no_idle_free_usd = (
        cost_vcpu_active
        + cost_vcpu_idle
        + (bill_active_gib_only + idle_gib_s) * rate_gib
        + cost_req
        + cost_ar
    )

    total = cost_vcpu_active + cost_vcpu_idle + cost_gib + cost_req + cost_ar
    return {
        "searches": searches,
        "vcpu": vcpu,
        "gib": gib,
        "min_instances": min_instances,
        "active_vcpu_s": round(active_vcpu_s, 1),
        "idle_vcpu_s": round(idle_vcpu_s, 1),
        "total_gib_s": round(active_gib_s + idle_gib_s, 1),
        "cost_vcpu_active_usd": round(cost_vcpu_active, 4),
        "cost_vcpu_idle_usd": round(cost_vcpu_idle, 4),
        "cost_gib_usd": round(cost_gib, 4),
        "cost_req_usd": round(cost_req, 4),
        "cost_artifact_registry_usd": round(cost_ar, 4),
        "total_usd": round(total, 2),
        "total_no_idle_mem_free_usd": round(total_no_idle_free_usd, 2),
    }


def cloudflare_containers_monthly(
    searches: int,
    avg_active_cpu_s_per_search: float,
    awake_s_per_month: float,
    vcpu: float,
    gib: float,
    disk_gb: float,
    include_base_plan: bool = True,
) -> dict[str, Any]:
    """Workers Paid plan ($5/mo) + Cloudflare Containers usage.

    Memory and disk are billed for provisioned capacity while awake; CPU is active CPU time only.
    Included with Workers Paid ($5/mo): 25 GiB-hours memory (90,000 GiB-s),
    375 vCPU-minutes active CPU (22,500 vCPU-s), 200 GB-hours disk (720,000 GB-s).
    """
    base_plan = 5.0 if include_base_plan else 0.0
    free_gib_s = 25 * 3600  # 90,000 GiB-s
    free_vcpu_s = 375 * 60  # 22,500 vCPU-s
    free_disk_s = 200 * 3600  # 720,000 GB-s

    rate_gib_s = 0.0000025
    rate_vcpu_s = 0.000020
    rate_disk_s = 0.00000007

    used_vcpu_s = searches * avg_active_cpu_s_per_search
    used_gib_s = awake_s_per_month * gib
    used_disk_s = awake_s_per_month * disk_gb

    cost_vcpu = max(0.0, used_vcpu_s - free_vcpu_s) * rate_vcpu_s
    cost_gib = max(0.0, used_gib_s - free_gib_s) * rate_gib_s
    cost_disk = max(0.0, used_disk_s - free_disk_s) * rate_disk_s

    return {
        "searches": searches,
        "awake_hours": round(awake_s_per_month / 3600, 2),
        "vcpu": vcpu,
        "gib": gib,
        "disk_gb": disk_gb,
        "used_vcpu_s": round(used_vcpu_s, 1),
        "used_gib_s": round(used_gib_s, 1),
        "used_disk_s": round(used_disk_s, 1),
        "base_plan_usd": base_plan,
        "cost_vcpu_usd": round(cost_vcpu, 4),
        "cost_gib_usd": round(cost_gib, 4),
        "cost_disk_usd": round(cost_disk, 4),
        "total_usd": round(base_plan + cost_vcpu + cost_gib + cost_disk, 2),
    }


def main() -> None:
    # Measured mean of 10 warm requests on Cloud Run (europe-west1, 1 vCPU/512Mi): 6.04 s
    # (p50 = 5.20 s; most time is waiting on OpenAI). Estimate ~0.5 vCPU-s active CPU per search.
    avg_req_s = 6.04
    avg_cpu_s = 0.5
    # Measured Artifact Registry single-image repository size: 221.341 MB (~0.2061 GiB).
    img_gib = 221_341_000 / (1024**3)

    scenarios: dict[str, Any] = {
        "assumptions": {
            "seconds_per_month": SECONDS_PER_MONTH,
            "avg_request_duration_s": avg_req_s,
            "avg_active_cpu_s_per_search": avg_cpu_s,
            "image_gib_compressed_measured": round(img_gib, 4),
            "note": (
                "Does not include OpenAI (~$0.00057/search warm measured = ~$0.57 at 1k, "
                "~$5.70 at 10k) or europe-west1 egress (~30 MB at 10k, <$0.01/mo). "
                "Azure Container Apps shares Cloud Run's 180k/360k/2M free grant (not modelled here)."
            ),
        },
        "cloud_run_1vcpu_512mib_scale0": {
            "1k": cloud_run_monthly(1_000, avg_req_s, 1.0, 0.5, 0, img_gib),
            "10k": cloud_run_monthly(10_000, avg_req_s, 1.0, 0.5, 0, img_gib),
        },
        "cloud_run_1vcpu_1gib_scale0": {
            "1k": cloud_run_monthly(1_000, avg_req_s, 1.0, 1.0, 0, img_gib),
            "10k": cloud_run_monthly(10_000, avg_req_s, 1.0, 1.0, 0, img_gib),
        },
        "cloud_run_1vcpu_512mib_min1": {
            "1k": cloud_run_monthly(1_000, avg_req_s, 1.0, 0.5, 1, img_gib),
            "10k": cloud_run_monthly(10_000, avg_req_s, 1.0, 0.5, 1, img_gib),
        },
        "cloud_run_1vcpu_1gib_min1": {
            "1k": cloud_run_monthly(1_000, avg_req_s, 1.0, 1.0, 1, img_gib),
            "10k": cloud_run_monthly(10_000, avg_req_s, 1.0, 1.0, 1, img_gib),
        },
        # Cloudflare Containers `basic` (0.25 vCPU, 1 GiB RAM, 4 GB disk).
        # With sleepAfter='1m', if each search arrives isolated (worst case): awake = 60 + avg_req_s.
        "cf_basic_sleep1m_isolated": {
            "1k": cloudflare_containers_monthly(1_000, avg_cpu_s, 1_000 * (60 + avg_req_s), 0.25, 1.0, 4.0),
            "10k": cloudflare_containers_monthly(10_000, avg_cpu_s, 10_000 * (60 + avg_req_s), 0.25, 1.0, 4.0),
        },
        # With sleepAfter='10s' (aggressive scale to zero): awake = 10 + avg_req_s.
        "cf_basic_sleep10s_isolated": {
            "1k": cloudflare_containers_monthly(1_000, avg_cpu_s, 1_000 * (10 + avg_req_s), 0.25, 1.0, 4.0),
            "10k": cloudflare_containers_monthly(10_000, avg_cpu_s, 10_000 * (10 + avg_req_s), 0.25, 1.0, 4.0),
        },
        # Always warm 24/7 (1 instance, basic):
        "cf_basic_always_warm": {
            "1k": cloudflare_containers_monthly(1_000, avg_cpu_s, SECONDS_PER_MONTH, 0.25, 1.0, 4.0),
            "10k": cloudflare_containers_monthly(10_000, avg_cpu_s, SECONDS_PER_MONTH, 0.25, 1.0, 4.0),
        },
        # Cloudflare Containers `standard-1` (0.5 vCPU, 4 GiB RAM, 8 GB disk):
        "cf_standard1_sleep1m_isolated": {
            "1k": cloudflare_containers_monthly(1_000, avg_cpu_s, 1_000 * (60 + avg_req_s), 0.5, 4.0, 8.0),
            "10k": cloudflare_containers_monthly(10_000, avg_cpu_s, 10_000 * (60 + avg_req_s), 0.5, 4.0, 8.0),
        },
        # Always warm 24/7 (standard-1):
        "cf_standard1_always_warm": {
            "1k": cloudflare_containers_monthly(1_000, avg_cpu_s, SECONDS_PER_MONTH, 0.5, 4.0, 8.0),
            "10k": cloudflare_containers_monthly(10_000, avg_cpu_s, SECONDS_PER_MONTH, 0.5, 4.0, 8.0),
        },
        # Daily job: 15 min/day upper bound (900 s * 30 = 27,000 s/mo) on 1 vCPU, 512 MiB
        "daily_job_cloud_run_1vcpu_512mib": {
            "monthly_vcpu_s": 27_000,
            "monthly_gib_s": 13_500,
            "fits_jobs_free_tier_240k_vcpu_450k_gib": True,
            "cost_usd": 0.0,
        },
        # Assumes 60.0 vCPU-s active CPU per 15-min run (1,800 vCPU-s/mo, estimated); shares account quota.
        "daily_job_cf_basic_15m_day": cloudflare_containers_monthly(
            30, 60.0, 30 * 900, 0.25, 1.0, 4.0, include_base_plan=False
        ),
    }
    print(json.dumps(scenarios, indent=2))


if __name__ == "__main__":
    main()
