/* eslint-disable @typescript-eslint/no-unused-vars */
/**
 * Open-core server defaults for optional workspace/account integrations (K-1241, decision 1007).
 *
 * This module imports zero workspace, auth, billing, AI, assistant, follow, share, or MCP
 * modules. In the public open-core repository, `server.tsx` re-exports from here so the public
 * site builds and runs standalone with only the `core`, `ingest`, `ml`, and `os` schemas.
 */
import type { ReactNode } from "react";

export type OpenCoreFollowRef = { kind: string; target: string; name?: string };
export type OpenCoreFollowPlace = {
  slug: string;
  name?: string;
  canEdit: boolean;
  following: boolean;
};

export async function currentUserId(): Promise<string | null> {
  return null;
}

export async function requireUserId(_back?: string): Promise<string> {
  throw new Error("Sign-in requires workspace mode");
}

export type OpenCoreHeaderIdentity = {
  id: string;
  unread: number;
  avatarUrl?: string | null;
  name?: string | null;
  email?: string | null;
};

export async function headerIdentity(_userId?: string | null): Promise<OpenCoreHeaderIdentity | null> {
  return null;
}

export const SESSION_RELOAD_SCRIPT = "";

export async function followProps<R extends OpenCoreFollowRef>(
  ref: R,
  back: string,
): Promise<R & { back: string; places: OpenCoreFollowPlace[] | null }> {
  return { ...ref, back, places: null };
}

export type OpenCoreFollowTargets = Map<string, OpenCoreFollowPlace[]> & {
  workspaces: { slug: string; name?: string; canEdit: boolean; people: string[] }[];
};

export async function followTargets(
  _userId: string,
  _personIds: string[],
  _options?: unknown,
): Promise<OpenCoreFollowTargets> {
  return Object.assign(new Map<string, OpenCoreFollowPlace[]>(), { workspaces: [] });
}

export async function followTargetsOn(
  _client: unknown,
  _userId: string,
  _personIds: string[],
): Promise<OpenCoreFollowTargets> {
  return Object.assign(new Map<string, OpenCoreFollowPlace[]>(), { workspaces: [] });
}

export async function followPerson(_tx: unknown, _personId: string): Promise<string> {
  return "";
}

export function honorific(kind: string | null | undefined): string {
  if (kind === "upper") return "Sen.";
  if (kind === "lower") return "Rep.";
  return "";
}

export function targetsForPerson(
  _raw: unknown,
  _personId: string,
): OpenCoreFollowPlace[] {
  return [];
}

export function isAskable(_raw: string): boolean {
  return false;
}

export function previousWithText<V>(_versions: V[], _version: V): V | null {
  return null;
}

export function committeePanelAsOf(..._args: unknown[]): string | null {
  return null;
}

export function personPanelAsOf(..._args: unknown[]): string | null {
  return null;
}

export function newestAsOf(..._values: (Date | string | null | undefined)[]): string | null {
  return null;
}

export function nationalMount(..._args: unknown[]): unknown {
  return null;
}

export function dashboardMount(..._args: unknown[]): unknown {
  return null;
}

export function districtMapMount(..._args: unknown[]): unknown {
  return null;
}

export async function readMcpUsageToday(): Promise<null> {
  return null;
}

export function McpUsageSlot(_props: { usage: unknown }): ReactNode {
  return null;
}

export const WORKSPACE_ENABLED = false;

export function AskAiSection(_props: Record<string, unknown>): ReactNode {
  return null;
}

export const BLOCKED_FISCAL: readonly string[] = [];
export const BLOCKED_TESTIMONY: readonly string[] = [];
export const BLOCKED_TEXT_HOSTS: readonly string[] = [];
export function blockedTextUrl(_url: string): boolean {
  return false;
}

export const PUBLIC_BILL_LIMIT = 50;

export class LimitReached extends Error {
  constructor(message = "Limit reached") {
    super(message);
  }
}

export class ChooseFirst extends Error {
  constructor(message = "Choose a workspace first") {
    super(message);
  }
}

export class PositionsChangedError extends Error {
  constructor(message = "Positions changed") {
    super(message);
  }
}

export async function checkBillLimit(..._args: unknown[]): Promise<number> {
  return PUBLIC_BILL_LIMIT;
}

export async function ensureWorkspaceWatchlist(..._args: unknown[]): Promise<string> {
  throw new Error("Workspace mode required");
}

export async function inPersonalWorkspace<T>(_userId: string, _fn: (tx: never) => Promise<T>): Promise<T> {
  throw new Error("Workspace mode required");
}

export async function listById(..._args: unknown[]): Promise<{ id: string; clientId: string | null } | null> {
  return null;
}

export async function removeItems(..._args: unknown[]): Promise<number> {
  return 0;
}

export async function workspaceHolder(..._args: unknown[]): Promise<{ id: string; slug: string; name: string } | null> {
  return null;
}

export type OverlayNode = {
  bills: number;
  support: number;
  oppose: number;
  other: number;
  side: "support" | "oppose" | "mixed" | "neutral" | "none";
};

export type LawOverlay = {
  slug: string;
  name: string;
  nodes: Record<string, OverlayNode>;
  totalBills: number;
};

export type LawStepResult =
  | { status: "done" }
  | { status: "busy" }
  | { status: "cached" }
  | { status: "refused" }
  | { status: "failed"; kind: "key_rejected" | "provider_limited" | "provider_error" | "limit_reached" | "refused" | "unreadable" | "no_law" | "too_few" | "unauthorized" | "failed" | "stopped" };

export async function heldCodes(..._args: unknown[]): Promise<string[]> {
  return [];
}

export async function storedLaw(..._args: unknown[]): Promise<import("@/lib/topics/law/compare").StoredLaw | null> {
  return null;
}

export function PositionText(_props: Record<string, unknown>): ReactNode {
  return null;
}

export function MarkReviewedForm(_props: Record<string, unknown>): ReactNode {
  return null;
}

export function TrackButton(_props: Record<string, unknown>): ReactNode {
  return null;
}

export type OpenCoreTrackTarget = {
  slug: string;
  name?: string;
  canEdit: boolean;
  lists: { id: string; name: string; tracked: boolean }[];
};

export async function trackTargets(..._args: unknown[]): Promise<Map<string, OpenCoreTrackTarget[]>> {
  return new Map();
}

export async function trackTargetsOn(..._args: unknown[]): Promise<Map<string, OpenCoreTrackTarget[]>> {
  return new Map();
}

export function targetsForBill(_raw: unknown, _billId: string): OpenCoreTrackTarget[] {
  return [];
}

export async function trackBill(..._args: unknown[]): Promise<void> {}

export function withoutNames<T>(value: T): T {
  return value;
}

export async function recordPublicView(..._args: unknown[]): Promise<void> {}

export async function lawWorkspace(..._args: unknown[]): Promise<{ slug: string; name: string } | null> {
  return null;
}

export async function lawWorkspaceOn(..._args: unknown[]): Promise<{ slug: string; name: string } | null> {
  return null;
}

export async function lawOverlay(..._args: unknown[]): Promise<LawOverlay | null> {
  return null;
}

export async function workspaceItems(..._args: unknown[]): Promise<never[]> {
  return [];
}

export async function withReader(..._args: unknown[]): Promise<void> {}
