"use client";
// A list's filters start open in the markup, so they work without scripts, and close once on a
// screen of 900 px or less. Until then the attribute is empty and bills.css hides the fields on a
// phone, so no frame shows them open (K-927).
import { useEffect, useState } from "react";

export function useFoldOnPhone() {
  const [fold, setFold] = useState<{ open: boolean; "data-fold-on-phone": string }>({ open: true, "data-fold-on-phone": "" });
  useEffect(() => {
    setFold({ open: !window.matchMedia("(max-width: 900px)").matches, "data-fold-on-phone": "set" });
  }, []);
  return fold;
}
