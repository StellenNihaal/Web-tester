import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, within } from '@testing-library/react';
import type { DiscoveredPage } from '../../api/frontendDiscovery';
import { DiscoveredPageList, pageContents } from './DiscoveredPageList';

function page(id: number, route: string, extra: Partial<DiscoveredPage> = {}): DiscoveredPage {
  return {
    id,
    project_id: 1,
    url: `https://app.example.com${route}`,
    route_path: route,
    title: `Title of ${route}`,
    category: 'listing',
    requires_auth: true,
    http_status: 200,
    interactive_elements: { forms: [], buttons: [] },
    navigation_links: [],
    discovered_at: '2026-12-23T10:00:00Z',
    ...extra,
  };
}

describe('DiscoveredPageList', () => {
  it('says what is on a page in plain words, without zeros', () => {
    const forms = [{ index: 0, method: 'post', action: null, fields: [] }] as never;
    expect(
      pageContents(
        page(1, '/a', { interactive_elements: { forms, buttons: [{}, {}] as never }, navigation_links: ['/x'] }),
      ),
    ).toBe('1 form · 2 buttons · 1 link');
    expect(pageContents(page(2, '/b'))).toBe('Nothing to click');
  });

  it('groups the pages, marks broken ones and opens a page on Inspect', () => {
    const onInspect = vi.fn();
    render(
      <DiscoveredPageList
        pages={[page(1, '/orders'), page(2, '/missing', { http_status: 404, category: 'content' })]}
        unfolded
        listKey="1"
        onInspect={onInspect}
      />,
    );
    const listing = screen.getByRole('group', { name: 'Listing' });
    expect(within(listing).getByText('/orders')).toBeTruthy();
    expect(within(screen.getByRole('group', { name: 'Content' })).getByText('Error 404')).toBeTruthy();
    fireEvent.click(within(listing).getByRole('button', { name: 'Inspect' }));
    expect(onInspect).toHaveBeenCalledWith(expect.objectContaining({ route_path: '/orders' }));
  });
});
