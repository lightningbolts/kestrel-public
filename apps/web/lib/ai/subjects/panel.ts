// The panel's view of a non-bill subject (K-727, decision 0702): what a page passes about a person,
// committee, roll call, dashboard, trend, district map, or workspace, and the small pure helpers
// the browser needs to read and write that subject's preset. No server code here: the panel is a
// lazy browser chunk, and a page's own render reads nothing for it (rule 25).
//
// The bill registry stays separate (../presets.ts); a bill version keeps its own tasks, preset
// version, cache keys, and `?ai=` value byte for byte. These helpers only run for other kinds.
import {
  AI_AUDIENCES,
  AI_LANGUAGES,
  AI_LENGTHS,
  type AiAudience,
  type AiFormat,
  type AiLanguage,
  type AiLength,
  type AiSubjectTask,
} from "@kestrel/schema/ai";
import { AUDIENCES, FORMATS, LANGUAGES, LENGTHS } from "../presets";
import {
  parseSubjectId,
  parseSubjectPreset,
  SUBJECT_LENGTHS,
  SUBJECT_TASKS,
  tasksFor,
  type SubjectKind,
  type SubjectPreset,
} from "./presets";

/** One part a subject page offers, as the panel's part picker lists it (K-728). */
export type SubjectPart = {
  /** The part's id, after the subject base's "/" (a dashboard panel name, a district uuid). */
  value: string;
  label: string;
  /** The part's own as-of time, for the "data has changed since" line. */
  asOf?: string | null;
};

/** What a page passes to mount the panel about a public subject (K-727). */
export type SubjectMount = {
  kind: SubjectKind;
  /** The whole subject id, as the routes take it after the colon (a part after "/" included). */
  id: string;
  /** The page's own as-of time, for the "data has changed since" line. Never read for the panel. */
  asOf: string | null;
  /** A workspace subject's slug, the request's `ws`. */
  ws?: string;
  /**
   * The parts the page lets the panel name (K-728): a dashboard's panels, for "Explain one panel".
   * A part task appends its chosen part to the subject's base id.
   */
  parts?: SubjectPart[];
  /**
   * The one part a part-required task opens on when the page's id names only the subject (K-729):
   * the workspace dashboard's Opening panel is "pipeline". Other tasks strip it from the id.
   */
  part?: string;
};

/**
 * `mount` with `part` as its part, or with its part removed when `part` is null. The base id is
 * whatever the mount's own id has before its "/", so a district page keeps its map key (K-728).
 */
export function subjectAtPart(mount: SubjectMount, part: string | null): SubjectMount {
  const ref = parseSubjectId(mount.kind, mount.id);
  if (!ref) return mount;
  return { ...mount, id: part ? `${ref.base}/${part}` : ref.base };
}

/** The as-of time of one part, falling back to the mount's own (K-728). */
export function subjectPartAsOf(mount: SubjectMount, part: string | null): string | null {
  if (!part) return mount.asOf;
  return mount.parts?.find((p) => p.value === part)?.asOf ?? mount.asOf;
}

/** The query value of one subject preset: "person_profile.public.words_100.paragraph.en". */
export function subjectPresetParam(p: SubjectPreset): string {
  return [p.task, p.audience, p.length, p.format, p.language].join(".");
}

/**
 * The subject preset an `?ai=` value names for this subject, or null when it names none. `part`
 * is the part the reader has chosen for a part task (K-728), so "Explain one panel" parses even
 * though the page mounts the subject without a part.
 */
export function parseSubjectPresetParam(
  raw: string | null | undefined,
  mount: SubjectMount,
  part?: string | null,
): SubjectPreset | null {
  if (!raw) return null;
  const ref = parseSubjectId(mount.kind, mount.id);
  if (!ref) return null;
  const withPart = part ? { ...ref, id: `${ref.base}/${part}`, part } : ref;
  const parts = raw.split(".");
  if (parts.length !== 5) return null;
  const [task, audience, length, format, language] = parts as [string, string, string, string, string];
  return parseSubjectPreset(new URLSearchParams({ task, audience, length, format, language }), withPart);
}

/**
 * The tasks a mount offers (K-728): a task that reads one part is offered only when the mount
 * names a part or lists the parts the reader can name ("Explain one panel").
 */
export function subjectTasks(mount: SubjectMount): AiSubjectTask[] {
  const ref = parseSubjectId(mount.kind, mount.id);
  const hasPart = ref?.part != null || (mount.parts?.length ?? 0) > 0 || mount.part != null;
  return tasksFor(mount.kind).filter((t) => SUBJECT_TASKS[t].part !== "required" || hasPart);
}

/**
 * The mount with its part in the id (`base/part`), for a part-required task. No part leaves the
 * mount as it is. The workspace dashboard's "Explain one panel" uses this to open on "pipeline".
 */
export function withPart(mount: SubjectMount): SubjectMount {
  if (!mount.part) return mount;
  return { ...mount, id: `${mount.id.split("/")[0]!}/${mount.part}` };
}

/**
 * The subject id a preset asks about: a part-required task gets the mount's part ("pipeline" on the
 * workspace dashboard, K-729), and a whole-subject task gets the base id without one. The page's
 * mount may name only the base; the panel's own address, requests, and saved answer use this.
 *
 * K-728: a future mount whose id already carries a part (a national dashboard or district map)
 * would lose it for a whole-subject task, because this returns the base id. Today's part-free kinds
 * are pinned by a test; a page that passes a part for one of them must change this first.
 */
export function subjectForPreset(mount: SubjectMount, preset: SubjectPreset): SubjectMount {
  const base = mount.id.split("/")[0]!;
  if (SUBJECT_TASKS[preset.task].part === "required") {
    return mount.id === base ? withPart(mount) : mount;
  }
  return mount.id === base ? mount : { ...mount, id: base };
}

/** A task's formats, in the registry's order. */
export function subjectFormats(task: SubjectPreset["task"]): readonly AiFormat[] {
  return SUBJECT_TASKS[task].formats;
}

/** Whether a task offers a format: "Table of changes" only where a table fits (plan 3.2). */
export function subjectFormatAllowed(task: SubjectPreset["task"], format: AiFormat): boolean {
  return SUBJECT_TASKS[task].formats.includes(format);
}

/** The lengths every subject offers: the bill lengths without "Section by section". */
export const SUBJECT_PANEL_LENGTHS: readonly AiLength[] = AI_LENGTHS.filter((l) => SUBJECT_LENGTHS.includes(l));

/** The audience and language ids a subject reuses from the bill registry. */
export const SUBJECT_AUDIENCES: readonly AiAudience[] = AI_AUDIENCES;
export const SUBJECT_LANGUAGES: readonly AiLanguage[] = AI_LANGUAGES;

/**
 * The preset a subject mount opens on: the `?ai=` value when it fits the subject and its task, else
 * the reader's defaults (the bill preset K-702 writes) carried over value by value where the
 * subject offers them, else the kind's first task that fits whether the mount names a part
 * ("This district") or not ("Read this map"), with the usual bill fallbacks.
 */
export function startingSubjectPreset(
  mount: SubjectMount,
  defaults: { audience: AiAudience; length: AiLength; format: AiFormat; language: AiLanguage },
  raw: string | null | undefined,
  part?: string | null,
): SubjectPreset {
  // A part task needs the chosen part to parse; a whole-subject task parses without it.
  const fromAddress = parseSubjectPresetParam(raw, mount, part) ?? parseSubjectPresetParam(raw, mount);
  if (fromAddress) return fromAddress;
  const ref = parseSubjectId(mount.kind, mount.id);
  const hasPart = ref?.part != null;
  const task = tasksFor(mount.kind).find((t) => (SUBJECT_TASKS[t].part === "required") === hasPart) ?? tasksFor(mount.kind)[0]!;
  const length = SUBJECT_LENGTHS.includes(defaults.length) ? defaults.length : "words_100";
  const format = subjectFormatAllowed(task, defaults.format) ? defaults.format : SUBJECT_TASKS[task].formats[0]!;
  return {
    task,
    audience: SUBJECT_AUDIENCES.includes(defaults.audience) ? defaults.audience : "public",
    length,
    format,
    language: SUBJECT_LANGUAGES.includes(defaults.language) ? defaults.language : "en",
  };
}

/** The subject's answers address: GET /api/ai/outputs with `subject` (and `ws`). */
export function subjectOutputsUrl(mount: SubjectMount, preset: SubjectPreset): string {
  const q = new URLSearchParams({ subject: `${mount.kind}:${mount.id}`, ...preset });
  if (mount.ws) q.set("ws", mount.ws);
  return `/api/ai/outputs?${q.toString()}`;
}

/** The subject request body's subject and workspace fields, for generate/private/input. */
export function subjectParam(mount: SubjectMount): { subject: string; ws?: string } {
  return mount.ws ? { subject: `${mount.kind}:${mount.id}`, ws: mount.ws } : { subject: `${mount.kind}:${mount.id}` };
}

/** A subject kind's label in the usage table and the panel's words. */
// COPY: Neon writes these labels (K-727).
export const SUBJECT_KIND_LABELS: Record<SubjectKind, string> = {
  person: "Legislator",
  committee: "Committee",
  vote: "Roll call",
  dashboard: "Dashboard",
  trend: "Trend",
  district_map: "District map",
  ws_insights: "Workspace brief",
};

/** A subject task's label, from the registry (the owner-approved plan's names). */
export function subjectTaskLabel(task: SubjectPreset["task"]): string {
  return SUBJECT_TASKS[task].label;
}

/** The labels of the five choices in words, for the answer's details strip. */
export function subjectPresetWords(p: SubjectPreset): string {
  return [SUBJECT_TASKS[p.task].label, AUDIENCES[p.audience].label, LENGTHS[p.length].label, FORMATS[p.format].label, LANGUAGES[p.language].label].join(", ");
}
