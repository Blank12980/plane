/**
 * Copyright (c) 2023-present Gizmo Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

export type TAIProviderType =
  | "openai_compatible"
  | "openai"
  | "anthropic"
  | "google_gemini"
  | "openrouter"
  | "ollama"
  | "custom";

export type TAIInputModality = "Text" | "Image" | "Audio" | "Video";

export type TAIOutputModality =
  | "Text"
  | "Image"
  | "Video"
  | "Speech"
  | "Decisions"
  | "Embeddings"
  | "Rerank"
  | "Transcription"
  | "Audio";

export type TAIEndpointMode = "auto" | "manual";
export type TAIBenchmarkMode = "auto" | "manual";
export type TAIProxyMode = "inherit" | "direct" | "custom";
export type TAIProxySource = "model" | "provider" | "direct";

export type TAIProvider = {
  id: string;
  name: string;
  provider_type: TAIProviderType;
  base_url: string;
  has_proxy: boolean;
  proxy_url_masked: string;
  description: string;
  tags: string[];
  default_headers: Record<string, string>;
  is_active: boolean;
  keys_count: number;
  created_at: string;
  updated_at: string;
};

export type TAIProviderPayload = {
  name: string;
  provider_type?: TAIProviderType;
  base_url: string;
  proxy_url?: string;
  clear_proxy_url?: boolean;
  description?: string;
  tags?: string[];
  default_headers?: Record<string, string>;
  is_active?: boolean;
};

export type TAIAPIKey = {
  id: string;
  provider_id: string;
  provider: {
    id: string;
    name: string;
    provider_type: TAIProviderType;
    base_url: string;
    has_proxy: boolean;
    proxy_url_masked: string;
  };
  name: string;
  description: string;
  tags: string[];
  has_secret: boolean;
  secret_hint: string;
  budget_limit_usd: string | null;
  rate_limit_rpm: number | null;
  daily_token_limit: number | null;
  spent_usd: string;
  total_requests: number;
  total_tokens: number;
  last_used_at: string | null;
  expires_at: string | null;
  lifetime_days: number | null;
  is_expired: boolean;
  is_budget_exceeded: boolean;
  is_active: boolean;
  models_count: number;
  created_at: string;
  updated_at: string;
};

export type TAIAPIKeyPayload = {
  provider_id: string;
  name: string;
  description?: string;
  tags?: string[];
  api_secret?: string;
  budget_limit_usd?: string | number | null;
  rate_limit_rpm?: number | null;
  daily_token_limit?: number | null;
  lifetime_days?: number | null;
  expires_at?: string | null;
  is_active?: boolean;
  reset_usage?: boolean;
};

export type TAIAutoBenchmark = {
  status: string;
  http_status: number | null;
  ttfb_ms: number | null;
  provider_ms: number | null;
  total_ms: number | null;
  input_tokens: number;
  cached_tokens: number;
  output_tokens: number;
  tokens_per_second: number | null;
  cost_usd: string;
  log_id: string;
  error?: string;
  tested_at: string;
};

export type TAIModel = {
  id: string;
  api_key_id: string;
  api_key: {
    id: string;
    name: string;
    secret_hint: string;
    is_active: boolean;
    is_expired: boolean;
    provider_id: string;
    provider_name: string;
    provider_type: TAIProviderType;
    base_url: string;
    provider_has_proxy: boolean;
    provider_proxy_url_masked: string;
  };
  name: string;
  model_id: string;
  input_modalities: TAIInputModality[];
  output_modalities: TAIOutputModality[];
  endpoint_mode: TAIEndpointMode;
  endpoint_path: string;
  resolved_endpoint: string;
  resolved_path: string;
  inferred_operation: string;
  proxy_mode: TAIProxyMode;
  has_proxy: boolean;
  proxy_url_masked: string;
  effective_proxy_source: TAIProxySource;
  effective_proxy_masked: string;
  description: string;
  tags: string[];
  input_price_per_1m: string | null;
  cached_input_price_per_1m: string | null;
  output_price_per_1m: string | null;
  image_price_usd: string | null;
  benchmark_mode: TAIBenchmarkMode;
  benchmarks: Record<string, unknown> & { auto?: TAIAutoBenchmark };
  last_benchmarked_at: string | null;
  is_active: boolean;
  is_default: boolean;
  created_at: string;
  updated_at: string;
};

export type TAIModelPayload = {
  api_key_id: string;
  name: string;
  model_id: string;
  input_modalities: TAIInputModality[];
  output_modalities: TAIOutputModality[];
  endpoint_mode?: TAIEndpointMode;
  endpoint_path?: string;
  proxy_mode?: TAIProxyMode;
  proxy_url?: string;
  clear_proxy_url?: boolean;
  description?: string;
  tags?: string[];
  input_price_per_1m?: string | number | null;
  cached_input_price_per_1m?: string | number | null;
  output_price_per_1m?: string | number | null;
  image_price_usd?: string | number | null;
  benchmark_mode?: TAIBenchmarkMode;
  benchmarks?: Record<string, unknown>;
  is_active?: boolean;
  is_default?: boolean;
};

export type TAIMediaRef = {
  media_id: string;
  direction: "input" | "output";
  mime_type: string;
  size_bytes: number;
  sha256: string;
  metadata?: Record<string, unknown>;
  url: string;
};

export type TAIToolCallLog = {
  id?: string;
  name: string;
  arguments: unknown;
  result?: unknown;
  duration_ms?: number;
  status?: string;
};

export type TAIRequestLogSummary = {
  id: string;
  provider_id: string | null;
  api_key_id: string | null;
  model_pk: string | null;
  provider_info: {
    name: string;
    provider_type: string;
    base_url: string;
    proxy_source: TAIProxySource;
    proxy_url_masked: string;
    api_key_name: string;
    api_key_hint: string;
  };
  model_info: {
    name: string;
    model_id: string;
    input_modalities: string[];
    output_modalities: string[];
  };
  user: { id: string; display_name: string; email: string } | null;
  caller: string;
  operation: string;
  status: string;
  http_status: number | null;
  error_message: string;
  tokens: {
    input: number;
    cached: number;
    output: number;
    total: number;
  };
  cost: {
    input_usd: string;
    cached_usd: string;
    output_usd: string;
    image_usd: string;
    total_usd: string;
  };
  latencies: {
    prepare_ms: number | null;
    ttfb_ms: number | null;
    provider_ms: number | null;
    tool_execution_ms: number | null;
    postprocess_ms: number | null;
    total_ms: number | null;
    breakdown: Record<string, unknown>;
  };
  input_images_count: number;
  output_images_count: number;
  tools_provided_count: number;
  tool_calls_count: number;
  created_at: string;
};

export type TAIRequestLogDetail = TAIRequestLogSummary & {
  request_info: {
    endpoint: string;
    method: string;
    params: Record<string, unknown>;
    headers: Record<string, string>;
  };
  prompt_messages: Array<{ role: string; content: unknown }>;
  input_images: TAIMediaRef[];
  tools_provided: unknown[];
  tool_calls: TAIToolCallLog[];
  output_text: string;
  output_payload: Record<string, unknown>;
  output_images: TAIMediaRef[];
};

export type TAIRequestLogListResponse = {
  total: number;
  limit: number;
  offset: number;
  results: TAIRequestLogSummary[];
};

export type TAIOverview = {
  catalog: {
    provider_types: Array<{ value: TAIProviderType; label: string }>;
    input_modalities: TAIInputModality[];
    output_modalities: TAIOutputModality[];
    endpoint_modes: Array<{ value: TAIEndpointMode; label: string }>;
    benchmark_modes: Array<{ value: TAIBenchmarkMode; label: string }>;
    proxy_modes: Array<{ value: TAIProxyMode; label: string }>;
  };
  stats: {
    providers_total: number;
    providers_active: number;
    keys_total: number;
    keys_active: number;
    models_total: number;
    models_active: number;
    requests_24h: number;
    errors_24h: number;
    tokens_24h: number;
    cached_tokens_24h: number;
    cost_usd_24h: string;
  };
};
