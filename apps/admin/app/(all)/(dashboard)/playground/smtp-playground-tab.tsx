/**
 * Copyright (c) 2023-present Gizmo Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useState } from "react";
import { Link } from "react-router";
import { Button } from "@plane/propel/button";
import { TOAST_TYPE, setToast } from "@plane/propel/toast";
import { PlaygroundService } from "@plane/services";
import type { TPlaygroundSmtpResponse } from "@plane/types";
import { cn } from "@plane/utils";

const playgroundService = new PlaygroundService();

const errorMessage = (err: unknown): string => {
  if (err && typeof err === "object" && "error" in err && typeof (err as Record<string, unknown>).error === "string") {
    return String((err as Record<string, unknown>).error);
  }
  return "Не удалось выполнить запрос к SMTP.";
};

export function SmtpPlaygroundTab() {
  const [receiverEmail, setReceiverEmail] = useState("");
  const [subject, setSubject] = useState("Тестовое письмо из Gizmo Playground");
  const [bodyText, setBodyText] = useState("Проверка отправки почты через SMTP-сервер экземпляра Gizmo.");
  const [bodyHtml, setBodyHtml] = useState("<p>Проверка <b>HTML-письма</b> из Gizmo God Mode Playground.</p>");
  const [result, setResult] = useState<TPlaygroundSmtpResponse | null>(null);
  const [isBusy, setIsBusy] = useState(false);

  const checkConnection = async () => {
    setIsBusy(true);
    setResult(null);
    try {
      const res = await playgroundService.testSmtp({ action: "check_connection" });
      setResult(res);
      setToast({ type: TOAST_TYPE.SUCCESS, title: "SMTP подключён", message: `${res.latency_ms ?? 0} мс` });
    } catch (err) {
      const msg = errorMessage(err);
      setResult({ ok: false, action: "check_connection", error: msg });
      setToast({ type: TOAST_TYPE.ERROR, title: "Ошибка SMTP", message: msg });
    } finally {
      setIsBusy(false);
    }
  };

  const sendTest = async () => {
    setIsBusy(true);
    setResult(null);
    try {
      const res = await playgroundService.testSmtp({
        action: "send_test",
        receiver_email: receiverEmail.trim(),
        subject: subject.trim(),
        body_text: bodyText,
        body_html: bodyHtml.trim() || undefined,
      });
      setResult(res);
      setToast({ type: TOAST_TYPE.SUCCESS, title: "Письмо отправлено", message: `Получатель: ${receiverEmail}` });
    } catch (err) {
      const msg = errorMessage(err);
      setResult({ ok: false, action: "send_test", error: msg });
      setToast({ type: TOAST_TYPE.ERROR, title: "Ошибка отправки", message: msg });
    } finally {
      setIsBusy(false);
    }
  };

  return (
    <div className="space-y-6 text-13">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-secondary">
          Проверка подключения, TLS/SSL-рукопожатия, авторизации и отправки произвольного текстового/HTML письма через
          текущие настройки SMTP экземпляра.
        </p>
        <Link to="/email/" className="font-medium text-accent-primary hover:underline">
          Настроить SMTP и политику уведомлений →
        </Link>
      </div>

      <section className="space-y-4 rounded-md border border-subtle p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <div className="text-14 font-medium text-primary">1. Проверка подключения без отправки письма</div>
            <div className="text-12 text-tertiary">Открывает SMTP-соединение, проверяет TLS/SSL и логин/пароль.</div>
          </div>
          <Button variant="secondary" size="sm" loading={isBusy} onClick={() => void checkConnection()}>
            Проверить SMTP-соединение
          </Button>
        </div>
      </section>

      <section className="space-y-4 rounded-md border border-subtle p-4">
        <div className="text-14 font-medium text-primary">2. Отправка произвольного тестового письма</div>
        <div className="grid gap-4 md:grid-cols-2">
          <label className="space-y-1">
            <span className="block font-medium text-primary">Email получателя *</span>
            <input
              type="email"
              value={receiverEmail}
              onChange={(e) => setReceiverEmail(e.target.value)}
              placeholder="admin@example.com"
              className="w-full rounded border border-subtle bg-surface-1 px-2.5 py-2"
            />
          </label>
          <label className="space-y-1">
            <span className="block font-medium text-primary">Тема письма</span>
            <input
              type="text"
              value={subject}
              onChange={(e) => setSubject(e.target.value)}
              className="w-full rounded border border-subtle bg-surface-1 px-2.5 py-2"
            />
          </label>
          <label className="space-y-1 md:col-span-2">
            <span className="block font-medium text-primary">Текстовая версия (plain text)</span>
            <textarea
              rows={3}
              value={bodyText}
              onChange={(e) => setBodyText(e.target.value)}
              className="w-full rounded border border-subtle bg-surface-1 px-2.5 py-2"
            />
          </label>
          <label className="space-y-1 md:col-span-2">
            <span className="block font-medium text-primary">HTML-версия (опционально, очищается через nh3)</span>
            <textarea
              rows={3}
              value={bodyHtml}
              onChange={(e) => setBodyHtml(e.target.value)}
              className="font-mono w-full rounded border border-subtle bg-surface-1 px-2.5 py-2 text-12"
            />
          </label>
        </div>
        <div>
          <Button
            variant="primary"
            size="sm"
            loading={isBusy}
            disabled={!receiverEmail.trim()}
            onClick={() => void sendTest()}
          >
            Отправить тестовое письмо
          </Button>
        </div>
      </section>

      {result && (
        <section
          className={cn(
            "rounded-md border p-4",
            result.ok ? "border-success-subtle bg-success-subtle/20" : "border-danger-subtle bg-danger-subtle/20"
          )}
        >
          <div className="mb-2 font-medium text-primary">
            {result.ok ? "Успешно" : "Ошибка"}{" "}
            {typeof result.latency_ms === "number" ? `(${result.latency_ms} мс)` : ""}
          </div>
          <pre className="font-mono overflow-auto rounded bg-layer-1 p-2 text-11 text-secondary">
            {JSON.stringify(result, null, 2)}
          </pre>
        </section>
      )}
    </div>
  );
}
