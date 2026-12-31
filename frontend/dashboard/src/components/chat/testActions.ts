import { CheckCheck, Circle, Clock, Globe, Keyboard, MousePointerClick, type LucideIcon } from 'lucide-react';
import type { LiveStep } from '../../api/chatApi';
import type { TestResultRecord } from '../../api/executions';

export type StepState = 'passed' | 'failed' | 'error' | 'not_run' | 'now' | 'next';
export type Row = Record<string, unknown>;
export const rows = (value: unknown): Row[] => (Array.isArray(value) ? value.filter((v): v is Row => Boolean(v) && typeof v === 'object') : []);

export function kindOf(action: unknown): { icon: LucideIcon; label: string } {
  const name = String(action ?? '');
  if (name === 'navigate') return { icon: Globe, label: 'Navigate' };
  if (/^(assert_|check_responsive)/.test(name)) return { icon: CheckCheck, label: 'Check' };
  if (/^wait_/.test(name)) return { icon: Clock, label: 'Wait' };
  if (/^(fill|type|clear|press|select)/.test(name)) return { icon: Keyboard, label: 'Type' };
  if (/^(click|double_click|check|uncheck|toggle|hover)$/.test(name)) return { icon: MousePointerClick, label: 'Click' };
  return { icon: Circle, label: 'Step' };
}

/** A step that was done. Times are in seconds from the start of the recording. */
export interface Action {
  step: number;
  status: StepState;
  at: number | null;
  ms: number | null;
}

const breakdown = (result: TestResultRecord | null) => (result?.response_snapshot?.timing_breakdown ?? {}) as Row;

/** Whether the times of the steps were measured in the recording. In results of before 2027 only their length is known. */
export const isExact = (result: TestResultRecord | null) => typeof rows(breakdown(result).step_timings)[0]?.at_ms === 'number';

/** The steps that were done, from the running test or from its saved result. */
export function actionsOf(result: TestResultRecord | null, live: LiveStep | null): Action[] {
  if (live && !result) {
    const done: Action[] = live.log.map((a) => ({ step: a.step, status: a.status, at: a.at, ms: a.ms }));
    return live.step > done.length ? [...done, { step: live.step, status: 'now', at: null, ms: null }] : done;
  }
  const timing = rows(breakdown(result).step_timings);
  let sum = 0;
  return (result?.step_outcomes ?? []).flatMap((status, i) => {
    if (status === 'not_run') return [];
    const known = timing.find((t) => t.step === i + 1);
    const ms = Number(known?.duration_ms ?? 0);
    const began = typeof known?.at_ms === 'number' ? known.at_ms / 1000 : sum;
    sum += ms / 1000;
    return [{ step: i + 1, status: status as StepState, at: timing.length > 0 ? began : null, ms: timing.length > 0 ? ms : null }];
  });
}

export interface Segment {
  step: number;
  status: StepState;
  start: number;
  end: number;
  /** Where it is on the timeline, 0 to 1. A very short step still gets a place to click. */
  from: number;
  to: number;
}

const SMALLEST = 0.05;

/** Each step from its begin to the begin of the next. `duration` is the length of the video, when there is one. */
export function segmentsOf(actions: Action[], exact: boolean, duration: number | null): Segment[] {
  const known = actions.filter((a) => a.at !== null && a.ms !== null);
  if (known.length === 0) return [];
  const last = known[known.length - 1];
  const measured = Math.max(last.at! + last.ms! / 1000, 0.1);
  // Without measured times the steps are spread over the video.
  const scale = !exact && duration && duration > measured ? duration / measured : 1;
  const total = Math.max(measured * scale, exact && duration ? duration : 0);
  const parts = known.map((a, i) => {
    const start = a.at! * scale;
    return { step: a.step, status: a.status, start, end: Math.max(start, i + 1 < known.length ? known[i + 1].at! * scale : total) };
  });
  const weights = parts.map((p) => Math.max(p.end - p.start, total * SMALLEST));
  const sum = weights.reduce((a, b) => a + b, 0);
  let from = 0;
  return parts.map((p, i) => {
    const place = { ...p, from, to: from + weights[i] / sum };
    from = place.to;
    return place;
  });
}

/** Where a moment is on the timeline, 0 to 1. */
export function placeOf(seconds: number, segments: Segment[]): number {
  const s = [...segments].reverse().find((p) => seconds >= p.start) ?? segments[0];
  if (!s) return 0;
  const inside = s.end > s.start ? Math.min(1, Math.max(0, (seconds - s.start) / (s.end - s.start))) : 0;
  return s.from + inside * (s.to - s.from);
}

/** When requests were answered and messages were written, in seconds from the start of the recording. */
export function momentsOf(result: TestResultRecord | null): { network: number[]; console: number[] } {
  const times = (list: unknown) => rows(list).map((r) => Date.parse(String(r.timestamp ?? ''))).filter(Number.isFinite);
  const network = times(result?.response_snapshot?.captured_responses);
  const lines = times(result?.console_errors);
  const began = Date.parse(String(breakdown(result).started_at ?? ''));
  // Older results do not say when the recording began. The first answer is close to it.
  const zero = Number.isFinite(began) ? began : Math.min(...network, ...lines);
  const seconds = (list: number[]) => list.map((t) => Math.max(0, (t - zero) / 1000));
  return { network: seconds(network), console: seconds(lines) };
}
