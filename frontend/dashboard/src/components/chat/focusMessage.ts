/** Puts the cursor into the message field, once it is in view. */
export function focusMessage(): void {
  window.setTimeout(() => document.querySelector<HTMLTextAreaElement>('textarea[aria-label="Message"]')?.focus());
}
