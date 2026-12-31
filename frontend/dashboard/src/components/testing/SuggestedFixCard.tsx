import type { SuggestedFix } from '../../api/reportsApi';
import { Badge, Card, CardBody, CardHeader } from '../ui';

/** Added and removed lines of a suggested change. */
function DiffView({ diff }: { diff: string }) {
  return (
    <pre className="overflow-x-auto rounded-lg border border-slate-200 bg-slate-50 py-2 font-mono text-xs text-slate-800">
      {diff.split('\n').map((line, index) => {
        const color =
          line.startsWith('+') && !line.startsWith('+++')
            ? 'bg-emerald-50 text-emerald-800'
            : line.startsWith('-') && !line.startsWith('---')
              ? 'bg-red-50 text-red-800'
              : '';
        return (
          // The lines of one diff never change their order.
          <span key={index} className={`block px-3 ${color}`}>
            {line || ' '}
          </span>
        );
      })}
    </pre>
  );
}

/** What a developer can do about a bug. The tool only shows it and never changes the code. */
export function SuggestedFixCard({ fix }: { fix: SuggestedFix }) {
  return (
    <Card>
      <CardHeader
        title="Suggested fix"
        action={<Badge tone={fix.source === 'ai' ? 'blue' : 'neutral'}>{fix.source === 'ai' ? 'By AI' : 'By fixed rules'}</Badge>}
      />
      <CardBody className="space-y-4 text-sm">
        <p className="whitespace-pre-line text-slate-900">{fix.summary}</p>
        {fix.steps.length > 0 && (
          <ol className="list-decimal space-y-1 pl-5 text-slate-700">
            {fix.steps.map((step) => (
              <li key={step}>{step}</li>
            ))}
          </ol>
        )}
        {fix.places.length > 0 && (
          <div>
            <h4 className="mb-1 text-xs font-semibold text-slate-500">Where to look in the code</h4>
            <ul className="space-y-1">
              {fix.places.map((place) => (
                <li key={`${place.file}:${place.line}`} className="text-xs text-slate-600">
                  <code className="break-all font-mono text-slate-900">
                    {place.file}:{place.line}
                  </code>{' '}
                  · {place.reason}
                </li>
              ))}
            </ul>
          </div>
        )}
        {fix.change && (
          <div>
            <h4 className="mb-1 text-xs font-semibold text-slate-500">
              Possible change in {fix.change.file}, line {fix.change.line}
            </h4>
            <DiffView diff={fix.change.diff} />
            <p className="mt-1 text-xs text-slate-500">
              Written by AI and not tested. Read it before you use it, then run the test again.
            </p>
          </div>
        )}
      </CardBody>
    </Card>
  );
}
