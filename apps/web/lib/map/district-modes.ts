// The workspace district map's measures (K-239, decision 0315). A plain module, not part of
// components/map/WorkspaceDistrictMap.tsx: that file is "use client", and a server component that
// imports a value from it gets a client reference, not the array (K-270).
export const DISTRICT_MAP_MODES = ["sponsored", "gatekeeper", "with_us", "against_us"] as const;
export type DistrictMapMode = (typeof DISTRICT_MAP_MODES)[number];
