/** Why a test did not pass: first in plain words, with the exact message one click away for developers. */
export function FailureText({ explanation, details }: { explanation?: string | null; details?: string | null }) {
  if (!explanation && !details) return null;
  const technical = details ? (
    <pre className="mt-1 max-h-60 overflow-auto whitespace-pre-wrap break-words rounded bg-slate-50 p-2 font-mono text-xs text-slate-600">
      {details}
    </pre>
  ) : null;
  if (!explanation) return technical;
  return (
    <div className="text-sm">
      <p className="text-slate-900">{explanation}</p>
      {technical && (
        <details className="mt-1">
          <summary className="cursor-pointer text-xs text-slate-500 hover:text-slate-700">Technical details</summary>
          {technical}
        </details>
      )}
    </div>
  );
}
