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

export async function requireUserId(): Promise<string> {
  throw new Error("Sign-in requires workspace mode");
}

export async function headerIdentity(_userId?: string | null): Promise<null> {
  return null;
}

export const SESSION_RELOAD_SCRIPT = "";

export async function followProps<R extends OpenCoreFollowRef>(
  ref: R,
  back: string,
): Promise<R & { back: string; places: OpenCoreFollowPlace[] | null }> {
  return { ...ref, back, places: null };
}

export async function followTargets(
  _userId: string,
  _personIds: string[],
  _options?: unknown,
): Promise<Map<string, OpenCoreFollowPlace[]>> {
  return new Map();
}

export async function followTargetsOn(
  _client: unknown,
  _userId: string,
  _personIds: string[],
): Promise<Map<string, OpenCoreFollowPlace[]>> {
  return new Map();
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

export function committeePanelAsOf(_input: unknown): string | null {
  return null;
}

export function personPanelAsOf(_input: unknown): string | null {
  return null;
}

export function newestAsOf(..._values: (Date | string | null | undefined)[]): string | null {
  return null;
}

export function nationalMount(_asOf: string | null): unknown {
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
