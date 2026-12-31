/** The browser sizes of the backend, see services/devices.py. */
export const DEVICES = [
  { value: 'full_hd', label: 'Full HD — Default', size: '1920 × 1080' },
  { value: 'laptop', label: 'Laptop', size: '1366 × 768' },
  { value: 'hd', label: 'Small desktop', size: '1280 × 720' },
  { value: 'tablet', label: 'Tablet width', size: '768 × 1024' },
  { value: 'phone', label: 'Phone width', size: '390 × 844' },
];

export const deviceLabel = (value: string | undefined) => (DEVICES.find((d) => d.value === value) ?? DEVICES[0]).label;
