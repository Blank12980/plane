/**
 * Copyright (c) 2023-present Gizmo Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { API_BASE_URL } from "@plane/constants";
import type {
  TPlaygroundAiRequest,
  TPlaygroundAiResponse,
  TPlaygroundDiagnosticsResponse,
  TPlaygroundSmtpRequest,
  TPlaygroundSmtpResponse,
  TPlaygroundTargets,
  TPlaygroundTelegramRequest,
  TPlaygroundTelegramResponse,
} from "@plane/types";
import { APIService } from "../api.service";

export class PlaygroundService extends APIService {
  constructor() {
    super(API_BASE_URL);
  }

  async getDiagnostics(): Promise<TPlaygroundDiagnosticsResponse> {
    return this.get("/api/instances/playground/diagnostics/")
      .then((res) => res.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async runDiagnostics(checks?: string[]): Promise<TPlaygroundDiagnosticsResponse> {
    return this.post("/api/instances/playground/diagnostics/", checks ? { checks } : {})
      .then((res) => res.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async getTargets(): Promise<TPlaygroundTargets> {
    return this.get("/api/instances/playground/targets/")
      .then((res) => res.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async testSmtp(payload: TPlaygroundSmtpRequest): Promise<TPlaygroundSmtpResponse> {
    return this.post("/api/instances/playground/smtp/", payload)
      .then((res) => res.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async testTelegram(payload: TPlaygroundTelegramRequest): Promise<TPlaygroundTelegramResponse> {
    return this.post("/api/instances/playground/telegram/", payload)
      .then((res) => res.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async testAi(payload: TPlaygroundAiRequest): Promise<TPlaygroundAiResponse> {
    return this.post("/api/instances/playground/ai/", payload)
      .then((res) => res.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }
}
