import { apiRequest } from './client';

export interface AIModel {
  id: string;
  provider: string;
  label: string;
  hint: string;
  free?: boolean;
  /** False: the server has no key for its provider. */
  available: boolean;
}

export interface AIModels {
  models: AIModel[];
  /** Who is asked when no model is chosen, in this order. */
  automatic: string[];
}

export function listAIModels(): Promise<AIModels> {
  return apiRequest<AIModels>('/api/v1/ai/models');
}
