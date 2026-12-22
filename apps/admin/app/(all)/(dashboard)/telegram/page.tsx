/**
 * Copyright (c) 2023-present Gizmo Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useState } from "react";
import { Link } from "react-router";
import { cn } from "@plane/utils";
// components
import { PageWrapper } from "@/components/common/page-wrapper";
// types
import type { Route } from "./+types/page";
// local
import { TelegramBotTab } from "./bot-tab";
import { TelegramGuideTab } from "./guide-tab";
import { TelegramLinksTab } from "./links-tab";
import { TelegramLogsTab } from "./logs-tab";
import { TelegramPolicyTab } from "./policy-tab";

type TTab = "bot" | "policy" | "links" | "logs" | "guide";

const TABS: { key: TTab; label: string }[] = [
  { key: "bot", label: "Бот и подключение" },
  { key: "policy", label: "Политика уведомлений" },
  { key: "links", label: "Привязанные пользователи" },
  { key: "logs", label: "Подробные логи" },
  { key: "guide", label: "Инструкция" },
];

function TelegramAdminPage(_props: Route.ComponentProps) {
  const [activeTab, setActiveTab] = useState<TTab>("bot");

  return (
    <PageWrapper
      header={{
        title: "Telegram-бот и уведомления",
        description:
          "Подключите Telegram-бота для мгновенной и гибкой доставки уведомлений пользователям. Токен бота хранится в зашифрованном виде и никогда не возвращается в открытом тексте.",
        actions: (
          <Link
            to="/playground/?tab=telegram"
            className="rounded-md border border-subtle bg-layer-1 px-3 py-1.5 text-13 font-medium text-primary hover:bg-layer-2"
          >
            Telegram Playground →
          </Link>
        ),
      }}
    >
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

      {activeTab === "bot" && <TelegramBotTab />}
      {activeTab === "policy" && <TelegramPolicyTab />}
      {activeTab === "links" && <TelegramLinksTab />}
      {activeTab === "logs" && <TelegramLogsTab />}
      {activeTab === "guide" && <TelegramGuideTab />}
    </PageWrapper>
  );
}

export const meta: Route.MetaFunction = () => [{ title: "Telegram - God Mode" }];

export default TelegramAdminPage;
