/**
 * Copyright (c) 2023-present Gizmo Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useState } from "react";
import { observer } from "mobx-react";
import { Link } from "react-router";
import useSWR from "swr";
import { AiManagementService } from "@plane/services";
import { Loader } from "@plane/ui";
import { cn } from "@plane/utils";
// components
import { PageWrapper } from "@/components/common/page-wrapper";
// hooks
import { useInstance } from "@/hooks/store";
// types
import type { Route } from "./+types/page";
// local
import { InstanceAIForm } from "./form";
import { AIKeysTab } from "./keys-tab";
import { AILogsTab } from "./logs-tab";
import { AIModelsTab } from "./models-tab";
import { AIProvidersTab } from "./providers-tab";

const aiService = new AiManagementService();

type TAITab = "providers" | "keys" | "models" | "logs" | "legacy";

const TABS: { key: TAITab; label: string }[] = [
  { key: "providers", label: "Провайдеры" },
  { key: "keys", label: "API-ключи" },
  { key: "models", label: "Модели" },
  { key: "logs", label: "Журнал запросов" },
  { key: "legacy", label: "Устаревшие настройки" },
];

const InstanceAIPage = observer(function InstanceAIPage(_props: Route.ComponentProps) {
  const [activeTab, setActiveTab] = useState<TAITab>("providers");
  const { fetchInstanceConfigurations, formattedConfig } = useInstance();
  const { data: overview } = useSWR("AI_OVERVIEW", () => aiService.overview(), { refreshInterval: 30_000 });
  useSWR("INSTANCE_CONFIGURATIONS", () => fetchInstanceConfigurations());

  return (
    <PageWrapper
      header={{
        title: "Искусственный интеллект",
        description:
          "Управление AI-провайдерами, зашифрованными API-ключами с лимитами и сроком действия, мультимодальными моделями, бенчмарками и полным журналом запросов (промпты, изображения, инструменты, токены, стоимость, задержки).",
        actions: (
          <Link
            to="/playground/?tab=ai"
            className="rounded-md border border-subtle bg-layer-1 px-3 py-1.5 text-13 font-medium text-primary hover:bg-layer-2"
          >
            AI Playground →
          </Link>
        ),
      }}
    >
      {overview && (
        <section className="mb-6 grid grid-cols-2 gap-3 md:grid-cols-6">
          {[
            { label: "Провайдеры", value: `${overview.stats.providers_active}/${overview.stats.providers_total}` },
            { label: "API-ключи", value: `${overview.stats.keys_active}/${overview.stats.keys_total}` },
            { label: "Модели", value: `${overview.stats.models_active}/${overview.stats.models_total}` },
            {
              label: "Запросов (24 ч)",
              value: overview.stats.requests_24h,
              hint: overview.stats.errors_24h > 0 ? `${overview.stats.errors_24h} ошибок` : undefined,
            },
            {
              label: "Токены (24 ч)",
              value: overview.stats.tokens_24h.toLocaleString("ru-RU"),
              hint:
                overview.stats.cached_tokens_24h > 0
                  ? `кэш: ${overview.stats.cached_tokens_24h.toLocaleString("ru-RU")}`
                  : undefined,
            },
            { label: "Стоимость (24 ч)", value: `$${Number(overview.stats.cost_usd_24h || 0).toFixed(4)}` },
          ].map((tile) => (
            <div key={tile.label} className="rounded-md border border-subtle p-3">
              <div className="text-18 font-semibold text-primary">{tile.value}</div>
              <div className="text-11 text-tertiary">{tile.label}</div>
              {tile.hint && <div className="text-11 text-secondary">{tile.hint}</div>}
            </div>
          ))}
        </section>
      )}

      <div className="mb-6 flex flex-wrap items-center gap-1 border-b border-subtle">
        {TABS.map((tab) => (
          <button
            key={tab.key}
            type="button"
            onClick={() => setActiveTab(tab.key)}
            className={cn("-mb-px border-b-2 px-4 py-2 text-13 transition-colors", {
              "border-primary text-primary": activeTab === tab.key,
              "border-transparent text-tertiary hover:text-secondary": activeTab !== tab.key,
            })}
          >
            {tab.label}
          </button>
        ))}
      </div>

      {activeTab === "providers" && <AIProvidersTab />}
      {activeTab === "keys" && <AIKeysTab />}
      {activeTab === "models" && <AIModelsTab />}
      {activeTab === "logs" && <AILogsTab />}
      {activeTab === "legacy" &&
        (formattedConfig ? (
          <InstanceAIForm config={formattedConfig} />
        ) : (
          <Loader className="space-y-4">
            <Loader.Item height="50px" width="50%" />
            <Loader.Item height="50px" width="50%" />
          </Loader>
        ))}
    </PageWrapper>
  );
});

export const meta: Route.MetaFunction = () => [{ title: "Искусственный интеллект - God Mode" }];

export default InstanceAIPage;
