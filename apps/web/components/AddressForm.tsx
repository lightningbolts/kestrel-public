"use client";
// The address field (design spec section 9). The address is posted to a server action, never put
// in the URL. "Use my location" sends the device's point instead, for the PostGIS check alone
// (spec section 17, used when the Census Geocoder is down or cannot find the address).
import { useActionState, useRef, useState } from "react";
import Link from "next/link";
import { findAction, type FinderState } from "@/lib/actions/finder";
import { FINDER_COPY, SUGGEST_COPY } from "@/lib/finder-copy";
import { AddressCombobox } from "@/components/AddressCombobox";
import { FieldRow } from "@/components/FieldRow";

const START: FinderState = { error: null, askForLocation: false };

/**
 * `state`: the state the page is about (lower-case postal code). A line with no state or ZIP code
 * is looked up in it, and a match elsewhere is marked in the pick list.
 */
export function AddressForm({ back, label = "Your street address", state: pageState }: { back?: string; label?: string; state?: string }) {
  const [state, action, pending] = useActionState(findAction, START);
  // The pick list the reader dismissed, so Cancel hides it until the next lookup.
  const [dismissed, setDismissed] = useState<FinderState | null>(null);
  const [edited, setEdited] = useState<FinderState | null>(null);
  const choices = state.choices && dismissed !== state ? state.choices : null;
  const form = useRef<HTMLFormElement>(null);
  const lat = useRef<HTMLInputElement>(null);
  const lon = useRef<HTMLInputElement>(null);
  const [locError, setLocError] = useState<string | null>(null);
  // True while the browser is asking for the device's point.
  const [locating, setLocating] = useState(false);

  /**
   * Forget a shared point. A typed or picked address replaces it, so a new address never searches
   * the old location (decision 0396).
   */
  function clearPoint() {
    if (lat.current) lat.current.value = "";
    if (lon.current) lon.current.value = "";
  }

  function shareLocation() {
    setLocError(null);
    if (!("geolocation" in navigator)) {
      setLocError("This browser cannot share a location. Enter your street address instead.");
      return;
    }
    setLocating(true);
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        setLocating(false);
        lat.current!.value = String(pos.coords.latitude);
        lon.current!.value = String(pos.coords.longitude);
        form.current?.requestSubmit();
      },
      () => {
        setLocating(false);
        setLocError("The browser did not share a location. Type your address instead.");
      },
      { enableHighAccuracy: false, timeout: 10_000, maximumAge: 600_000 },
    );
  }

  return (
    <form
      ref={form}
      action={action}
      className="finder"
      noValidate
      onInput={(e) => {
        if ((e.target as HTMLInputElement).name === "address") {
          clearPoint();
          setEdited(state);
        }
      }}
    >
      <FieldRow
        label={label}
        htmlFor="address"
        button={
          <button className="btn primary" type="submit" disabled={pending}>
            {/* Both labels share one grid cell, so the button keeps its width while it looks up. */}
            <span className="label-swap">
              <span aria-hidden={pending}>Find my legislators</span>
              <span aria-hidden={!pending}>Looking up</span>
            </span>
          </button>
        }
      >
        {/* Suggestions as the reader types; a pick goes straight to the lookup (decision 0133). */}
        <AddressCombobox
          id="address"
          placeholder="600 4th Ave, Seattle, WA 98104"
          state={pageState ?? null}
          closeList={Boolean(choices)}
          onPick={() => {
            clearPoint();
            form.current?.requestSubmit();
          }}
        />
      </FieldRow>
      <input ref={lat} type="hidden" name="lat" />
      <input ref={lon} type="hidden" name="lon" />
      {back ? <input type="hidden" name="back" value={back} /> : null}
      {pageState ? <input type="hidden" name="state" value={pageState} /> : null}
      {choices ? (
        <fieldset className="geo-choices" disabled={pending}>
          <legend>{state.suggested ? FINDER_COPY.didYouMean : FINDER_COPY.choicesHeading}</legend>
          <ul>
            {choices.map((c) => (
              <li key={c.value ?? c.label}>
                <button type="submit" className="btn" name="pick" value={c.value ?? c.label}>
                  {c.label}
                  {c.tag ? <span className="geo-tag">{c.tag}</span> : null}
                </button>
              </li>
            ))}
          </ul>
          {state.more ? <p className="note">{FINDER_COPY.choicesMore}</p> : null}
          {state.suggested ? <p className="note">{SUGGEST_COPY.attribution}</p> : null}
          {/* Submits "cancel" without JavaScript; with it, hides the list without a round trip. */}
          <button
            type="submit"
            name="cancel"
            value="1"
            className="btn link"
            onClick={(e) => {
              e.preventDefault();
              setDismissed(state);
            }}
          >
            {FINDER_COPY.cancel}
          </button>
        </fieldset>
      ) : null}
      {state.error && edited !== state ? (
        <p className="error" role="alert" data-empty={state.error === FINDER_COPY.empty || undefined}>
          {state.error}
        </p>
      ) : null}
      {locError ? (
        <p className="error" role="alert">
          {locError}
        </p>
      ) : null}
      <p className="note location-actions">
        <span>{state.askForLocation ? null : `${FINDER_COPY.privacyNote} `}
        {state.askForLocation ? null : (
          <Link href="/reps#how-it-works">{FINDER_COPY.privacyLink}</Link>
        )}</span>
        <button type="button" className="btn link location-btn" onClick={shareLocation} disabled={pending || locating}>
          Use my location
        </button>
      </p>
    </form>
  );
}
