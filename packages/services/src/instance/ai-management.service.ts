/**
 * Copyright (c) 2023-present Gizmo Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { API_BASE_URL } from "@plane/constants";
import type {
  TAIAPIKey,
  TAIAPIKeyPayload,
  TAIAutoBenchmark,
  TAIModel,
  TAIModelPayload,
  TAIOverview,
  TAIProvider,
  TAIProviderPayload,
  TAIRequestLogDetail,
  TAIRequestLogListResponse,
} from "@plane/types";
import { APIService } from "../api.service";

export class AiManagementService extends APIService {
  constructor() {
    super(API_BASE_URL);
  }

  async overview(): Promise<TAIOverview> {
    return this.get("/api/instances/ai/overview/")
      .then((res) => res.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  // ---- Providers ----
  async listProviders(): Promise<TAIProvider[]> {
    return this.get("/api/instances/ai/providers/")
      .then((res) => res.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async createProvider(data: TAIProviderPayload): Promise<TAIProvider> {
    return this.post("/api/instances/ai/providers/", data)
      .then((res) => res.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async updateProvider(id: string, data: Partial<TAIProviderPayload>): Promise<TAIProvider> {
    return this.patch(`/api/instances/ai/providers/${id}/`, data)
      .then((res) => res.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async deleteProvider(id: string): Promise<void> {
    return this.delete(`/api/instances/ai/providers/${id}/`)
      .then(() => undefined)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  // ---- API Keys ----
  async listKeys(providerId?: string): Promise<TAIAPIKey[]> {
    return this.get("/api/instances/ai/keys/", { params: providerId ? { provider_id: providerId } : undefined })
      .then((res) => res.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async createKey(data: TAIAPIKeyPayload): Promise<TAIAPIKey> {
    return this.post("/api/instances/ai/keys/", data)
      .then((res) => res.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async updateKey(id: string, data: Partial<TAIAPIKeyPayload>): Promise<TAIAPIKey> {
    return this.patch(`/api/instances/ai/keys/${id}/`, data)
      .then((res) => res.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async deleteKey(id: string): Promise<void> {
    return this.delete(`/api/instances/ai/keys/${id}/`)
      .then(() => undefined)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  // ---- Models ----
  async listModels(filters?: { api_key_id?: string; provider_id?: string }): Promise<TAIModel[]> {
    return this.get("/api/instances/ai/models/", { params: filters })
      .then((res) => res.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async createModel(data: TAIModelPayload): Promise<TAIModel> {
    return this.post("/api/instances/ai/models/", data)
      .then((res) => res.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async updateModel(id: string, data: Partial<TAIModelPayload>): Promise<TAIModel> {
    return this.patch(`/api/instances/ai/models/${id}/`, data)
      .then((res) => res.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async deleteModel(id: string): Promise<void> {
    return this.delete(`/api/instances/ai/models/${id}/`)
      .then(() => undefined)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async runBenchmark(id: string): Promise<{ benchmark: TAIAutoBenchmark; model: TAIModel }> {
    return this.post(`/api/instances/ai/models/${id}/benchmark/`, {})
      .then((res) => res.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  // ---- Request Logs ----
  async listLogs(params?: {
    limit?: number;
    offset?: number;
    days?: number;
    status?: string;
    caller?: string;
    provider_id?: string;
    model_pk?: string;
    q?: string;
  }): Promise<TAIRequestLogListResponse> {
    return this.get("/api/instances/ai/logs/", { params })
      .then((res) => res.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async getLogDetail(id: string): Promise<TAIRequestLogDetail> {
    return this.get(`/api/instances/ai/logs/${id}/`)
      .then((res) => res.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  mediaUrl(relativePath: string): string {
    const base = (API_BASE_URL || "").replace(/\/+$/, "");
    if (!base) return relativePath;
    return `${base}${relativePath.startsWith("/") ? relativePath : `/${relativePath}`}`;
  }
}
