"use client";
/* eslint-disable @typescript-eslint/no-unused-vars */

/**
 * Open-core client defaults for optional workspace/account UI (K-1241, decision 1007).
 *
 * Imports zero workspace, auth, AI, assistant, follow, or share modules.
 */
import type { ReactNode } from "react";

export function AssistantShell({ children }: { children: ReactNode; tilesUrl?: string | null }) {
  return <>{children}</>;
}

export function AskAboutButton(_props: { question: string; label?: string; small?: boolean }) {
  return null;
}

export function FollowButton(_props: Record<string, unknown>) {
  return null;
}

export function ShareButton(_props: Record<string, unknown>) {
  return null;
}

export function ShareAttribution() {
  return null;
}

export function HeaderCapsule(_props: { unread?: number; user?: string }) {
  return null;
}

export function AvatarMenu(_props: {
  avatarUrl?: string | null;
  name?: string | null;
  email?: string | null;
}) {
  return null;
}

export function NotOnAccountPages({ children }: { children: ReactNode; instead?: ReactNode }) {
  return <>{children}</>;
}

export function TrackButton(_props: Record<string, unknown>) {
  return null;
}

export type SavedKey = { provider: string; model: string; key: string };

export function useAssistantStore(): { signedIn: boolean } {
  return { signedIn: false };
}

export function askAiAbout(..._args: unknown[]): void {}

export function districtMapMount(..._args: unknown[]): unknown {
  return null;
}

export function trendMount(..._args: unknown[]): unknown {
  return null;
}

export function getKey(): SavedKey | null {
  return null;
}
