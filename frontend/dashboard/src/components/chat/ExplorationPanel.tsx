import { useEffect, useState } from 'react';
import { Link, useLocation } from 'react-router-dom';
import { Compass, Info, Loader2 } from 'lucide-react';
import { liveViewUrl, type ChatSession } from '../../api/chatApi';
import type { Project } from '../../api/projects';
import { shortAgo } from '../dateTime';
import { Button } from '../ui';
import { BrowserFrame, LiveBadge } from './BrowserFrame';
import { CodeNotes } from './CodeNotes';
import { placeAddress } from './places';
import { ExplorationNotes, useExplorationNotes } from './ExplorationNotes';

export interface ExplorationPanelProps {
  session: ChatSession | null;
  project: Project | null;
  /** Outside a conversation: the newest exploration. */
  lastJobId?: number | null;
  busy: boolean;
  onAsk: (command: string) => void;
  onAttachCode: () => void;
}

/** The page the crawler has open, about as it sees it, and everything it noted about the app. */
export function ExplorationPanel({ session, project, lastJobId = null, busy, onAsk, onAttachCode }: ExplorationPanelProps) {
  const { pathname } = useLocation();
  const jobId = session?.crawl_job_id ?? lastJobId;
  const job = session?.jobs.find((j) => j.id === jobId);
  const live = job?.status === 'running' || job?.status === 'queued';
  const [tick, setTick] = useState(0);
  const [pictureOf, setPictureOf] = useState<number | null>(null);
  const notes = useExplorationNotes(project?.id ?? null, `${live}|${session?.status}`);

  useEffect(() => {
    if (!live) return;
    const timer = window.setInterval(() => setTick((n) => n + 1), 1000);
    return () => window.clearInterval(timer);
  }, [live, jobId]);

  const state = live ? 'Exploring now' : notes ? `${notes.pages} page${notes.pages === 1 ? '' : 's'} opened · explored ${shortAgo(notes.explored_at)}` : 'Not opened yet';
  const hint = 'I open the website like a visitor and note what is there. Tests are written from these notes.';

  return (
    <div className="space-y-6">
      <div className="-mx-5 flex flex-wrap items-center gap-2 border-b border-slate-200 px-5 py-2.5 text-sm text-slate-600">
        <p className="flex min-w-0 flex-1 items-center gap-1.5">
          {state}
          <span title={hint} role="img" aria-label={hint}>
            <Info className="h-3.5 w-3.5 text-slate-400" />
          </span>
        </p>
        {notes && project && (
          <Link to={placeAddress(project.id, 'website', {}, pathname)} className="text-xs font-medium text-blue-700 hover:underline">
            All pages
          </Link>
        )}
        {notes && !live && (
          <Button size="sm" variant="secondary" disabled={busy} onClick={() => onAsk('/explore')}>
            Explore Again
          </Button>
        )}
      </div>

      {jobId ? (
        <BrowserFrame
          address={project?.base_url ?? ''}
          state={live ? <LiveBadge /> : 'Last page'}
          footer={
            <p className="flex items-center gap-2">
              <span className="min-w-0 flex-1 break-words">{job?.current_step ?? 'Exploration'}</span>
              {live && <Loader2 className="h-4 w-4 shrink-0 animate-spin" />}
            </p>
          }
        >
          {pictureOf !== jobId && (
            <p className="absolute inset-0 flex items-center justify-center text-sm text-slate-500">
              {live ? 'Opening the browser' : 'No picture of this exploration is kept.'}
            </p>
          )}
          <img
            key={jobId}
            src={liveViewUrl(jobId, tick)}
            alt="The page that was opened last"
            onLoad={() => setPictureOf(jobId)}
            // The next try comes with the next tick; until then the last picture stays.
            className={`h-full w-full object-cover object-top ${pictureOf === jobId ? '' : 'invisible'}`}
          />
        </BrowserFrame>
      ) : (
        !notes && (
          <div className="flex flex-col items-center rounded-xl border border-dashed border-slate-300 px-6 py-16 text-center">
            <Compass className="h-6 w-6 text-slate-400" aria-hidden="true" />
            <p className="mt-3 max-w-sm text-sm text-slate-500">I have not looked at the website yet. The browser shows here while I do, and my notes below it.</p>
            {project && (
              <Button size="sm" className="mt-4" disabled={busy} onClick={() => onAsk('/explore')}>
                Explore the Website
              </Button>
            )}
          </div>
        )
      )}

      {project && notes && <ExplorationNotes project={project} notes={notes} busy={busy} onExplain={() => onAsk('/setup')} />}
      {project && <CodeNotes projectId={project.id} changesWith={session?.status} onAdd={onAttachCode} />}
    </div>
  );
}
