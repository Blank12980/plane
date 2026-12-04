/**
 * Copyright (c) 2023-present Gizmo Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { Bot, FlaskConical, Image, BrainCog, Cog, Mail, Send, Server, Users } from "lucide-react";
// gizmo imports
import { LockIcon, WorkspaceIcon } from "@plane/propel/icons";
// types
import type { TSidebarMenuItem } from "./types";

export type TCoreSidebarMenuKey =
  | "general"
  | "email"
  | "telegram"
  | "mail"
  | "mcp"
  | "workspace"
  | "users"
  | "authentication"
  | "ai"
  | "playground"
  | "image";

export const coreSidebarMenuLinks: Record<TCoreSidebarMenuKey, TSidebarMenuItem> = {
  general: {
    Icon: Cog,
    name: "Общее",
    description: "Название экземпляра и основные сведения.",
    href: `/general/`,
  },
  email: {
    Icon: Mail,
    name: "Email",
    description: "Настройка SMTP и политики почтовых уведомлений.",
    href: `/email/`,
  },
  telegram: {
    Icon: Send,
    name: "Telegram",
    description: "Настройка Telegram-бота и уведомлений.",
    href: `/telegram/`,
  },
  mail: {
    Icon: Server,
    name: "Почтовый сервер",
    description: "Ящики и алиасы.",
    href: `/mail/`,
  },
  mcp: {
    Icon: Bot,
    name: "MCP для AI-агентов",
    description: "Сервер, правила токенов, журнал вызовов.",
    href: `/mcp/`,
  },
  workspace: {
    Icon: WorkspaceIcon,
    name: "Пространства",
    description: "Управление рабочими пространствами экземпляра.",
    href: `/workspace/`,
  },
  users: {
    Icon: Users,
    name: "Пользователи",
    description: "Управление пользователями экземпляра.",
    href: `/users/`,
  },
  authentication: {
    Icon: LockIcon,
    name: "Аутентификация",
    description: "Способы входа в систему.",
    href: `/authentication/`,
  },
  ai: {
    Icon: BrainCog,
    name: "Искусственный интеллект",
    description: "Провайдеры, ключи, модели, бенчмарки и журнал запросов.",
    href: `/ai/`,
  },
  playground: {
    Icon: FlaskConical,
    name: "Playground и диагностика",
    description: "Проверка SMTP, Telegram, ИИ и служб экземпляра.",
    href: `/playground/`,
  },
  image: {
    Icon: Image,
    name: "Изображения в Gizmo",
    description: "Сторонние библиотеки изображений.",
    href: `/image/`,
  },
};
