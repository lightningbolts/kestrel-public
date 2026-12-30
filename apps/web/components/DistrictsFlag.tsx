"use client";

// Keeps the districts flag cookie in step with the district cookie for a reader who picked
// districts before the flag existed, or whose flag was cleared: Your legislators renders this
// with `on` true when it found districts and false when it did not (K-181, decision 0269). The
// flag holds only "1", so the skeleton of the page knows its width; never a district.
import { useEffect } from "react";
import { DISTRICTS_FLAG_COOKIE } from "@/lib/page-loading";

const YEAR = 60 * 60 * 24 * 365;

export function DistrictsFlag({ on }: { on: boolean }) {
  useEffect(() => {
    const has = document.cookie.split(";").some((c) => c.trim() === `${DISTRICTS_FLAG_COOKIE}=1`);
    if (has === on) return;
    const secure = window.location.protocol === "https:" ? "; secure" : "";
    document.cookie = on
      ? `${DISTRICTS_FLAG_COOKIE}=1; path=/; max-age=${YEAR}; samesite=lax${secure}`
      : `${DISTRICTS_FLAG_COOKIE}=; path=/; max-age=0; samesite=lax${secure}`;
  }, [on]);
  return null;
}
