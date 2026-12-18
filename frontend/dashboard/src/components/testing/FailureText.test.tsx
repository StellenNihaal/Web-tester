import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { FailureText } from './FailureText';

describe('FailureText', () => {
  it('shows the plain reason and keeps the exact message folded away', () => {
    const { container } = render(<FailureText explanation="The page took too long to open." details="Timeout 30000ms" />);
    expect(screen.getByText('The page took too long to open.')).toBeTruthy();
    const folded = container.querySelector('details');
    expect(folded?.open).toBe(false);
    expect(folded?.textContent).toContain('Timeout 30000ms');
  });

  it('shows the message itself when there is no plain reason, and nothing for a passed test', () => {
    const { container, rerender } = render(<FailureText details="HTTP 500" />);
    expect(container.querySelector('details')).toBeNull();
    expect(screen.getByText('HTTP 500')).toBeTruthy();
    rerender(<FailureText explanation={null} details={null} />);
    expect(container.innerHTML).toBe('');
  });
});
