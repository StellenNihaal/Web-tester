import { useEffect, useRef, useState, type KeyboardEvent, type ReactNode } from 'react';
import { ArrowUp, Plus, Square, X } from 'lucide-react';

export interface ComposerMenuItem {
  label: string;
  icon: ReactNode;
  onSelect: () => void;
}

const COMMANDS = [
  { name: '/setup', hint: 'Learn what the website is for and write a brief' },
  { name: '/plan', hint: 'Write tests, for example /plan expired coupons at checkout' },
  { name: '/run', hint: 'Run all approved tests' },
  { name: '/rerun', hint: 'Run the failed tests again' },
  { name: '/failures', hint: 'Say what went wrong' },
  { name: '/explore', hint: 'Look at the website again' },
  { name: '/help', hint: 'What you can ask' },
];

export interface ComposerProps {
  value: string;
  onChange: (value: string) => void;
  onSend: () => void;
  placeholder: string;
  /** Sending is not possible at the moment; typing is. */
  busy?: boolean;
  menu: ComposerMenuItem[];
  /** The commands need a project. */
  commands?: boolean;
  /** Files that go along with the message. */
  files?: { name: string; onRemove: () => void }[];
  autoFocus?: boolean;
  /** More controls beside + and /. */
  tools?: ReactNode;
  /** Stops the answer that is being written. The send button becomes the stop button. */
  onStop?: () => void;
}

/** The field for a message, with things to attach (+) and commands (/). */
export function Composer({ value, onChange, onSend, placeholder, busy = false, menu, commands = false, files = [], autoFocus = false, tools, onStop }: ComposerProps) {
  const field = useRef<HTMLTextAreaElement>(null);
  const box = useRef<HTMLDivElement>(null);
  const [menuOpen, setMenuOpen] = useState(false);
  const [picked, setPicked] = useState(0);

  const typedCommand = commands && /^\/\w*$/.test(value) ? value.toLowerCase() : null;
  const matching = typedCommand === null ? [] : COMMANDS.filter((c) => c.name.startsWith(typedCommand));
  const canSend = value.trim() !== '' && !busy;

  // The field grows with the text.
  useEffect(() => {
    const el = field.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${Math.min(el.scrollHeight, 220)}px`;
  }, [value]);

  useEffect(() => {
    if (!menuOpen) return;
    const close = (e: MouseEvent) => {
      if (!box.current?.contains(e.target as Node)) setMenuOpen(false);
    };
    document.addEventListener('mousedown', close);
    return () => document.removeEventListener('mousedown', close);
  }, [menuOpen]);

  const choose = (name: string) => {
    onChange(name === '/plan' ? '/plan ' : name);
    setPicked(0);
    field.current?.focus();
  };

  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Escape') setMenuOpen(false);
    const current = matching[picked] ?? matching[0];
    // A command typed in full is sent, not completed.
    if (current && current.name !== typedCommand) {
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        e.preventDefault();
        setPicked((matching.indexOf(current) + (e.key === 'ArrowDown' ? 1 : matching.length - 1)) % matching.length);
        return;
      }
      if (e.key === 'Enter' || e.key === 'Tab') {
        e.preventDefault();
        choose(current.name);
        return;
      }
    }
    // While an input method composes a character, Enter belongs to it.
    if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      if (canSend) onSend();
    }
  };

  return (
    <div ref={box} className="relative">
      {matching.length > 0 && (
        <ul aria-label="Commands" className="wt-popover absolute bottom-full left-0 z-20 mb-2 w-full max-w-md overflow-hidden rounded-xl border border-slate-200 bg-white py-1 shadow-xl">
          {matching.map((c, i) => (
            <li key={c.name}>
              <button
                type="button"
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => choose(c.name)}
                className={`flex w-full items-baseline gap-3 px-3.5 py-2 text-left text-sm hover:bg-slate-100 ${i === picked ? 'bg-slate-100' : ''}`}
              >
                <span className="w-20 shrink-0 font-medium text-slate-900">{c.name}</span>
                <span className="text-xs text-slate-500">{c.hint}</span>
              </button>
            </li>
          ))}
        </ul>
      )}

      <div className="wt-composer rounded-2xl border border-slate-200 bg-white px-4 pb-3 pt-3.5 shadow-sm transition-shadow focus-within:border-slate-300 focus-within:shadow-md">
        <textarea
          ref={field}
          rows={2}
          value={value}
          aria-label="Message"
          placeholder={placeholder}
          maxLength={4000}
          // The field is the point of the start page.
          autoFocus={autoFocus}
          onChange={(e) => {
            onChange(e.target.value);
            setPicked(0);
          }}
          onKeyDown={onKeyDown}
          style={{ background: 'transparent', border: 0, boxShadow: 'none', borderRadius: 0 }}
          className="block w-full resize-none p-0 text-[15px] text-slate-900 placeholder:text-slate-400 focus:outline-none"
        />
        {files.length > 0 && (
          <ul aria-label="Attached files" className="mt-2 flex flex-wrap gap-2">
            {files.map((f) => (
              <li key={f.name} className="flex max-w-full items-center gap-1.5 rounded-lg bg-slate-100 py-1 pl-2.5 pr-1 text-xs text-slate-700">
                <span className="truncate">{f.name}</span>
                <button type="button" aria-label={`Remove ${f.name}`} onClick={f.onRemove} className="rounded p-0.5 hover:bg-slate-200">
                  <X className="h-3 w-3" />
                </button>
              </li>
            ))}
          </ul>
        )}
        <div className="mt-2 flex items-center gap-1">
          <div className="relative">
            <button
              type="button"
              aria-label="Attach"
              aria-expanded={menuOpen}
              onClick={() => setMenuOpen((open) => !open)}
              className="rounded-lg p-1.5 text-slate-600 hover:bg-slate-100"
            >
              <Plus className="h-4.5 w-4.5" />
            </button>
            {menuOpen && (
              <ul className="wt-popover absolute bottom-full left-0 z-20 mb-2 w-64 overflow-hidden rounded-xl border border-slate-200 bg-white py-1 shadow-xl">
                {menu.map((item) => (
                  <li key={item.label}>
                    <button
                      type="button"
                      onClick={() => {
                        setMenuOpen(false);
                        item.onSelect();
                      }}
                      className="flex w-full items-center gap-2.5 px-3.5 py-2 text-left text-sm text-slate-700 hover:bg-slate-100"
                    >
                      {item.icon}
                      {item.label}
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>
          {commands && (
            <button
              type="button"
              aria-label="Show commands"
              onClick={() => choose('/')}
              className="rounded-lg px-2.5 py-1 text-sm text-slate-600 hover:bg-slate-100"
            >
              /
            </button>
          )}
          {tools}
          <span className={tools ? 'sr-only' : 'ml-auto text-xs text-slate-400 max-sm:sr-only'}>
            {commands ? '/ for commands' : 'Enter sends, Shift + Enter starts a new line'}
          </span>
          {onStop ? (
            <button
              type="button"
              aria-label="Stop the answer"
              title="Stop the answer"
              onClick={onStop}
              className={`${tools ? 'ml-auto' : 'ml-2 max-sm:ml-auto'} flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-slate-900 text-white transition-colors hover:bg-slate-700`}
            >
              <Square className="h-3 w-3 fill-current" />
            </button>
          ) : (
            <button
              type="button"
              aria-label="Send"
              disabled={!canSend}
              onClick={onSend}
              className={`${tools ? 'ml-auto' : 'ml-2 max-sm:ml-auto'} flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-slate-900 text-white transition-colors hover:bg-slate-700 disabled:cursor-not-allowed disabled:bg-slate-300`}
            >
              <ArrowUp className="h-4 w-4" />
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
