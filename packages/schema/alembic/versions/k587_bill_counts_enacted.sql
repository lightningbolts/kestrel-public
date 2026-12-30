-- Each session's enacted bills, next to its bill count, for the /law hub and /dashboards (K-587).
alter table ml.bill_counts add column enacted integer not null default 0;
