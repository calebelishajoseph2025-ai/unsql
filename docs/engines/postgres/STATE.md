# PostgreSQL Verification State

- **Current Phase:** Complete — PostgreSQL Ready
- **Stress Cases:** 5 / 5 Verified Passed (PG-1, PG-2, PG-3, PG-4, PG-5 across fresh-seed runs and independent check oracles)
- **Edge Cases:** 584 / 584 Accounted For
  - **Passed:** 529
  - **Not Applicable:** 55 (cross-engine specific dialect cases in D, H, I, J, K, M, U)
  - **Failed:** 0
  - **Blocked:** 0
  - **Soft-failed:** 0
  - **Catalog Question:** 0
- **Target Container:** `unsql-test-postgres` (`postgres:16.8-alpine`), running on `127.0.0.1:5432`
- **Resource Limits:** 2 CPUs (`2000000000 NanoCPUs`), 1.5 GiB RAM (`1610612736 bytes`), isolated Docker volume, zero bind mounts
- **Roles:** Dedicated non-superuser test role (`rolsuper = False`) with isolated test database on loopback
- **Model:** `nvidia/nemotron-3-ultra-550b-a55b` (free trial tier, 30 RPM cap, concurrency 1, temperature 0.0)
- **Security Audit:** 0 real API key hits, 0 canary hits across all repository and evidence files
- **Git Tag Status:** `engine-postgres-verified` (tagged at commit `7572173`; verified complete)
- **Next Step:** Await owner instruction to designate the next engine.
