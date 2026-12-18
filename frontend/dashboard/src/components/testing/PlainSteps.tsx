import { Check, CircleAlert, Minus } from 'lucide-react';
import type { TestCaseRecord } from '../../api/testGeneration';
import { describeRequest, describeStep } from './describeTest';

function StepMark({ outcome }: { outcome: string }) {
  if (outcome === 'passed') return <Check role="img" aria-label="Worked" className="h-4 w-4 text-emerald-600" />;
  if (outcome === 'not_run') return <Minus role="img" aria-label="Not run" className="h-4 w-4 text-slate-400" />;
  return (
    <CircleAlert
      role="img"
      aria-label="Did not work"
      className={`h-4 w-4 ${outcome === 'failed' ? 'text-red-600' : 'text-amber-600'}`}
    />
  );
}

/** What a test does, as a numbered list anyone can read. The exact definition stays one click away. */
export function PlainSteps({
  testCase,
  outcomes = [],
  notes = [],
}: {
  testCase: Pick<TestCaseRecord, 'module_type' | 'structured_definition'>;
  /** How each step went, when the list belongs to a result. */
  outcomes?: string[];
  notes?: string[];
}) {
  const definition = testCase.structured_definition ?? {};
  const sentences =
    testCase.module_type === 'backend'
      ? describeRequest(definition.request, definition.assertions)
      : (definition.steps ?? []).map(describeStep);

  return (
    <div className="space-y-2">
      {sentences.length === 0 ? (
        <p className="text-slate-500">This test has no steps.</p>
      ) : (
        <ol className="max-h-96 list-decimal space-y-1.5 overflow-auto rounded-lg border border-slate-200 bg-slate-50 py-3 pl-8 pr-3 text-sm text-slate-800">
          {sentences.map((sentence, index) => (
            <li key={index}>
              <div className="flex items-start justify-between gap-2">
                <span>{sentence}</span>
                {outcomes[index] && (
                  <span className="mt-0.5 shrink-0">
                    <StepMark outcome={outcomes[index]} />
                  </span>
                )}
              </div>
              {notes[index] && <p className="text-xs text-slate-500">{notes[index]}</p>}
            </li>
          ))}
        </ol>
      )}
      <details className="text-xs text-slate-500">
        <summary className="cursor-pointer hover:text-slate-700">Show technical details</summary>
        <pre className="mt-2 max-h-72 overflow-auto rounded-lg border border-slate-200 bg-slate-50 p-3 font-mono text-[11px] text-slate-800">
          {JSON.stringify(definition, null, 2)}
        </pre>
      </details>
    </div>
  );
}
