import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { Check, ChevronDown, ChevronRight, ClipboardCopy, Copy, Globe, ListChecks, Loader2, RotateCw, ShieldCheck, Square, X } from 'lucide-react';
import type { ChatCard, ChatMessage, ChatSession, FailureItem, JobStep, Verdict } from '../../api/chatApi';
import type { BackgroundJob } from '../../api/jobsApi';
import { copyText } from '../copyText';
import { plainTitle } from '../testing/grouping';
import { testingPath } from '../testing/testingPaths';
import { Badge, Button, ResultBar, useToast, type BadgeTone } from '../ui';
import { AnswerScreens, type ScreenActions } from './AnswerScreens';
import { RichText } from './RichText';
import { useTyped } from './useTyped';

const VERDICTS: Record<Verdict, { label: string; tone: BadgeTone }> = {
  app: { label: 'Website is wrong', tone: 'red' },
  test: { label: 'Test is wrong', tone: 'blue' },
  blocked: { label: 'Something got in the way', tone: 'amber' },
  unclear: { label: 'Not certain', tone: 'neutral' },
};

/** Jobs that have a browser open. */
const WATCHABLE = /^(website_crawl|frontend_execution)$/;

const isActive = (job?: BackgroundJob) => job?.status === 'queued' || job?.status === 'running';

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`;

function JobSteps({ children }: { children: ReactNode }) {
  return <ol className="wt-card mt-2 max-h-72 space-y-1.5 overflow-y-auto rounded-xl border border-slate-200 bg-white px-4 py-3 text-[13px]">{children}</ol>;
}

/** What the agent does or did. While it goes on, the newest steps; afterwards all of them, folded up. */
function JobCard({ text, job, steps, done, onStop, onWatch }: { text: string; job?: BackgroundJob; steps: string[]; done: JobStep[]; onStop: (jobId: number) => void; onWatch: () => void }) {
  const active = isActive(job);
  const [open, setOpen] = useState<boolean | null>(null);
  const shown = open ?? active; // open while it goes on
  const foldable = active || done.length > 0;
  const Arrow = shown ? ChevronDown : ChevronRight;
  return (
    <div>
      <div className="flex items-center gap-2 text-sm">
        {active ? (
          <Loader2 className="h-4 w-4 shrink-0 animate-spin text-slate-500" aria-label="Working" />
        ) : (
          <Check className="h-4 w-4 shrink-0 text-slate-400" aria-label="Ended" />
        )}
        <button
          type="button"
          disabled={!foldable}
          aria-expanded={foldable ? shown : undefined}
          onClick={() => setOpen(!shown)}
          className={`flex min-w-0 items-center gap-1.5 text-left ${active ? 'text-slate-900' : 'text-slate-500'} ${foldable ? 'hover:text-slate-900' : ''}`}
        >
          <span className="min-w-0 truncate">{text}</span>
          {active && job && <span className="shrink-0 text-xs tabular-nums text-slate-500">{job.progress_percent}%</span>}
          {!active && done.length > 0 && <span className="shrink-0 text-xs text-slate-500">· {plural(done.length, 'step')}</span>}
          {foldable && <Arrow className="h-4 w-4 shrink-0" aria-hidden="true" />}
        </button>
        {active && job && (
          <span className="ml-auto flex shrink-0 items-center">
            {WATCHABLE.test(job.job_type) && (
              <button type="button" onClick={onWatch} className="flex items-center gap-1 rounded-lg px-2 py-1 text-xs font-medium text-slate-900 hover:bg-slate-100">
                <Globe className="h-3 w-3" aria-hidden="true" /> View Browser
              </button>
            )}
            <button type="button" onClick={() => onStop(job.id)} className="flex items-center gap-1 rounded-lg px-2 py-1 text-xs text-slate-600 hover:bg-slate-100">
              <Square className="h-3 w-3" aria-hidden="true" /> Stop
            </button>
          </span>
        )}
      </div>
      {shown && active && steps.length > 0 && (
        <JobSteps>
          {steps.slice(-6).map((step, i, all) => (
            <li key={`${i}-${step}`} className={`break-words ${i === all.length - 1 ? 'text-slate-900' : 'text-slate-500'}`}>
              {step}
            </li>
          ))}
        </JobSteps>
      )}
      {shown && !active && done.length > 0 && (
        <JobSteps>
          {done.map((step, i) => (
            <li key={i} className="flex items-start gap-2.5 text-slate-700">
              {step.state === 'ok' ? <Check className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-600" role="img" aria-label="Worked" /> : <X className="mt-0.5 h-3.5 w-3.5 shrink-0 text-red-600" role="img" aria-label="Did not work" />}
              <span className="min-w-0 break-words">{step.text}</span>
            </li>
          ))}
        </JobSteps>
      )}
    </div>
  );
}

function FailureRow({ item, projectId, onSend, busy }: { item: FailureItem; projectId: number | null; onSend: (text: string) => void; busy: boolean }) {
  const verdict = VERDICTS[item.verdict];
  const title = plainTitle(item.title);
  return (
    <li className="px-4 py-3.5 text-sm">
      <Badge tone={verdict.tone}>{verdict.label}</Badge>
      <p className="mt-1.5 font-medium text-slate-900">{title}</p>
      <p className="mt-0.5 text-slate-800">{item.cause}</p>
      <details className="mt-1.5 text-slate-600">
        <summary className="cursor-pointer text-xs text-slate-500 hover:text-slate-800">Why, and what to do</summary>
        <div className="mt-2 space-y-2">
          <p>{item.reason}</p>
          {item.fix && (
            <p>
              <span className="font-medium text-slate-900">What to do: </span>
              {item.fix}
            </p>
          )}
          {item.places && <code className="block break-all font-mono text-xs text-slate-700">{item.places}</code>}
          <p className="text-xs text-slate-500">{item.by_ai ? 'Judged by AI. Check it before you act on it.' : 'Judged by fixed rules, without AI.'}</p>
        </div>
      </details>
      <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs">
        {item.bug_id && (
          <Link className="font-medium text-blue-700 hover:underline" to={testingPath(item.module, 'bugs', { projectId, id: item.bug_id })}>
            Open bug report
          </Link>
        )}
        <Link className="font-medium text-blue-700 hover:underline" to={testingPath(item.module, 'execution', { projectId, id: item.run_id })}>
          Open run
        </Link>
        {item.verdict === 'test' && (
          <button
            type="button"
            disabled={busy}
            onClick={() =>
              onSend(`/plan ${item.module === 'backend' ? 'API test: ' : ''}Write the test "${title}" again. The old one was wrong: ${item.cause}`.slice(0, 1500))
            }
            className="font-medium text-blue-700 hover:underline disabled:opacity-50"
          >
            Write this test again
          </button>
        )}
      </div>
    </li>
  );
}

function FailuresCard({ card, projectId, onSend, busy }: { card: Extract<ChatCard, { type: 'failures' }>; projectId: number | null; onSend: (text: string) => void; busy: boolean }) {
  const { showToast } = useToast();
  const copy = async () => {
    try {
      await copyText(card.prompt);
      showToast({ title: 'Copied', message: 'Paste it into your coding assistant.', variant: 'success' });
    } catch {
      showToast({ title: 'Not copied', message: 'The browser does not allow copying here.', variant: 'error' });
    }
  };
  return (
    <div className="wt-card overflow-hidden rounded-xl border border-slate-200 bg-white">
      <ul className="divide-y divide-slate-100">
        {card.items.map((item) => (
          <FailureRow key={item.result_id} item={item} projectId={projectId} onSend={onSend} busy={busy} />
        ))}
      </ul>
      <div className="flex flex-wrap justify-end gap-2 border-t border-slate-100 px-4 py-3">
        {card.prompt && (
          <Button size="sm" variant="secondary" icon={<ClipboardCopy className="h-3.5 w-3.5" />} onClick={() => void copy()}>
            Copy Fix Prompt
          </Button>
        )}
        <Button size="sm" variant="secondary" disabled={busy} icon={<RotateCw className="h-3.5 w-3.5" />} onClick={() => onSend('/rerun')}>
          Rerun Failed
        </Button>
      </div>
    </div>
  );
}

export interface ChatThreadProps {
  session: ChatSession;
  /** What each job reported while this page was open. */
  steps: Record<number, string[]>;
  busy: boolean;
  onSend: (text: string) => void;
  onShow: (tab: 'exploration' | 'plan' | 'run') => void;
  onStop: (jobId: number) => void;
  /** What the forms and screens inside an answer need. */
  screens: ScreenActions;
  /** A message on its way to the server. */
  pending?: string | null;
}

function UserMessage({ children }: { children: ReactNode }) {
  return (
    <div className="ml-auto w-fit max-w-[85%] whitespace-pre-line break-words rounded-2xl rounded-br-md border border-slate-200 bg-white px-4 py-2.5 text-[15px] text-slate-900 shadow-xs">
      {children}
    </div>
  );
}

/** What the assistant says stands beside its picture. */
function FromAssistant({ children }: { children: ReactNode }) {
  return (
    <div className="group flex gap-3">
      <span className="wt-brand-mark mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-md bg-blue-600 text-white" aria-hidden="true">
        <ShieldCheck className="h-3.5 w-3.5" />
      </span>
      <div className="min-w-0 flex-1 space-y-2.5">{children}</div>
    </div>
  );
}

function CopyAnswer({ text, always }: { text: string; always: boolean }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try {
      await copyText(text);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      // Some browsers refuse; the text can still be marked by hand.
    }
  };
  return (
    <button
      type="button"
      aria-label={copied ? 'Copied' : 'Copy answer'}
      title={copied ? 'Copied' : 'Copy answer'}
      onClick={() => void copy()}
      className={`-ml-1 block rounded p-1 text-slate-400 transition-opacity hover:bg-slate-100 hover:text-slate-700 focus-visible:opacity-100 ${always ? '' : 'opacity-0 group-hover:opacity-100'}`}
    >
      {copied ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
    </button>
  );
}

function Message({ message, isLast, isNew, onGrow, onEnd, session, steps, busy, onSend, onShow, onStop, screens }: ChatThreadProps & { message: ChatMessage; isLast: boolean; isNew: boolean; onGrow: () => void; onEnd: () => void }) {
  const { text, card } = message;
  const shown = useTyped(text, isNew && message.role === 'assistant' && card?.type !== 'job', onGrow);
  // A form or list below the text comes with its end, and can be taller than the text was.
  const written = shown === text;
  useEffect(() => {
    if (written && isNew && isLast) onEnd();
  }, [written, isNew, isLast, onEnd]);
  if (message.role === 'user') return <UserMessage>{text}</UserMessage>;
  if (card?.type === 'job') {
    return (
      <div className="pl-9">
        <JobCard
          text={text}
          job={session.jobs.find((j) => j.id === card.job_id)}
          steps={steps[card.job_id] ?? []}
          done={card.steps ?? []}
          onStop={onStop}
          onWatch={() => onShow(card.job_type === 'website_crawl' ? 'exploration' : 'run')}
        />
      </div>
    );
  }
  if (shown !== text) {
    return (
      <FromAssistant>
        <RichText text={shown} />
      </FromAssistant>
    );
  }
  return (
    <FromAssistant>
      <RichText text={text} />
      {card?.type === 'plan' && (
        <div className="wt-card flex flex-wrap items-center gap-3 rounded-xl border border-slate-200 bg-white px-4 py-3 text-sm">
          <ListChecks className="h-4 w-4 shrink-0 text-slate-500" aria-hidden="true" />
          <span className="min-w-0 flex-1 text-slate-900">Saved {plural(card.count, 'new test')} to the plan</span>
          <Button size="sm" variant="secondary" onClick={() => onShow('plan')}>
            View Plan
          </Button>
        </div>
      )}
      {card?.type === 'run' && (
        <div className="wt-card flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 bg-white px-4 py-3">
          <ResultBar passed={card.passed} failed={card.failed} blocked={card.blocked} total={card.total} />
          <Button size="sm" variant="secondary" onClick={() => onShow('run')}>
            View Run
          </Button>
        </div>
      )}
      {card?.type === 'failures' && <FailuresCard card={card} projectId={session.project_id} onSend={onSend} busy={busy} />}
      {card?.type === 'code' && (
        <Link className="text-sm font-medium text-blue-700 hover:underline" to={`/code-analysis?project=${session.project_id}`}>
          See what I found in the code
        </Link>
      )}
      {card?.type === 'choices' && card.screens && card.screens.length > 0 && <AnswerScreens ids={card.screens} isLast={isLast} busy={busy} actions={screens} />}
      {card?.type === 'choices' && isLast && card.options.length > 0 && (
        <div className="flex flex-wrap gap-2">
          {card.options.map((o) => (
            <Button key={o.text} size="sm" variant="secondary" disabled={busy} onClick={() => onSend(o.text)}>
              {o.label}
            </Button>
          ))}
        </div>
      )}
      <CopyAnswer text={text} always={isLast} />
    </FromAssistant>
  );
}

function Typing() {
  return (
    <FromAssistant>
      <p role="status" aria-label="WebTester is writing" className="flex h-7 items-center gap-1">
        {[0, 150, 300].map((delay) => (
          <span key={delay} className="h-1.5 w-1.5 animate-bounce rounded-full bg-slate-400" style={{ animationDelay: `${delay}ms` }} />
        ))}
      </p>
    </FromAssistant>
  );
}

const NEAR_THE_END = 160;

export function ChatThread(props: ChatThreadProps) {
  const { session, pending = null } = props;
  const end = useRef<HTMLDivElement>(null);
  const count = session.messages.length;
  // Answers that were there when the page opened are not written again.
  const [newest] = useState(() => session.messages.at(-1)?.id ?? 0);
  useEffect(() => {
    end.current?.scrollIntoView?.({ block: 'end' });
  }, [count, session.thinking, pending]);
  /** Follows an answer that grows, unless the user has scrolled up to read. */
  const reading = useRef(false);
  const follow = useCallback(() => {
    const box = end.current?.closest('.overflow-y-auto');
    if (!box) return;
    reading.current = box.scrollHeight - box.scrollTop - box.clientHeight >= NEAR_THE_END;
    if (!reading.current) end.current?.scrollIntoView?.({ block: 'end' });
  }, []);
  const finish = useCallback(() => {
    if (!reading.current) end.current?.scrollIntoView?.({ block: 'end' });
    reading.current = false;
  }, []);

  return (
    <div role="log" aria-label="Conversation" className="space-y-5 px-5 py-6">
      {session.messages.map((m, i) => (
        <Message key={m.id} {...props} message={m} isLast={i === count - 1 && pending === null} isNew={m.id > newest} onGrow={follow} onEnd={finish} />
      ))}
      {pending !== null && <UserMessage>{pending}</UserMessage>}
      {(session.thinking || pending !== null) && <Typing />}
      <div ref={end} />
    </div>
  );
}
