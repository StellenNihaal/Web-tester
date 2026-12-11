import { useEffect, useState, type FormEvent } from 'react';
import {
  type EnvironmentType,
  type Project,
  type ProjectCreatePayload,
} from '../../api/projects';
import { Button, Input, Modal, Select } from '../ui';

interface ProjectFormModalProps {
  open: boolean;
  onClose: () => void;
  onSubmit: (payload: ProjectCreatePayload) => Promise<void>;
  initialProject?: Project | null;
}

function isValidHttpUrl(value: string): boolean {
  try {
    const parsed = new URL(value);
    return parsed.protocol === 'http:' || parsed.protocol === 'https:';
  } catch {
    return false;
  }
}

export function ProjectFormModal({
  open,
  onClose,
  onSubmit,
  initialProject,
}: ProjectFormModalProps) {
  const isEdit = Boolean(initialProject);

  const [name, setName] = useState('');
  const [baseUrl, setBaseUrl] = useState('');
  const [apiBaseUrl, setApiBaseUrl] = useState('');
  const [swaggerUrl, setSwaggerUrl] = useState('');
  const [allowedDomains, setAllowedDomains] = useState('');
  const [environmentType, setEnvironmentType] = useState<EnvironmentType>('staging');
  const [submitting, setSubmitting] = useState(false);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [submitError, setSubmitError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    if (initialProject) {
      setName(initialProject.name);
      setBaseUrl(initialProject.base_url);
      setApiBaseUrl(initialProject.api_base_url ?? '');
      setSwaggerUrl(initialProject.swagger_url ?? '');
      setAllowedDomains(initialProject.allowed_domains.join(', '));
      setEnvironmentType(initialProject.environment_type);
    } else {
      setName('');
      setBaseUrl('');
      setApiBaseUrl('');
      setSwaggerUrl('');
      setAllowedDomains('');
      setEnvironmentType('staging');
    }
    setErrors({});
    setSubmitError(null);
  }, [open, initialProject]);

  const validate = (): boolean => {
    const next: Record<string, string> = {};
    if (!name.trim()) {
      next.name = 'Project name is required.';
    } else if (name.trim().length > 150) {
      next.name = 'Project name must be 150 characters or fewer.';
    }

    if (!baseUrl.trim()) {
      next.base_url = 'Website URL is required.';
    } else if (!isValidHttpUrl(baseUrl.trim())) {
      next.base_url = 'Enter a valid http:// or https:// URL.';
    }

    if (apiBaseUrl.trim() && !isValidHttpUrl(apiBaseUrl.trim())) {
      next.api_base_url = 'Enter a valid http:// or https:// API base URL.';
    }

    if (swaggerUrl.trim() && !isValidHttpUrl(swaggerUrl.trim())) {
      next.swagger_url = 'Enter a valid http:// or https:// Swagger/OpenAPI URL.';
    }

    setErrors(next);
    return Object.keys(next).length === 0;
  };

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setSubmitError(null);
    if (!validate()) return;

    const parsedDomains = allowedDomains
      .split(',')
      .map((d) => d.trim())
      .filter(Boolean);

    const payload: ProjectCreatePayload = {
      name: name.trim(),
      base_url: baseUrl.trim(),
      api_base_url: apiBaseUrl.trim() || null,
      swagger_url: swaggerUrl.trim() || null,
      allowed_domains: parsedDomains.length > 0 ? parsedDomains : undefined,
      environment_type: environmentType,
    };

    setSubmitting(true);
    try {
      await onSubmit(payload);
      onClose();
    } catch (err) {
      setSubmitError(err instanceof Error ? err.message : 'Failed to save project.');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={isEdit ? 'Edit Project' : 'Create Project'}
      description={
        isEdit
          ? 'Update target website configuration and allowed domains.'
          : 'Register an authorized website and environment for discovery and testing.'
      }
    >
      <form id="project-form" onSubmit={(e) => void handleSubmit(e)} noValidate className="space-y-4">
        {submitError && (
          <div
            role="alert"
            className="rounded-lg border border-red-200 bg-red-50 px-3.5 py-2.5 text-xs text-red-700"
          >
            {submitError}
          </div>
        )}

        <Input
          label="Project Name"
          placeholder="e.g. Storefront QA"
          value={name}
          onChange={(e) => setName(e.target.value)}
          error={errors.name}
          disabled={submitting}
        />

        <Input
          label="Website URL"
          placeholder="https://staging.example.com"
          value={baseUrl}
          onChange={(e) => setBaseUrl(e.target.value)}
          error={errors.base_url}
          disabled={submitting}
        />

        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <Input
            label="API Base URL (Optional)"
            placeholder="https://api.example.com"
            value={apiBaseUrl}
            onChange={(e) => setApiBaseUrl(e.target.value)}
            error={errors.api_base_url}
            disabled={submitting}
          />
          <Select
            label="Environment"
            value={environmentType}
            onChange={(e) => setEnvironmentType(e.target.value as EnvironmentType)}
            disabled={submitting}
            options={[
              { value: 'staging', label: 'Staging' },
              { value: 'qa', label: 'QA' },
              { value: 'sandbox', label: 'Sandbox' },
              { value: 'production', label: 'Production' },
            ]}
          />
        </div>

        <Input
          label="Swagger / OpenAPI URL (Optional)"
          placeholder="https://api.example.com/openapi.json"
          value={swaggerUrl}
          onChange={(e) => setSwaggerUrl(e.target.value)}
          error={errors.swagger_url}
          disabled={submitting}
        />

        <Input
          label="Allowed Domains (Optional)"
          placeholder="example.com, api.example.com"
          hint="Comma-separated hostnames. Defaults to the Website URL hostname."
          value={allowedDomains}
          onChange={(e) => setAllowedDomains(e.target.value)}
          disabled={submitting}
        />

        <div className="flex items-center justify-end gap-2 border-t border-slate-100 pt-4">
          <Button variant="secondary" onClick={onClose} disabled={submitting}>
            Cancel
          </Button>
          <Button type="submit" loading={submitting}>
            {isEdit ? 'Save Changes' : 'Create Project'}
          </Button>
        </div>
      </form>
    </Modal>
  );
}
