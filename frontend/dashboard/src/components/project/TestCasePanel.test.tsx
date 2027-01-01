import { fireEvent, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { renderPanel } from './renderPanel';
import { TestCasePanel } from './TestCasePanel';

const AT = '2026-12-31T10:00:00Z';

describe('Test plan tab', () => {
  afterEach(() => void vi.restoreAllMocks());

  it('edits a test, takes it out of use and back, and tells the lists around it', async () => {
    let test: Record<string, unknown> = {
      id: 101, project_id: 1, module_type: 'frontend', title: 'Home loads', description: 'd', category: 'navigation', severity: 'medium', target_identifier: '/',
      is_destructive: false, structured_definition: { test_case_id: 'FE-001', priority: 'P1', steps: [] }, expected_result: 'Home renders',
      approval_status: 'approved', version: 1, created_by_ai: true, created_at: AT, updated_at: AT,
    };
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = String(input);
      if (init?.method === 'PATCH') test = { ...test, is_destructive: (JSON.parse(String(init.body)) as { is_destructive: boolean }).is_destructive, version: 2 };
      if (url.endsWith('/reject')) test = { ...test, approval_status: 'rejected' };
      if (url.endsWith('/approve')) test = { ...test, approval_status: 'approved' };
      return new Response(JSON.stringify(test), { headers: { 'Content-Type': 'application/json' } });
    });
    const onChanged = vi.fn();
    const onBack = vi.fn();
    renderPanel(<TestCasePanel testCaseId={101} onBack={onBack} onChanged={onChanged} />);

    fireEvent.click(await screen.findByRole('button', { name: 'Edit' }));
    fireEvent.change(screen.getByLabelText('Destructive'), { target: { value: 'yes' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save Changes' }));
    expect(await screen.findByText('v2')).toBeTruthy();
    expect(screen.getByText('Destructive')).toBeTruthy();
    expect(onChanged).toHaveBeenLastCalledWith(expect.objectContaining({ id: 101, version: 2 }));

    fireEvent.click(screen.getByRole('button', { name: 'Reject' }));
    expect(await screen.findByText(/out of use and never runs/)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Use this test again' }));
    expect(await screen.findByText('Ready')).toBeTruthy();
    await waitFor(() => expect(onChanged).toHaveBeenCalledTimes(3));
    fireEvent.click(screen.getByRole('button', { name: 'All Tests' }));
    expect(onBack).toHaveBeenCalled();
  });
});
