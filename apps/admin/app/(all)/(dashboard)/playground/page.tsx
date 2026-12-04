/**
 * Copyright (c) 2023-present Gizmo Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useState } from "react";
import { useSearchParams } from "react-router";
import { cn } from "@plane/utils";
import { PageWrapper } from "@/components/common/page-wrapper";
import type { Route } from "./+types/page";
import { AiPlaygroundTab } from "./ai-playground-tab";
import { DiagnosticsTab } from "./diagnostics-tab";
import { SmtpPlaygroundTab } from "./smtp-playground-tab";
import { TelegramPlaygroundTab } from "./telegram-playground-tab";

type TPlaygroundTab = "diagnostics" | "smtp" | "telegram" | "ai";

const TABS: { key: TPlaygroundTab; label: string }[] = [
  { key: "diagnostics", label: "Диагностика экземпляра" },
  { key: "smtp", label: "SMTP Playground" },
  { key: "telegram", label: "Telegram Playground" },
  { key: "ai", label: "AI Playground" },
];

const VALID_TABS = new Set<TPlaygroundTab>(["diagnostics", "smtp", "telegram", "ai"]);

function PlaygroundPage(_props: Route.ComponentProps) {
  const [searchParams, setSearchParams] = useSearchParams();
  const initialTab = searchParams.get("tab") as TPlaygroundTab | null;
  const [activeTab, setActiveTab] = useState<TPlaygroundTab>(
    initialTab && VALID_TABS.has(initialTab) ? initialTab : "diagnostics"
  );

  const selectTab = (tab: TPlaygroundTab) => {
    setActiveTab(tab);
    setSearchParams(tab === "diagnostics" ? {} : { tab }, { replace: true });
  };

  return (
    <PageWrapper
      header={{
        title: "Playground и диагностика экземпляра",
        description:
          "Интерактивное тестирование SMTP, Telegram-бота, маршрутизации уведомлений, моделей ИИ и проверка работоспособности основных сервисов экземпляра Gizmo.",
      }}
    >
      <div className="mb-6 flex flex-wrap items-center gap-1 border-b border-subtle">
        {TABS.map((tab) => (
          <button
            key={tab.key}
            type="button"
            onClick={() => selectTab(tab.key)}
            className={cn("-mb-px border-b-2 px-4 py-2 text-13 transition-colors", {
              "border-primary text-primary": activeTab === tab.key,
              "border-transparent text-tertiary hover:text-secondary": activeTab !== tab.key,
            })}
          >
            {tab.label}
          </button>
        ))}
      </div>

      {activeTab === "diagnostics" && <DiagnosticsTab />}
      {activeTab === "smtp" && <SmtpPlaygroundTab />}
      {activeTab === "telegram" && <TelegramPlaygroundTab />}
      {activeTab === "ai" && <AiPlaygroundTab />}
    </PageWrapper>
  );
}

export const meta: Route.MetaFunction = () => [{ title: "Playground и диагностика - God Mode" }];

export default PlaygroundPage;
