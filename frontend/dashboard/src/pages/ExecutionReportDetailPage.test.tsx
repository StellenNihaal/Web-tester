import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ToastProvider } from '../components/ui';
import { ExecutionReportDetailPage } from './ExecutionReportDetailPage';

const mockReport = {
  summary: {
    execution_id: 196,
    project_id: 1,
    project_name: 'Qwaiting',
    website_url: 'https://qwaiting.com',
    environment: 'production',
    execution_type: 'frontend',
    queued_at: '2026-12-09T11:00:00Z',
    start_time: '2026-12-09T11:00:02Z',
    end_time: '2026-12-09T11:00:20Z',
    total_duration_ms: 18000,
    timing: {
      queue_wait_ms: 2000,
      overall_execution_duration_ms: 18000,
      sum_test_durations_ms: 15000,
      browser_and_overhead_ms: 3000,
    },
    overall_status: 'completed',
  },
  statistics: {
    total_test_cases: 5,
    executed_test_cases: 5,
    passed_tests: 1,
    passed_with_warnings_tests: 1,
    failed_tests: 1,
    blocked_tests: 1,
    skipped_tests: 0,
    inconclusive_tests: 1,
    infrastructure_errors: 0,
    confirmed_bugs: 1,
    suspected_failures: 0,
    pass_percentage: 20.0,
    warning_percentage: 20.0,
    failure_percentage: 20.0,
  },
  test_case_results: [
    {
      test_result_id: 1,
      test_case_id: 101,
      test_code: 'FE-001',
      test_title: 'Normal Passed Test',
      test_type: 'frontend',
      priority: 'P0',
      execution_status: 'passed',
      execution_state: 'COMPLETED',
      functional_outcome: 'PASSED',
      bug_classification: null,
      failure_category: 'PASSED',
      preconditions: [],
      test_steps: [],
      expected_result: 'Loads',
      actual_result: 'Passed',
      error_message: null,
      execution_duration_ms: 1000,
      related_target: '/',
      evidence: {
        screenshots: [],
        videos: [],
        traces: [],
        console_logs: [],
        network_errors: [],
        api_request: null,
        api_response: null,
      },
    },
    {
      test_result_id: 2,
      test_case_id: 102,
      test_code: 'FE-002',
      test_title: 'Signup Warning Test',
      test_type: 'frontend',
      priority: 'P0',
      execution_status: 'passed_with_warnings',
      execution_state: 'COMPLETED',
      functional_outcome: 'PASSED_WITH_WARNINGS',
      bug_classification: 'INCONCLUSIVE',
      failure_category: 'INCONCLUSIVE',
      classification_evidence: 'All functional steps passed; uncorroborated JS warning.',
      confidence: 'low',
      reproduction_count: 1,
      preconditions: [],
      test_steps: [],
      expected_result: 'Loads /signup',
      actual_result: 'Passed with warnings',
      error_message: null,
      execution_duration_ms: 3000,
      related_target: '/signup',
      evidence: {
        screenshots: [],
        videos: [],
        traces: [],
        console_logs: [
          {
            source: 'first_party',
            relevance: 'blocking_app_error',
            message: "Cannot read properties of undefined (reading 'data')",
            source_file: 'https://qwaiting.com/assets/app.js',
            line_number: 42,
            column_number: 17,
            occurrences: 1,
          },
        ],
        network_errors: [],
        api_request: null,
        api_response: null,
      },
    },
    {
      test_result_id: 3,
      test_case_id: 103,
      test_code: 'FE-003',
      test_title: 'Genuine Assertion Fail',
      test_type: 'frontend',
      priority: 'P1',
      execution_status: 'failed',
      execution_state: 'COMPLETED',
      functional_outcome: 'FAILED',
      bug_classification: 'CONFIRMED_BUG',
      failure_category: 'CONFIRMED_BUG',
      preconditions: [],
      test_steps: [],
      expected_result: 'Shows Pricing',
      actual_result: 'Title mismatch',
      error_message: 'Expected Pricing, got 404',
      execution_duration_ms: 2000,
      related_target: '/pricing',
      evidence: {
        screenshots: [],
        videos: [],
        traces: [],
        console_logs: [],
        network_errors: [],
        api_request: null,
        api_response: null,
      },
    },
    {
      test_result_id: 4,
      test_case_id: 104,
      test_code: 'FE-004',
      test_title: 'Inconclusive Runtime Test',
      test_type: 'frontend',
      priority: 'P2',
      execution_status: 'inconclusive',
      execution_state: 'COMPLETED',
      functional_outcome: 'INCONCLUSIVE',
      bug_classification: 'INCONCLUSIVE',
      failure_category: 'INCONCLUSIVE',
      preconditions: [],
      test_steps: [],
      expected_result: 'Loads',
      actual_result: 'Inconclusive runtime anomaly',
      error_message: 'Unexpected runtime anomaly',
      execution_duration_ms: 4000,
      related_target: '/products',
      evidence: {
        screenshots: [],
        videos: [],
        traces: [],
        console_logs: [],
        network_errors: [],
        api_request: null,
        api_response: null,
      },
    },
    {
      test_result_id: 5,
      test_case_id: 105,
      test_code: 'FE-005',
      test_title: 'Blocked Locator Test',
      test_type: 'frontend',
      priority: 'P2',
      execution_status: 'blocked',
      execution_state: 'COMPLETED',
      functional_outcome: 'INCONCLUSIVE',
      bug_classification: 'BLOCKED',
      failure_category: 'BLOCKED',
      preconditions: [],
      test_steps: [],
      expected_result: 'Clicks CTA',
      actual_result: 'Locator not found',
      error_message: 'Element #cta not found',
      execution_duration_ms: 5000,
      related_target: '/demo',
      evidence: {
        screenshots: [],
        videos: [],
        traces: [],
        console_logs: [],
        network_errors: [],
        api_request: null,
        api_response: null,
      },
    },
  ],
  bugs_and_failures: {
    failed_test_cases: [],
    confirmed_bugs: [
      {
        bug_id: 1,
        test_result_id: 3,
        test_case_id: 103,
        title: 'Genuine Assertion Fail',
        severity: 'high',
        classification: 'ui_assertion_failure',
        description: null,
        expected_behavior: 'Shows Pricing',
        actual_behavior: 'Title mismatch',
        failure_reason: 'Expected Pricing, got 404',
        related_target: '/pricing',
        status: 'open',
      },
    ],
    suspected_failures: [],
  },
  generated_at: '2026-12-09T11:00:21Z',
};

describe('ExecutionReportDetailPage', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('displays separated execution, functional, and bug statuses and filters Passed with Warnings', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = typeof input === 'string' ? input : input.toString();
      if (url.includes('/runs/196/report')) {
        return new Response(JSON.stringify(mockReport), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }
      return new Response('{}', { status: 404 });
    });

    render(
      <ToastProvider>
        <MemoryRouter initialEntries={['/execution-reports/196']}>
          <Routes>
            <Route path="/execution-reports/:runId" element={<ExecutionReportDetailPage />} />
          </Routes>
        </MemoryRouter>
      </ToastProvider>,
    );

    await waitFor(() => {
      expect(screen.getAllByText('Passed w/ Warnings').length).toBeGreaterThan(0);
    });
    expect(screen.getByText('Warning Percentage')).toBeTruthy();

    // Switch to Test Cases tab and filter by Passed with Warnings
    fireEvent.click(screen.getByRole('button', { name: /Test Cases \(5\)/i }));
    fireEvent.click(screen.getByRole('button', { name: /Passed with Warnings/i }));

    expect(screen.getByText('Signup Warning Test')).toBeTruthy();
    expect(screen.queryByText('Normal Passed Test')).toBeNull();
    expect(screen.queryByText('Genuine Assertion Fail')).toBeNull();

    // Open details modal and verify all three separated status dimensions
    fireEvent.click(screen.getByRole('button', { name: /Details/i }));
    await waitFor(() => {
      expect(screen.getByText('Execution State')).toBeTruthy();
    });
    expect(screen.getByText('Functional Outcome')).toBeTruthy();
    expect(screen.getByText('Bug Classification')).toBeTruthy();
  });
});
