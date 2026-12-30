-- Drop 100% leftmost-prefix duplicate index on core.bills (PERF-18).
drop index if exists core.bills_origin_chamber;
