"use client";
// A circular user avatar: shows the profile picture (from Click OAuth or a custom Kestrel upload)
// with graceful fallback to initials if no photo is set or the external image fails to load.
import { useEffect, useState } from "react";

export function initialsOf(name: string | null | undefined, email: string | null | undefined): string {
  const clean = (name ?? "").trim();
  if (clean) {
    const parts = clean.split(/\s+/).filter(Boolean);
    if (parts.length >= 2) return `${parts[0]![0]}${parts[parts.length - 1]![0]}`.toUpperCase();
    return clean.slice(0, 2).toUpperCase();
  }
  const local = (email ?? "").split("@")[0]?.trim() ?? "";
  return local ? local.slice(0, 2).toUpperCase() : "?";
}

export function UserAvatar({
  src,
  name,
  email,
  size = 28,
  className,
}: {
  src?: string | null;
  name?: string | null;
  email?: string | null;
  size?: number;
  className?: string;
}) {
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    setFailed(false);
  }, [src]);

  const showImg = Boolean(src && !failed);
  const label = name?.trim() || email || "Account";
  return (
    <span
      className={className ? `u-avatar ${className}` : "u-avatar"}
      style={{ width: size, height: size, fontSize: Math.max(10, Math.round(size * 0.38)) }}
      aria-hidden={showImg ? undefined : "true"}
    >
      {showImg ? (
        // eslint-disable-next-line @next/next/no-img-element
        <img
          src={src!}
          alt={label}
          width={size}
          height={size}
          referrerPolicy="no-referrer"
          onError={() => setFailed(true)}
        />
      ) : (
        <span>{initialsOf(name, email)}</span>
      )}
    </span>
  );
}
