import { useState } from 'react';
import type { Project } from '../../api/projects';
import { Select } from '../ui';

const ENVIRONMENTS = [
  { value: '', label: 'All Environments' },
  { value: 'staging', label: 'Staging' },
  { value: 'qa', label: 'QA' },
  { value: 'sandbox', label: 'Sandbox' },
  { value: 'production', label: 'Production' },
];

export interface ProjectPickerProps {
  projects: Project[];
  project: Project;
  onSelect: (projectId: number) => void;
}

/** The project of a testing module, with a filter by environment. */
export function ProjectPicker({ projects, project, onSelect }: ProjectPickerProps) {
  const [envFilter, setEnvFilter] = useState('');

  const handleEnvFilter = (value: string) => {
    setEnvFilter(value);
    const matching = projects.filter((p) => !value || p.environment_type === value);
    if (matching.length > 0 && !matching.some((p) => p.id === project.id)) {
      onSelect(matching[0].id);
    }
  };

  const visibleProjects = projects.filter((p) => !envFilter || p.environment_type === envFilter || p.id === project.id);

  return (
    <>
      <div className="w-full sm:w-40">
        <Select
          aria-label="Environment Filter"
          value={envFilter}
          onChange={(e) => handleEnvFilter(e.target.value)}
          options={ENVIRONMENTS}
        />
      </div>
      <div className="w-full sm:w-64">
        <Select
          aria-label="Project"
          value={String(project.id)}
          onChange={(e) => onSelect(Number(e.target.value))}
          options={visibleProjects.map((p) => ({
            value: String(p.id),
            // "voiceagent (staging)" already says it: no "(staging) (staging)".
            label: p.name.toLowerCase().includes(p.environment_type) ? p.name : `${p.name} (${p.environment_type})`,
          }))}
        />
      </div>
    </>
  );
}
