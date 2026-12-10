import type { InstalledModel } from './chatState';

type DetailRow = { label: string; value: string };

function object(value: unknown): Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
    ? value as Record<string, unknown> : {};
}

function positive(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value) && value > 0;
}

function strings(value: unknown): string | undefined {
  return Array.isArray(value) && value.length > 0 && value.every(item => typeof item === 'string' && item.trim())
    ? value.join(', ') : undefined;
}

export function modelLoadAllowed(model: InstalledModel): boolean {
  return Boolean(model.id) && ['Unloaded', 'Stopped', 'Ready'].includes(model.status ?? '')
    && !(model.status === 'Ready' && object(model.profile).http_listed === false);
}

export function modelStatusLabel(model: InstalledModel): string {
  if (model.status === 'Ready' && object(model.profile).http_listed === false) {
    return 'CLI Ready · absent from HTTP catalog';
  }
  return model.status || 'Unknown';
}

export function modelDetailRows(model: InstalledModel): DetailRow[] {
  const profile = object(model.profile);
  const cli = object(profile.cli);
  const http = object(profile.http);
  const caps = object(cli.capabilities);
  const rows: DetailRow[] = [];
  const add = (label: string, value: unknown) => {
    if (typeof value === 'string' && value.trim()) rows.push({ label, value });
  };
  const tokens = (label: string, value: unknown) => {
    if (positive(value) && Number.isSafeInteger(value)) add(label, value + ' tokens');
  };
  const bytes = (label: string, value: unknown) => {
    if (positive(value)) add(label, (value / 1e9).toFixed(2) + ' GB');
  };
  add('Architecture (CLI)', cli.architecture);
  add('Format (CLI)', cli.format);
  add('Quantization (CLI)', cli.quantization ?? cli.variant);
  add('Source (CLI)', cli.source);
  add('Acquisition (CLI)', cli.acquisition);
  add('Serving assessment (CLI)', cli.assessment ?? cli.serving_state);
  add('Residency strategy (CLI)', cli.residency_strategy);
  add('Context selection (CLI)', cli.context_selection);
  if (typeof profile.http_listed === 'boolean') add('Listed by HTTP endpoint', profile.http_listed ? 'Yes' : 'No');
  tokens('Model context limit (CLI)', cli.maximum_context_tokens);
  tokens('Serving context (CLI assessment)', cli.served_context_tokens);
  tokens('Context (HTTP)', http.context_tokens);
  tokens('Max completion (HTTP)', http.max_completion_tokens);
  for (const [key, title] of [
    ['tools', 'Tool calls'], ['vision', 'Vision'], ['structured_output', 'Structured output'], ['reasoning', 'Reasoning'],
  ]) {
    add(title + ' (declared)', caps[key] === true ? 'Supported' : caps[key] === false ? 'Not supported' : 'Unknown');
  }
  add('Reasoning efforts (CLI)', strings(cli.reasoning_efforts));
  add('Reasoning efforts (HTTP)', strings(http.reasoning_efforts));
  add('Supported parameters (HTTP)', strings(http.supported_parameters));
  add('Input modalities (HTTP)', strings(http.input_modalities));
  add('Output modalities (HTTP)', strings(http.output_modalities));
  bytes('Installed size', cli.installed_bytes);
  bytes('Estimated total memory', cli.estimated_total_memory_bytes);
  bytes('Estimated system memory', cli.estimated_system_memory_bytes);
  if (Array.isArray(cli.estimated_performance)) {
    const samples = cli.estimated_performance.map(object).filter(sample =>
      positive(sample.context_tokens) && positive(sample.tokens_per_second));
    add('Estimated generation speed', samples.map(sample =>
      Number(sample.tokens_per_second).toFixed(1) + ' tok/s at ' + sample.context_tokens + ' tokens').join('; '));
  }
  add('Serving failure (CLI)', cli.failure_code);
  return rows;
}
