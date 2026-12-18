/** Turns the saved steps of a test into sentences that need no technical knowledge. */

type Step = Record<string, unknown>;

const text = (value: unknown): string =>
  typeof value === 'string' || typeof value === 'number' ? String(value).trim() : '';

const list = (value: unknown): unknown[] => (Array.isArray(value) ? value : []);

/** "staff_confirmation-password" or "filterRole" -> "staff confirmation password", "filter role" */
function words(name: string): string {
  return name
    .replace(/([a-z])([A-Z])/g, '$1 $2')
    .replace(/[_\-.[\]]+/g, ' ')
    .replace(/\s+(btn|input|field)$/i, '')
    .trim()
    .toLowerCase();
}

const TAG_NOUN: Record<string, string> = { button: 'button', a: 'link', select: 'list', textarea: 'field', input: 'field' };

/** A name for the element a selector points to, from whatever readable part it has. */
function fromSelector(selector: string): string {
  if (/^(body|html)$/i.test(selector)) return 'the page';
  // The last part of the path; spaces inside [...] and (...) do not separate parts.
  const last = selector.match(/(?:\[[^\]]*\]|\((?:"[^"]*"|'[^']*'|[^)"'])*\)|[^\s>])+/g)?.pop() ?? selector;
  const tag = /^[a-z][a-z0-9]*/i.exec(last)?.[0].toLowerCase() ?? '';
  const noun = TAG_NOUN[tag] ?? '';
  const named = (name: string) => `“${name}”${noun ? ` ${noun}` : ''}`;

  const shown = /(?:has-text|text-is)\(\s*["']?(.+?)["']?\s*\)/.exec(selector)?.[1] ?? /^text=["']?(.+?)["']?$/.exec(selector)?.[1];
  if (shown) return named(shown);
  const attributes = [...last.matchAll(/\[([^=\]]+?)[*^$~|]?=["']?([^"'\]]*)["']?\]/g)].map(
    ([, name, value]) => [name.replace(/\\/g, ''), value] as const,
  );
  const attribute = (pattern: RegExp) => attributes.find(([name]) => pattern.test(name))?.[1];
  const visible = attribute(/^(aria-label|placeholder|title|value)$/);
  if (visible) return named(visible.replace(/&raquo;|&laquo;/g, '').trim());
  const code = attribute(/^(name|id|data-test(-?id)?|data-cy|formcontrolname|(wire:|x-|ng-)model.*)$/);
  if (code) return named(words(code));
  const action = attribute(/^wire:click/);
  if (action) return named(words(action.replace(/\(.*$/, '')));
  const id = /#([\w-]+)/.exec(last)?.[1];
  if (id) return named(words(id));
  if (attribute(/^type$/) === 'submit') return 'the submit button';
  if (attribute(/^type$/) === 'password') return 'the password field';
  if (attribute(/^type$/) === 'email') return 'the email field';
  if (/^h[1-6]$/.test(tag)) return 'the heading';
  return noun ? `a ${noun} on the page` : 'an item on the page';
}

function target(step: Step): string {
  const described = text(step.target_description);
  if (described) return /^(the|a|an)\s/i.test(described) ? described : `the ${described}`;
  const name = [step.accessible_name, step.name, step.label, step.placeholder, step.text].map(text).find(Boolean);
  if (name) return `“${name}”`;
  const selector = text(step.selector) || text(step.test_id) || text(step.target);
  return selector ? fromSelector(selector) : 'an item on the page';
}

function typed(value: unknown): string {
  const raw = text(value);
  if (!raw) return 'nothing';
  if (raw === '{{AUTH_USERNAME}}') return 'the saved username';
  if (raw === '{{AUTH_PASSWORD}}') return 'the saved password';
  return `“${raw.replace(/\{\{UNIQUE\}\}/g, '(new number)')}”`;
}

function page(value: unknown): string {
  const url = text(value);
  return url === '/' ? 'the home page' : url ? `the page ${url}` : 'the page';
}

const capital = (sentence: string) => sentence.charAt(0).toUpperCase() + sentence.slice(1);

export function describeStep(step: Step): string {
  const action = text(step.action);
  const it = target(step);
  const expected = text(step.expected_text) || text(step.expected_pattern) || text(step.value);
  switch (action) {
    case 'navigate':
      return `Open ${page(step.url ?? step.target)}`;
    case 'click':
      return `Click ${it}`;
    case 'double_click':
      return `Double-click ${it}`;
    case 'fill':
    case 'type':
      return text(step.value) ? `Type ${typed(step.value)} in ${it}` : `Leave ${it} empty`;
    case 'clear':
      return `Clear ${it}`;
    case 'select':
    case 'select_option':
      return `Choose ${typed(step.value)} in ${it}`;
    case 'check':
      return `Tick ${it}`;
    case 'uncheck':
      return `Untick ${it}`;
    case 'toggle':
      return `Change ${it} (tick it, or untick it if it is ticked)`;
    case 'restore_value':
      return `Put back the old setting of ${it}`;
    case 'hover':
      return `Move the mouse over ${it}`;
    case 'focus':
      return `Click into ${it}`;
    case 'press':
      return `Press the ${text(step.value) || 'Enter'} key`;
    case 'scroll':
      return 'Scroll down the page';
    case 'wait_for_selector':
    case 'wait_for_element':
      return `Wait until ${it} appears`;
    case 'wait_for_url':
      return `Wait until ${page(step.url ?? step.expected_pattern)} opens`;
    case 'wait_for_text':
      return `Wait until the page shows ${typed(expected)}`;
    case 'upload_file':
      return `Upload a file in ${it}`;
    case 'download_file':
      return `Download the file from ${it}`;
    case 'handle_dialog':
      return step.dialog_action === 'dismiss' ? 'Press Cancel in the message box' : 'Press OK in the message box';
    case 'handle_popup':
      return `Open the new window from ${it}`;
    case 'switch_frame':
      return 'Go to the part of the page that is loaded from elsewhere';
    case 'screenshot':
      return 'Take a picture of the page';
    case 'assert_visible':
      return `Check that ${it} is shown`;
    case 'assert_hidden':
      return `Check that ${it} is not shown`;
    case 'assert_text':
      return `Check that ${it} shows ${typed(expected)}`;
    case 'assert_url':
      return `Check that you are on ${page(step.url ?? step.expected_pattern ?? step.value)}`;
    case 'assert_title':
      return `Check that the browser tab says ${typed(expected)}`;
    case 'assert_enabled':
      return `Check that ${it} can be used`;
    case 'assert_disabled':
      return `Check that ${it} cannot be used`;
    case 'assert_checked':
      return `Check that ${it} is ticked`;
    case 'assert_value':
      return `Check that ${it} still has this setting`;
    case 'assert_attribute':
      return `Check a setting of ${it}`;
    case 'assert_element_count':
      return `Check that ${it} appears ${text(step.expected_count)} time(s)`;
    case 'assert_http_response':
      return 'Check that the page loads without an error';
    case 'check_responsive':
      return 'Show the page at phone size and check that it fits';
    default:
      return text(step.description) || capital(words(action)) || 'Do the next step';
  }
}

const METHOD: Record<string, string> = {
  GET: 'Ask the server for', POST: 'Send new data to', PUT: 'Replace the data at', PATCH: 'Change the data at',
  DELETE: 'Delete the data at', HEAD: 'Check the address', OPTIONS: 'Ask what is allowed at',
};

function answer(code: unknown): string {
  const status = Number(code);
  const meaning =
    status >= 500 ? 'server error' : status === 401 || status === 403 ? 'not allowed' : status === 404 ? 'not found'
    : status >= 400 ? 'request refused' : status >= 300 ? 'sent to another page' : 'success';
  return `${meaning} (${text(code)})`;
}

/** The same for a backend test, which is one request and what the answer must be. */
export function describeRequest(request: Step = {}, assertions: Step = {}): string[] {
  const steps = [`${METHOD[text(request.method).toUpperCase()] ?? 'Send a request to'} ${text(request.path)}`];
  const body = request.body && typeof request.body === 'object' ? Object.keys(request.body) : [];
  if (body.length) steps.push(`Send these details: ${body.map(words).join(', ')}`);
  const codes = list(assertions.expected_status_codes);
  if (codes.length) steps.push(`Check that the answer is: ${codes.map(answer).join(' or ')}`);
  const keys = list(assertions.required_json_keys).map(text);
  if (keys.length) steps.push(`Check that the answer contains: ${keys.map(words).join(', ')}`);
  for (const part of list(assertions.body_contains)) steps.push(`Check that the answer contains “${text(part)}”`);
  if (assertions.expected_json) steps.push('Check that the answer has the expected values');
  const limit = Number(assertions.max_response_time_ms);
  if (limit) steps.push(`Check that the answer comes within ${limit / 1000} second(s)`);
  return steps;
}
